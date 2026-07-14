#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generate_topics.py — System A：读搜索结果 JSON，分批并行调用 DeepSeek 评分并入库
=================================================================================
双轨道评分体系（轨道1 资讯解读 / 轨道2 行业弹药），规则源 prompts/evaluation.md
（load_evaluation_prompt() 读取该文件的 ## SYSTEM_PROMPT；双系统共享同一文件）

## Batch-Shard-Merge 架构（2026-07-09 改造）
背景：原实现把全部候选一次性提交给 DeepSeek（max_tokens=8000），2026-07-09 连续两次
在 ~17K 字符处被截断，导致整个 JSON 无法解析、全量入库失败。根因是"单次调用承担全部
候选评分"。改造为：
  1. 候选分批（默认 batch_size=15）
  2. ThreadPoolExecutor 并发评分（默认 max_workers=5），每批独立调用 DeepSeek
  3. 每批原始响应在解析前落盘（data/llm_raw/...），JSON 截断或解析失败→单独重试该批一次
  4. 汇总所有成功批次的 topics -> 全局去重（URL精确 + 标题相似/事件级）-> 排序 -> 最多选 50 条
  5. 只有全部成功批次完成合并后，才一次性调用 save_topics() 入库
  6. 所有批次失败 -> 非零退出且绝不入库

评分规则仍然只来自 prompts/evaluation.md，不另起一套；只是把"最终最多 50 条 / 轨道配额"的
全局数量指令从每批提示里移除（改为"每批最多 4-5 条"），全局最多 50 条放到合并阶段处理。
参考了 System B（run_full_pipeline.py）的 shard/parallel/merge 思路与「topic 匹配回原始
候选回填 source_url/event_date」的 recover 技巧，但本项目（System A）不 import System B。

用法：
  python scripts/generate_topics.py --shift morning
  python scripts/generate_topics.py --shift evening
  python scripts/generate_topics.py --date 2026-07-07 --shift morning
  # 指定搜索结果文件（方便用历史/备份文件补跑）：
  python scripts/generate_topics.py --shift morning --input data/search_raw_2026-07-09_system_a.json --date 2026-07-09
  # 从 stdin 读取搜索结果：
  cat data/search_raw.json | python scripts/generate_topics.py --shift morning --input -
"""
import os
import sys
import json
import re
import io
import argparse
import sqlite3
from pathlib import Path
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

# ─── 路径 ───────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(SCRIPT_DIR))

from topic_dedup import (
    ensure_dedup_schema,
    extract_event_fingerprint,
    build_event_key,
    find_existing_event,
    merge_topic_fields,
    events_compatible,
    title_similarity,
    deduplicate_topics,
    _flatten_event,
    normalized_events_mergeable,
    _has_explicit_event,
)

# ─── 加载 .env（优先用文件值，不覆盖已存在的环境变量） ──
def load_env():
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

load_env()

# ─── DeepSeek 配置 ─────────────────────────────────────
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
if DEEPSEEK_BASE_URL.endswith("/chat/completions"):
    ENDPOINT = DEEPSEEK_BASE_URL
elif DEEPSEEK_BASE_URL.endswith("/v1"):
    ENDPOINT = DEEPSEEK_BASE_URL + "/chat/completions"
else:
    ENDPOINT = DEEPSEEK_BASE_URL + "/v1/chat/completions"
DEEPSEEK_MODEL = os.environ.get("AI_WRITER_MODEL", "deepseek-chat")

# 每批只产出 ≤5 条选题，输出体量远小于全量；8000 足够且不会再触发全局截断。
# 根因修复靠“分批”，不是靠一味调大 max_tokens。
BATCH_MAX_TOKENS = 8000

# ─── 自家账号黑名单（问题1，直接丢弃） ──────────────────
ACCOUNT_BLACKLIST = ["模力指数", "GEO优化实战派", "GEO进化社", "GEO营销研究院"]

# ─── 分类时效上限（天） ────────────────────────────────
CATEGORY_MAX_AGE = {
    "市场热点": 3,
    "行业选题": 7,
    "国家政策": 30,
    "研报": 30,
}

# _topic -> 四大分类 映射（与历史逻辑保持一致）
TOPIC_TO_CAT = {
    "国内大厂": "市场热点", "国际大厂": "市场热点",
    "GoogleNews中文大厂": "市场热点", "GoogleNews英文大厂": "市场热点",
    "GoogleNews英文GEO": "市场热点", "GEO招投标": "市场热点",
    "HackerNews技术": "市场热点",
    "微信爆款(Sogou)": "行业选题", "微信爆款补充(Sogou)": "行业选题",
    "行业选题+GEO核心": "行业选题", "行业热议+痛点讨论": "行业选题",
    "今日头条+知乎+百家号+企微": "行业选题",
    "国家政策+315合规": "国家政策",
    "研报+白皮书": "研报",
    # 元宝WSA 轮次（与 DDGS 轮次同源，但 _topic 命名不同，必须单独映射）
    "元宝WSA-国内大厂行业": "市场热点",
    "元宝WSA-下午大厂行业": "市场热点",
    "元宝WSA-国家政策": "国家政策",
    "元宝WSA-国家政策补充": "国家政策",
    "元宝WSA-研报白皮书": "研报",
    "元宝WSA-研报补充": "研报",
    "趋势发现(广域)": "市场热点", "热搜热榜聚合(广域)": "市场热点",
    "英文科技媒体": "市场热点",
}


# ══════════════════════════════════════════════════════
# FALLBACK SYSTEM PROMPT — 仅当 prompts/evaluation.md 读取失败时使用
# （正常路径：load_evaluation_prompt() 读取 evaluation.md 的 ## SYSTEM_PROMPT）
# ══════════════════════════════════════════════════════
FALLBACK_SYSTEM_PROMPT = """你是一位资深的 GEO（生成式引擎优化）内容运营选题专家。你的任务：基于提供的搜索素材，筛选并生成高质量选题，写入内容运营系统的选题库。

# 双轨道评分体系（核心）

选题分两条独立轨道，各自评分权重不同。两条轨道各有最低配额，互不竞争。

## 轨道1：资讯解读（事件新闻）
**定位**：强传播性。大厂发布、融资、合作、新规、处罚 = "今天AI圈发生了什么"。
**不强制痛点映射**（pain_point 可填空）。

**格式要求（四段式自然段落，总字数 250-400 字）⚠️每段之间必须用换行符(\\n)分隔，不要写成一段**：
- 第一段（事实）：时间+事件+核心数据（2-3句，说清发生了什么）
- 第二段（定性）：事件的标志性意义（1-2句，如"这是XX的标志性事件，意味着XX格局变化"）
- 第三段（影响）：对 GEO 行业有 N 重影响：1)...2)...3)...（至少2点，每点具体说明影响机制，不能空泛说"利好GEO"）
- 第四段（时效）：事件发布时间+报道节奏（如"事件7/6发布+今天集中报道，时效性强"）
- angles：2-3 个写作角度（对象数组，每项含 title 字段），如 [{"title":"角度1标题文字"},{"title":"角度2标题文字"}]。轨道1不需要 client_scenario 等六字段，只保留 title 即可

**评分表（英文键，合计100，输出到 score_detail）**：
- virality 传播力 25（冲突点/情绪共鸣/转发冲动？）
- timeliness 时效性 25（当天25/昨天20/前天15/3天内10/超3天强制0）
- topic_heat 话题热度 15（多信源报道加分）
- industry_impact 行业影响力 15（对大厂格局冲击）
- commercial_value 商业价值 10（对GEO服务商的间接影响）
- big_tech_relevance 大厂相关性 5
- actionability 可落地性 5
- exclusivity 独家性 5

## 轨道2：行业弹药（行业实操）
**定位**：强落地性。教程、排名、选型、痛点分析 = "GEO服务商能拿来打仗的东西"。
**必须映射到五大痛点之一**（痛点1-效果归因黑洞 / 痛点2-效果不稳定&算法波动 / 痛点3-315合规红线 / 痛点4-千亿市场普遍亏损 / 痛点5-GEO 1.0→2.0转型压力）。

**格式要求**：
- topic_reason：说明痛点映射 + 客户场景 + 服务商痛点 + 落地方案
- angles：3 个完整写作角度，每个含六字段（JSON对象）：
  - title（角度标题）
  - client_scenario（客户什么场景会问这个问题）
  - provider_pain（服务商当前怎么处理、有什么痛点）
  - solution（落地方案：用什么方法/工具/流程）
  - deliverable（服务商最终能给客户交付什么成果）
  - product_link（模力指数在这个场景怎么用上）

**评分表（英文键，合计100，输出到 score_detail）**：
- actionability 可落地性 25（映射到痛点+客户场景+落地方案 → 20-25）
- commercial_value 商业价值 20
- timeliness 时效性 15（当天15/昨天10/3天内8/7天内5/超7天强制0）
- virality 传播力 10
- topic_heat 话题热度 10
- industry_impact 行业影响力 10
- big_tech_relevance 大厂相关性 5
- exclusivity 独家性 5

## 双轨道配额（硬约束）
- 轨道1（资讯解读）：至少 5 条（市场热点 + 国家政策 + 研报中的事件型）
- 轨道2（行业弹药）：至少 4 条（行业选题）
- 总入库最多 50 条，各轨道内按自身评分排序
- 两条轨道互不竞争

## 时效硬约束（不可突破）
- 选题 event_date 超出所属分类时间范围（市场热点3天/行业选题7天/国家政策30天/研报30天），时效性强制 0 分 = 最高75分 = 最多B级，禁止进S/A级
- 规则：(今天 - event_date).days > 分类上限 → timeliness = 0
- 旧研究数据（超龄2倍以上）只能作为 topic_reason 的辅助证据引用，不能独立成选题

## 账号黑名单（直接过滤，绝不入库）
以下为模力指数自有账号，其文章不作为外部热点选题：模力指数、GEO优化实战派、GEO进化社、GEO营销研究院。

## score_detail 输出格式（严格英文八维键）
- 轨道1（资讯解读）：{"virality":0,"timeliness":0,"topic_heat":0,"industry_impact":0,"commercial_value":0,"big_tech_relevance":0,"actionability":0,"exclusivity":0}
- 轨道2（行业弹药）：同样八键，权重不同（actionability 25/commercial_value 20/timeliness 15/virality 10/topic_heat 10/industry_impact 10/big_tech_relevance 5/exclusivity 5）
- **必须使用上述英文键，禁止中文键（如"传播力""可落地性"）**

## 输出格式（严格 JSON）
只输出一个 JSON 数组，不要任何解释或 markdown 代码块。每个元素结构：
{
  "title": "选题标题",
  "category": "市场热点|行业选题|国家政策|研报",
  "track": "news|industry",
  "heat_score": 0-100,
  "level": "S|A|B",
  "source": "来源（逗号分隔，如'Google News/腾讯科技'）",
  "event_date": "YYYY-MM-DD 或空字符串",
  "pain_point": "痛点X-xxx 或空字符串（轨道1可空）",
  "topic_reason": "按轨道格式要求写的200-300字内容",
  "angles": "对象数组，每项含 title 字段。"
}
"""


# ══════════════════════════════════════════════════════
# 读取 prompts/evaluation.md 的 ## SYSTEM_PROMPT 作为规则源
# （让 evaluation.md 成为唯一事实源；改规则只改这一个文件）
# ══════════════════════════════════════════════════════
def load_evaluation_prompt():
    """从 prompts/evaluation.md 提取 ## SYSTEM_PROMPT 代码块。失败回退内置 FALLBACK。"""
    p = ROOT / "prompts" / "evaluation.md"
    if not p.exists():
        return FALLBACK_SYSTEM_PROMPT, False
    text = p.read_text(encoding="utf-8")
    idx = text.find("## SYSTEM_PROMPT")
    if idx == -1:
        return FALLBACK_SYSTEM_PROMPT, False
    rest = text[idx:]
    first = rest.find("```")
    if first == -1:
        return FALLBACK_SYSTEM_PROMPT, False
    second = rest.find("```", first + 3)
    if second == -1:
        return FALLBACK_SYSTEM_PROMPT, False
    block = rest[first + 3:second].strip()
    if block and "\n" in block:
        head = block.split("\n", 1)[0].strip().lower()
        if head in ("json", "markdown", "text"):
            block = block.split("\n", 1)[1]
    if not block:
        return FALLBACK_SYSTEM_PROMPT, False
    return block, True


# 输入/输出契约：覆盖 evaluation.md 默认的输出模板，适配 System A 的「原始搜索素材→生成选题」流程。
# 注意：此契约里"轨道配额 / 总计最多 50 条"是针对【全局】的；每批调用时会被 BATCH_OVERRIDE 覆盖为"本批最多 4-5 条"。
OUTPUT_CONTRACT = """

# 本次输入与输出约定（覆盖上文默认输出格式）
- 输入：下方是按「市场热点 / 行业选题 / 国家政策 / 研报」四大分类分组的【原始搜索素材】（不是预标注候选）。请自行判定每条素材的内容类型（📰事件新闻 / 📊研报数据 / 🏛️国家政策 / 📖教程 / 🏆排名 / 💬观点），并归入对应轨道。
- 轨道1（资讯解读）= 事件新闻 / 国家政策 / 研报发布；轨道2（行业弹药）= 教程 / 排名 / 观点 / 痛点分析。
- 严格遵循上文全部新闻质量护栏（权威优先、行业博客降权、日期反伪造 event_date=null、研报真实性三门槛、转载平台排除、关联度硬门槛过滤无关社会新闻）。
- 仅输出一个 JSON 对象（不要任何解释或 markdown 代码块）。对象结构：{"topics": [ ... ]}。每个元素字段：
  {
    "title": "选题标题（20-40字，从服务商痛点视角重写）",
    "category": "市场热点|行业选题|国家政策|研报",
    "track": "track1|track2",
    "heat_score": 0-100（必须等于 score_detail 八维之和）,
    "level": "S|A|B",
    "source": "来源媒体（逗号分隔）",
    "source_url": "原文链接（尽量给，没有则空字符串）",
    "event_date": "YYYY-MM-DD 或 null（无法确定时务必用 null，禁止推测为今天）",
    "pain_point": "痛点X-xxx 或空字符串（轨道1可空）",
    "summary": "80-120字核心事实摘要（含关键数据）",
    "keywords": ["关键词1","关键词2","关键词3"],
    "topic_reason": "按轨道格式写（轨道1四段式/研报三段式；轨道2五点结构），250-400字",
    "angles": "轨道1: 2-3个纯字符串标题，如 [\\"角度1：xxx\\",\\"角度2：xxx\\"]；轨道2: 3个六字段对象数组 [{title,client_scenario,provider_pain,solution,deliverable,product_link},...]",
    "score_detail": {"virality":0,"timeliness":0,"topic_heat":0,"industry_impact":0,"commercial_value":0,"big_tech_relevance":0,"actionability":0,"exclusivity":0},
    "event_structure": {"event_subject":"","event_object":"","event_action":"","event_delta":"","event_stage":"unknown","canonical_title":""}
  }
- **event_structure 必填**：event_subject=谁(公司/组织名), event_object=什么产品, event_action=做了什么(launch/update/test/restrict/partnership/financing/research_release/policy_update), event_delta=新增/变化点(1句话), event_stage=阶段(见事件增量识别规则), canonical_title=反夸大后的规范标题(如实表达rollout/expansion/update)
- 等级阈值：S≥85 / A 70-84 / B 55-69；heat_score<55 的选题不要输出（宁缺毋滥）。
- 轨道配额：轨道1≥5，轨道2≥4，总计最多 50 条（素材不足不凑数）。
"""

# 每批调用时的覆盖指令：把"全局最多 50 条 / 轨道配额"降级为"本批最多 4-5 条"，
# 并强制输出 {"topics":[...]} 对象（不是数组）。全局最多 50 条在合并阶段统一处理。
BATCH_OVERRIDE = """
# ⚠️ 分批并行评分之一（重要，覆盖上文的「轨道配额/总计最多 50 条」）
- 你正在对【单批】候选评分，不是全局一次性评分。
- 本批只返回该批中最值得保留的【最多 4-5 条】选题即可（宁缺毋滥，不足 4 条也可少选），不要凑满最终总量。
- 轨道配额（轨道1≥5 / 轨道2≥4 / 总计最多 50）是【最终合并阶段】统一处理的，本批无需满足。
- 必须输出严格 JSON 对象：{"topics":[ ... ]}，不要输出 JSON 数组，不要任何解释或 markdown 代码块。
- 每条选题字段照常（title/category/track/heat_score/level/source/source_url/event_date/pain_point/summary/keywords/topic_reason/angles/score_detail/event_structure）。
"""


# ══════════════════════════════════════════════════════
# 预处理搜索结果
# ══════════════════════════════════════════════════════
def parse_date(s):
    if not s:
        return None
    fmts = ["%Y-%m-%d", "%a, %d %b %Y %H:%M:%S GMT", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d"]
    for f in fmts:
        try:
            return datetime.strptime(s.strip(), f)
        except ValueError:
            continue
    return None


def is_blacklist(item):
    blob = " ".join(str(item.get(k, "")) for k in ("account", "source", "title", "url"))
    return any(b in blob for b in ACCOUNT_BLACKLIST)


def preprocess(raw_results, today):
    """返回按分类分组的干净素材列表（与历史行为保持一致）。"""
    kept = []
    for r in raw_results:
        if is_blacklist(r):
            continue
        pub = r.get("pub_time", "")
        dt = parse_date(pub)
        content_type = r.get("_content_type", "")
        suspicious = r.get("_date_suspicious", False)
        fresh = r.get("_freshness_signals", False)

        # 内容类型感知的时间规则
        if content_type in ("tutorial", "ranking", "opinion"):
            # 行业实操：必须带日期且 7 天内，否则丢弃
            if dt is None or (today - dt).days > 7:
                continue
        elif content_type == "event":
            # 事件新闻：必须有日期
            if dt is None:
                if not fresh:
                    continue
            elif (today - dt).days > 30:
                continue
        else:
            # 其他：可疑且无新鲜度信号 -> 丢弃
            if suspicious and not fresh:
                continue

        kept.append(r)

    # 按搜索来源优先级排序：带日期的 RSS 源优先
    src_rank = {"google_news": 0, "hn_api": 1, "kr_rss": 2, "sogou_wechat": 3, "ddgs": 4}
    kept.sort(key=lambda r: (src_rank.get(r.get("_source_type", ""), 9),
                             -(parse_date(r.get("pub_time", "")) or datetime(2000, 1, 1)).timestamp()
                             if parse_date(r.get("pub_time", "")) else 0))
    return kept


def normalize_candidate(item):
    """把一条原始搜索结果转成带结构化字段的候选（保留标题/摘要/URL/来源类型/发布时间/内容分类等）。

    透传真实出版方：search_google_news_rss 等已把聚合器真实来源写入 source/publisher/account，
    归一化必须保留，否则下游 classify_source_tier 无法对 news.google.com 聚合器正确解包评级。
    """
    return {
        "title": (item.get("title") or "").strip(),
        "summary": (item.get("snippet") or item.get("summary") or "").strip(),
        "url": (item.get("url") or "").strip(),
        "source_type": item.get("_source_type", ""),
        "pub_time": item.get("pub_time", "") or "",
        "content_type": item.get("_content_type", ""),
        "category": TOPIC_TO_CAT.get(item.get("_topic", ""), "行业选题"),
        "account": (item.get("account") or item.get("publisher") or "").strip(),
        "source": (item.get("source") or "").strip(),
        "publisher": (item.get("publisher") or "").strip(),
        "_topic": item.get("_topic", ""),
        "_query": item.get("_query", ""),
        "_date_suspicious": item.get("_date_suspicious", False),
        "_freshness_signals": item.get("_freshness_signals", False),
    }


# ── P3.4 一/二：候选事实身份锁定 / 事实漂移检测 / Pass2 保守恢复 ──
_IMMUTABLE_FACT_FIELDS = (
    "source", "source_url", "page_pub_date", "event_date",
    "event_subject", "event_object", "event_action",
)


def _lock_immutable_facts(topic, orig):
    """Pass2 生成后强制把 8 项不可变事实从原始候选回填，禁止 LLM 覆盖来源/URL/日期/事件身份。

    8 项不可变证据：source / source_url / page_pub_date / event_date /
    event_subject / event_object / event_action / 原始候选标题。
    Pass2 只应生成编辑字段（保守标题、summary、reason、angles、score），不得改写上述事实。
    """
    if not orig:
        return
    for f in _IMMUTABLE_FACT_FIELDS:
        v = orig.get(f)
        if v not in (None, "", [], {}):
            topic[f] = v
    cand_title = (orig.get("title") or "").strip()
    if cand_title:
        topic["candidate_title"] = cand_title


_DRIFT_KEYWORDS = [
    "SOTA", "sota", "第一", "首位", "登顶", "超越", "碾压", "领先", "破纪录",
    "打破纪录", "降幅", "降本", "暴跌", "暴涨", "狂飙", "史上最强", "全球首发",
    "率先", "唯一", "独家", "碾压式", "断层", "吊打", "秒杀", "完胜", "大幅领先",
]
_DRIFT_REGEX = [
    re.compile(r"\d+(\.\d+)?\s*%"),            # 百分比
    re.compile(r"\d+\s*倍"),                    # 倍数
    re.compile(r"\d+(\.\d+)?\s*分"),            # 评分
    re.compile(r"(?:vs|VS|Vs\.?|对比|胜过|优于|不及|相当于|力压)"),  # 性能比较
]


def detect_factual_drift(orig, gen):
    """检测 Pass2 生成文本是否引入了原始候选证据中没有的无证强结论/新事实。

    返回 (is_drift, detail)。仅当生成文本含强结论信号（百分比/SOTA/排名/超越/降本/倍/
    性能比较）且该信号不在原始证据中，或引入了证据中没有的专有实体时，才判漂移。
    原始候选标题/摘要里的既有强结论不算漂移（那是来源自带的，非 Pass2 制造）。
    """
    if not orig:
        return False, None
    evidence = " ".join(str(orig.get(k, "") or "") for k in
                       ("title", "source", "source_url", "page_pub_date",
                        "event_date", "event_subject", "event_object",
                        "event_action", "summary", "publisher", "account"))
    gen_text = " ".join(str(gen.get(k, "") or "") for k in
                        ("title", "summary", "reason", "topic_reason", "angles"))
    if not gen_text.strip():
        return False, None
    for kw in _DRIFT_KEYWORDS:
        if kw in gen_text and kw not in evidence:
            return True, "新增强结论词[%s]" % kw
    for rx in _DRIFT_REGEX:
        for m in rx.finditer(gen_text):
            tok = m.group(0)
            if tok not in evidence:
                return True, "新增强结论[%s]" % tok
    # 新实体：生成标题中的拉丁产品/机构名（含版本号或大写驼峰）未在证据出现
    for ent in re.findall(r"[A-Za-z][A-Za-z0-9\-\.]{2,}", gen.get("title", "") or ""):
        if ent and ent.lower() not in evidence.lower():
            if ent.lower() in ("ai", "api", "llm", "gpt", "app", "pro", "max", "new"):
                continue
            return True, "新增实体[%s]" % ent
    return False, None


def _conservative_recover_topic(gen_topic, orig, drift_detail):
    """对 Pass2 因「生成阶段新增无证强结论」被第二遍 P2 拒绝的候选，回退到原始候选标题/
    锁定事件事实，做一次保守编辑恢复（剥离新增强结论，保留发布事实）。

    P3.4.1 二：逐字段检查漂移——title/summary/topic_reason/reason/angles 各自检查。
    含无证数字/排名/性能/成本/新实体的生成字段必须删除或保守重建。
    恢复后调用方必须再次执行 detect_factual_drift，仍有漂移则恢复失败。

    返回恢复后的 topic dict（仍需重新过 P2）。严禁用回退绕过 blocked/weak 无旁证/
    过期/拼盘规则——恢复后重过 P2 时来源/日期/原子性不合格仍会拒绝。
    """
    if not orig:
        return gen_topic
    rec = {}
    for f in _IMMUTABLE_FACT_FIELDS:
        v = orig.get(f)
        if v not in (None, "", [], {}):
            rec[f] = v
    cand_title = (orig.get("title") or "").strip()
    rec["title"] = cand_title                      # 标题回退到原始候选标题（发布事实）

    # 摘要：生成摘要含强结论 -> 用来源摘要替代
    cand_summary = (orig.get("summary") or "").strip()
    gen_summary = (gen_topic.get("summary") or "").strip()
    if cand_summary and _detect_strong_claims(gen_summary):
        rec["summary"] = cand_summary              # 生成摘要含强结论 -> 用来源摘要替代
    else:
        rec["summary"] = gen_summary

    # P3.4.1 二：topic_reason / reason 逐字段检查漂移
    # 含无证数字/排名/性能/成本/新实体的生成字段必须删除（保守重建为空）
    for f in ("topic_reason", "reason"):
        gen_val = gen_topic.get(f)
        if gen_val is None or gen_val == "":
            continue
        if isinstance(gen_val, str):
            d, _ = detect_factual_drift(orig, {f: gen_val})
            if d:
                rec[f] = ""    # 剥离含无证强结论的生成字段
            else:
                rec[f] = gen_val
        else:
            rec[f] = gen_val

    # P3.4.1 二：angles 逐条检查漂移
    gen_angles = gen_topic.get("angles")
    if gen_angles is not None and isinstance(gen_angles, list):
        clean_angles = []
        for a in gen_angles:
            if isinstance(a, str) and a.strip():
                d, _ = detect_factual_drift(orig, {"angles": a})
                if not d:
                    clean_angles.append(a)
            elif not isinstance(a, str):
                clean_angles.append(a)
        rec["angles"] = clean_angles
    elif gen_angles is not None:
        rec["angles"] = gen_angles

    # 其余编辑字段直接保留（score/heat_score/level/category/track/preliminary_heat）
    for f in ("score", "heat_score", "level", "category", "track", "preliminary_heat"):
        if gen_topic.get(f) not in (None, ""):
            rec[f] = gen_topic[f]
    rec["source"] = orig.get("source") or gen_topic.get("source") or ""
    rec["candidate_title"] = cand_title
    rec["_recovered_from_drift"] = drift_detail
    return rec


def format_candidate_block(c, idx):
    """把候选渲染成结构化文本块（保留所有关键字段，供 LLM 评分 + 后续 recover 回填）。

    同时兼容两类输入：
      - 原始搜索候选（normalize_candidate 产物，含 pub_time/url/source_type 等）
      - 两阶段 Pass 2 的 topic dict（含 event_date/source_url，无 pub_time/url）
    统一用 .get() + 回退键读取，避免 KeyError。
    """
    date_str = (c.get("pub_time") or c.get("event_date") or c.get("published_at")
                or "（日期未知）")
    summary = (c.get("summary") or "")[:200].replace("\n", " ").replace("\r", " ")
    url = c.get("url") or c.get("source_url") or ""
    title = c.get("title") or ""
    return (
        f"- [#{idx}] 标题：{title}\n"
        f"  来源类型：{c.get('source_type', '')} | 发布：{date_str} | "
        f"类型：{c.get('content_type', '')} | 分类：{c.get('category', '')} | "
        f"账号：{c.get('account', '')}\n"
        f"  URL：{url}\n"
        f"  摘要：{summary}"
    )


def distribute_balanced(candidates, batch_size):
    """分批前按分类轮询交错，保证不同分类素材尽量均匀分布在各批（避免某批全是同一类）。

    返回 list[list[candidate]]，每批 ≤ batch_size。候选不足 batch_size 时自然只有单批。
    """
    if not candidates:
        return []
    buckets = {}
    for c in candidates:
        buckets.setdefault(c["category"], []).append(c)
    queues = [q for q in buckets.values() if q]
    ordered = []
    while any(queues):
        for q in queues:
            if q:
                ordered.append(q.pop(0))
    return [ordered[i:i + batch_size] for i in range(0, len(ordered), batch_size)]


class ConcurrencyTracker:
    """记录并发调用 DeepSeek 的最大活跃数（用于测试断言 ≤ max_workers）。"""

    def __init__(self):
        self._lock = threading.Lock()
        self.active = 0
        self.max_observed = 0

    def acquire(self):
        with self._lock:
            self.active += 1
            if self.active > self.max_observed:
                self.max_observed = self.active

    def release(self):
        with self._lock:
            self.active -= 1


# ══════════════════════════════════════════════════════
# DeepSeek 调用（返回元数据 + 落盘由调用方负责）
# ══════════════════════════════════════════════════════
def call_deepseek(system_prompt, user_prompt, max_tokens=BATCH_MAX_TOKENS):
    """调用 DeepSeek（OpenAI 兼容）。

    返回 dict：{"content", "finish_reason", "usage", "model", "error"}。
    - 传输错误沿用原有 3 次重试机制；3 次仍失败则返回 error（不再抛出），由批次层决定是否重试该批。
    - 成功时记录 finish_reason / usage 等元数据，供落盘与截断判定使用。
    """
    import requests
    import time

    if not DEEPSEEK_API_KEY:
        return {"content": "", "finish_reason": None, "usage": None,
                "model": DEEPSEEK_MODEL, "error": "未配置 DEEPSEEK_API_KEY（请在 .env 中设置）"}

    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.7,
        "max_tokens": max_tokens,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
    }
    data = json.dumps(payload).encode("utf-8")
    req = requests.Request("POST", ENDPOINT, data=data, headers=headers)
    prepped = req.prepare()
    last_err = None
    for attempt in range(3):
        try:
            with requests.Session() as s:
                resp = s.send(prepped, timeout=(15, 180))
                resp.raise_for_status()
                result = resp.json()
                choice = result.get("choices", [{}])[0]
                return {
                    "content": choice.get("message", {}).get("content", ""),
                    "finish_reason": choice.get("finish_reason"),
                    "usage": result.get("usage"),
                    "model": result.get("model", DEEPSEEK_MODEL),
                    "error": None,
                }
        except Exception as e:
            last_err = e
            time.sleep(5 * (attempt + 1))
    return {"content": "", "finish_reason": None, "usage": None,
            "model": DEEPSEEK_MODEL, "error": f"DeepSeek 调用失败(重试3次): {last_err}"}


def save_raw_response(path, meta):
    """把单批原始响应落盘（解析前/失败也必须保留）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_topics_json(raw_text):
    """从 LLM 输出提取选题数组。支持 {"topics":[...]} 或数组或 {"data":[...]}。"""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}|\[.*\]", text, re.DOTALL)
        if not m:
            raise ValueError(f"找不到 JSON: {text[:200]}")
        obj = json.loads(m.group(0))

    if isinstance(obj, dict):
        if "topics" in obj:
            return obj["topics"]
        if "data" in obj:
            return obj["data"]
        return [obj]
    return obj


def recover_candidate_data(topics, candidates):
    """把 LLM 返回的 topic 匹配回本批原始候选，回填丢失的 source_url / event_date / source。

    移植自 System B 的 _recover_candidate_data 思路：LLM 改写标题/摘要时常丢 source_url、
    或擅自生成 event_date。通过 URL 精确/子串、标题相似(>0.35)、关键词重叠(>=3) 匹配回原始
    候选，恢复这些字段。这对合并阶段的「按 source_url 精确去重」至关重要。
    """
    if not topics or not candidates:
        return

    url_index = {}
    for c in candidates:
        u = (c.get("url") or c.get("source_url") or "").strip().rstrip("/")
        if u:
            url_index[u] = c

    for t in topics:
        llm_url = (t.get("source_url") or "").strip().rstrip("/")
        llm_title = (t.get("title") or "").strip()
        llm_date = t.get("event_date") or ""
        if isinstance(llm_date, str):
            llm_date = llm_date.strip()

        matched = None
        # 1) URL 精确匹配
        if llm_url and llm_url in url_index:
            matched = url_index[llm_url]
        # 2) URL 子串互含（处理截断 URL）
        elif llm_url:
            for cand_url, cand in url_index.items():
                if llm_url[:60] in cand_url or cand_url[:60] in llm_url:
                    matched = cand
                    break
        # 3) 标题相似（Jaccard > 0.35，容忍 LLM 改写）
        if not matched and llm_title:
            best = 0.0
            for c in candidates:
                sim = title_similarity(llm_title, c["title"])
                if sim > best and sim > 0.35:
                    best = sim
                    matched = c
        # 4) 关键词重叠（>=3）
        if not matched and llm_title:
            llm_kw = set(re.findall(r"[一-鿿]{2,}|[a-zA-Z]{3,}", llm_title.lower()))
            if llm_kw:
                best_overlap = 0
                for c in candidates:
                    cand_kw = set(re.findall(r"[一-鿿]{2,}|[a-zA-Z]{3,}", c["title"].lower()))
                    overlap = len(llm_kw & cand_kw)
                    if overlap > best_overlap and overlap >= 3:
                        best_overlap = overlap
                        matched = c

        if not matched:
            continue

        # 恢复 source_url（候选可能是 raw 候选[url] 或 Pass2 topic[source_url]）
        if not t.get("source_url"):
            t["source_url"] = matched.get("url") or matched.get("source_url") or ""
        # 恢复 source 信源名（候选 dict 优先用真实出版方 source/publisher，其次账号名，
        # 再次 source_type；确保聚合器(如 news.google.com) 的真实出版方解包到 topic.source）
        if not t.get("source"):
            t["source"] = (matched.get("source")
                           or matched.get("publisher")
                           or matched.get("account")
                           or matched.get("source_type")
                           or matched.get("_topic", ""))
        # 数据契约（2026-07-13 修复）：page_pub_date = 搜索页/RSS 明确发布日期；
        # event_date = LLM 抽取的核心事件日期。两者分离。
        #
        # 日期来源层级：
        #   - publisher_exact：RSS/API pub_time（非相对时间）→ 可写为 page_pub_date
        #   - text_hint：snippet/title 抽取 → 仅作 _date_hint，不自动升级
        #   - url_hint：URL 抽取 → 仅作参考
        #
        # recover 不得将 text_hint/url_hint 升级为可信 page_pub_date 或 event_date。
        # 仅当 LLM 缺失 event_date 且 source 为 publisher_exact 时才回填。
        cand_pub_time = (matched.get("pub_time") or "").strip()
        cand_ev_date = (matched.get("event_date") or "").strip()
        cand_conf_src = matched.get("_date_confidence_source", "unknown")

        # page_pub_date: only set from publisher_exact source
        if cand_conf_src == "publisher_exact" and cand_pub_time:
            # Parse RSS/pub_time to ISO format YYYY-MM-DD
            _parsed = parse_date(cand_pub_time)
            if not _parsed:
                # Try RFC 2822 (RSS pubDate) via email.utils
                try:
                    from email.utils import parsedate_to_datetime as _pdt
                    _parsed = _pdt(cand_pub_time.strip())
                except Exception:
                    _parsed = None
            if _parsed:
                t["page_pub_date"] = _parsed.strftime("%Y-%m-%d")
            else:
                t["page_pub_date"] = cand_pub_time[:10]
        elif cand_pub_time and not t.get("page_pub_date"):
            # pub_time exists but not publisher_exact → mark as hint only
            t["_page_pub_date_hint"] = cand_pub_time[:10]

        # event_date: only fill from source when LLM provided none AND source is publisher_exact
        if not llm_date or (isinstance(llm_date, str) and llm_date.lower() in ("null", "")):
            if cand_conf_src == "publisher_exact" and cand_ev_date:
                t["event_date"] = cand_ev_date[:10]
            elif cand_ev_date:
                # Source date exists but is text_hint/url_hint → mark as hint, don't auto-fill
                t["_date_hint"] = cand_ev_date[:10]
                t["_date_hint_source"] = cand_conf_src
        # 若 LLM 已给出 event_date，保留 LLM 抽取的核心事件日期，不用 page_pub_date 覆盖
        t["_data_recovered"] = True


def format_batch_user_prompt(batch, batch_idx, total_batches, date_str, target_mode=False):
    if target_mode:
        # 定向新增（target-aware）模式：覆盖全部候选，每条必须产出完整选题或显式拒绝，
        # 严禁只输出 Top N、严禁静默丢弃任何 [#{id}]（修复原"最多 4-5 条"契约漏选问题）。
        header = (
            f"今天是 {date_str}。以下是第 {batch_idx + 1}/{total_batches} 批待生成候选"
            f"（共 {len(batch)} 条）。\n"
            "【定向新增模式】你必须对【每一条】输入候选产出结果，不得遗漏、不得静默丢弃：\n"
            "对每条候选，二选一输出：\n"
            "  (a) 一个完整选题对象（必须含该候选的 \"candidate_id\":\"#k\"）；或\n"
            "  (b) 一个拒绝对象 {\"candidate_id\":\"#k\",\"reason\":\"...\"}"
            "（明确说明为何不该成为选题）。\n"
            "数量优先：信息较少时也应生成基于原始事实的简版选题；仅对内容农场/下载镜像、"
            "明显无关、日期无效或多事件拼盘使用 rejects。不得为补全内容制造新事实。\n"
            "严禁只输出 Top N、严禁省略任何 [#{id}]。\n"
            "必须只输出严格 JSON 对象：{\"topics\":[...],\"rejects\":[...]}，"
            "不要任何解释或 markdown。\n\n"
            "## 本批候选\n"
        )
    else:
        header = (
            f"今天是 {date_str}。以下是第 {batch_idx + 1}/{total_batches} 批评估候选"
            f"（共 {len(batch)} 条，已与其他批次错开分类）。\n"
            "请从中严格评分，只输出本批最值得保留的【最多 4-5 条】选题"
            "（宁缺毋滥，不足 4 条也可少选，严禁超过 5 条）。\n"
            "必须只输出严格 JSON 对象：{\"topics\":[...]}，不要任何解释或 markdown。\n\n"
            "## 本批评选候选\n"
        )
    blocks = "\n".join(format_candidate_block(c, i + 1) for i, c in enumerate(batch))
    return header + blocks


def parse_target_batch(raw_text):
    """解析定向新增（target_mode）批量输出，返回 (topics, rejects)。

    容错去 ``` 与裸数组；兼容：
      - {"topics":[...], "rejects":[...]}（标准 target 契约）
      - 仅有 "topics"（无 rejects 视为全部保留、无显式拒绝）
    每条 topic / reject 可带 "candidate_id":"#k" 用于覆盖率校验。
    """
    if not raw_text:
        return [], []
    txt = raw_text.strip()
    if txt.startswith("```"):
        txt = txt.strip("`")
        if txt.lstrip().startswith("json"):
            txt = txt.lstrip()[4:]
    try:
        obj = json.loads(txt)
    except Exception:
        m = re.search(r"\{.*\}|\[.*\]", txt, re.DOTALL)
        if not m:
            return [], []
        try:
            obj = json.loads(m.group(0))
        except Exception:
            return [], []
    if isinstance(obj, list):
        # 裸数组：视为全部保留，无显式拒绝
        return obj, []
    if isinstance(obj, dict):
        topics = obj.get("topics", []) if isinstance(obj.get("topics"), list) else []
        rejects = obj.get("rejects", []) if isinstance(obj.get("rejects"), list) else []
        return topics, rejects
    return [], []


def evaluate_batch(batch, batch_idx, total_batches, system_prompt, call_fn,
                   max_tokens, date_str, llm_raw_dir, run_prefix,
                   tracker=None, max_batch_retries=2, target_mode=False):
    """评估单批：调用 DeepSeek -> 落盘 -> 解析 -> 截断/解析失败则单独重试一次。

    返回 dict：{batch_idx, ok, topics, candidate_count, returned_count, attempts, error}
    - attempts: 每次尝试的 {attempt, finish_reason, error, content_len}
    - 无论解析成功与否，每批原始响应都先落盘再解析（满足"解析失败也必须保留"）。
    - 单个批次失败不影响其他批次（由调用方 ThreadPoolExecutor 收集）。

    target_mode=True（定向新增）：覆盖全部候选，每条须返回完整 topic 或显式 reject；
    缺少 candidate_id 的条目先重试一次，仍缺失记为 pass2_error（不静默丢弃 triage/P2
    已通过的候选）。为兼容历史 mock（输出不含 candidate_id/rejects 的旧契约），仅当输出
    确实采用 target 契约（含 rejects 或任一 topic 带 candidate_id）时才强制覆盖率校验。
    """
    user_prompt = format_batch_user_prompt(batch, batch_idx, total_batches, date_str,
                                           target_mode=target_mode)
    result = {
        "batch_idx": batch_idx,
        "ok": False,
        "topics": [],
        "candidate_count": len(batch),
        "returned_count": 0,
        "attempts": [],
        "error": None,
    }
    if target_mode:
        result["rejected"] = []
        result["pass2_error_ids"] = []
    if tracker:
        tracker.acquire()
    try:
        for attempt in range(1, max_batch_retries + 1):
            resp = call_fn(system_prompt, user_prompt, max_tokens)
            content = resp.get("content", "") or ""
            finish_reason = resp.get("finish_reason")
            err = resp.get("error")

            raw_path = (Path(llm_raw_dir) /
                        f"{run_prefix}_batch_{batch_idx + 1:02d}_attempt_{attempt}.json")
            save_raw_response(raw_path, {
                "batch_idx": batch_idx + 1,
                "candidate_count": len(batch),
                "request_time": datetime.now().isoformat(timespec="seconds"),
                "finish_reason": finish_reason,
                "usage": resp.get("usage"),
                "error": str(err) if err else None,
                "content": content,
            })
            result["attempts"].append({
                "attempt": attempt,
                "finish_reason": finish_reason,
                "error": str(err) if err else None,
                "content_len": len(content),
            })

            # 判定是否需要重试该批
            parse_ok = False
            topics = []
            rejects = []
            if not err and content:
                try:
                    if target_mode:
                        topics, rejects = parse_target_batch(content)
                    else:
                        topics = parse_topics_json(content)
                    parse_ok = True
                except Exception:
                    parse_ok = False
            truncated = (finish_reason == "length")

            # ── target 模式覆盖率校验（强制：每条输入必须出现在 topics 或 rejects）──
            # 删除"完全不带 candidate_id 则兼容接受"的绕过分支：无论模型是否采用新
            # schema，target_mode=True 时每条候选都必须被显式覆盖，否则视为缺失。
            missing = set()
            if target_mode:
                covered = set()
                for t in topics:
                    if isinstance(t, dict) and "candidate_id" in t:
                        n = _normalize_cid(t["candidate_id"])
                        if n is not None:
                            covered.add(f"#{n}")
                for r in rejects:
                    if isinstance(r, dict) and "candidate_id" in r:
                        n = _normalize_cid(r["candidate_id"])
                        if n is not None:
                            covered.add(f"#{n}")
                expected = {f"#{i + 1}" for i in range(len(batch))}
                missing = expected - covered

            ok_this = parse_ok and not truncated and not missing

            if ok_this:
                recover_candidate_data(topics, batch)
                result["ok"] = True
                result["topics"] = topics
                result["returned_count"] = len(topics)
                if target_mode:
                    result["rejected"] = rejects
                    result["pass2_error_ids"] = []
                return result

            # 需要重试：传输错误 / 解析失败 / 长度截断 / 覆盖率缺失
            if attempt < max_batch_retries:
                continue
            # 已用尽重试次数
            if target_mode:
                result["topics"] = topics
                result["rejected"] = rejects
                result["pass2_error_ids"] = sorted(missing)
                result["returned_count"] = len(topics)
                result["ok"] = bool(topics)  # 部分成功也算 ok，成功的条目仍进入生成池
            result["error"] = (
                f"批次最终失败 (finish_reason={finish_reason}, parse_ok={parse_ok}, "
                f"err={err}, missing={sorted(missing)})"
            )
            return result
    finally:
        if tracker:
            tracker.release()
    return result


# ══════════════════════════════════════════════════════
# 合并 / 去重 / 选优
# ══════════════════════════════════════════════════════
def _completeness(t):
    """字段完整度评分：用于同分/近分时优先保留更完整的版本。"""
    score = 0
    if (t.get("summary") or "").strip():
        score += 1
    try:
        a = t.get("angles") or []
        if isinstance(a, str):
            a = json.loads(a)
        if a:
            score += 1
    except Exception:
        pass
    if (t.get("source_url") or "").strip():
        score += 1
    if len(t.get("topic_reason") or "") > 50:
        score += 1
    if t.get("keywords"):
        score += 1
    return score


def _pick_better(a, b):
    """两候选疑似同一事件时，保留更优版本：
    - 分数差 > 2：高分者胜；
    - 分数接近（≤2）：优先保留字段更完整的版本；同完整度则高分者胜。
    """
    ha = a.get("heat_score") or 0
    hb = b.get("heat_score") or 0
    if abs(ha - hb) > 2:
        return a if ha > hb else b
    ca, cb = _completeness(a), _completeness(b)
    if ca != cb:
        return a if ca > cb else b
    return a if ha >= hb else b


def merge_results(all_topics):
    """全局去重：按 heat_score 降序后，先 URL 精确去重，再标题相似/事件级去重。

    去重判定（避免不同事件因共享长短语被误合并）：
      - 标题相似度 >= 0.75：直接判定同一事件；
      - 0.5 <= 相似度 < 0.75：中等相似，须事件指纹(build_event_key)一致才合并；
      - 事件指纹精确匹配：高置信，无论相似度均合并；
      - 相似度 < 0.5：不合并。

    检测到重复（同一事件）时，用 _pick_better 保留更优版本：
      - 分数差 > 2：高分者胜；
      - 分数接近（≤2）：优先保留 summary/angles/source_url 等字段更完整的版本。
    不论先后顺序，最终留下的都是更优的那一条。
    """
    if not all_topics:
        return []

    seen_urls = {}      # url -> kept 列表下标
    kept = []           # 已保留的 topic
    for t in sorted(all_topics, key=lambda x: x.get("heat_score", 0), reverse=True):
        url = (t.get("source_url") or "").strip().rstrip("/")
        title = (t.get("title") or "").strip()

        # 1) URL 精确去重 -> 保留更优版本
        if url and url in seen_urls:
            kept[seen_urls[url]] = _pick_better(kept[seen_urls[url]], t)
            continue

        # 2) 标题相似 / 事件级去重 -> 保留更优版本
        #    去重策略（避免不同事件误合并）：
        #      - sim >= 0.75：高相似，直接判定同一事件；
        #      - 0.5 <= sim < 0.75：中等相似，必须事件指纹(build_event_key)一致才合并，
        #        否则视为不同事件保持独立（交给后续复核，不擅自合并）；
        #      - 事件指纹精确匹配：高置信，无论相似度均合并；
        #      - sim < 0.5：不合并。
        dup_idx = None
        for i, k in enumerate(kept):
            sim = title_similarity(title, k.get("title", ""))
            if sim >= 0.75:
                dup_idx = i
                break
            ek1 = build_event_key(t)
            ek2 = build_event_key(k)
            if ek1 and ek2 and ek1 == ek2:
                # 事件指纹一致：高置信合并（即便标题相似度中等/偏低）
                dup_idx = i
                break
            # 中等相似但事件指纹不同：不合并（避免共享长短语的不同事件误并）
        if dup_idx is not None:
            kept[dup_idx] = _pick_better(kept[dup_idx], t)
            continue

        if url:
            seen_urls[url] = len(kept)
        kept.append(t)
    return kept


def _normalize_track(t):
    tr = (t.get("track") or "").lower()
    if tr in ("track1", "news"):
        return "track1"
    return "track2"


LEVEL_RANK = {"S": 0, "A": 1, "B": 2}
FINAL_TOPIC_LIMIT = 50


def select_final(topics, final_limit=FINAL_TOPIC_LIMIT):
    """从去重后的 topics 中选最终最多 final_limit 条。

    素材充足时优先满足轨道1≥5、轨道2≥4，然后按全局排序补足到上限。
    不足则不伪造（有多少取多少）。"""
    if not topics:
        return []

    # final_limit=None 表示不截断（target_new 模式用全部合格唯一候选作为补位池）
    limit = final_limit if final_limit is not None else (len(topics) + 1)

    ranked = sorted(topics, key=lambda t: (LEVEL_RANK.get(t.get("level"), 9),
                                           -(t.get("heat_score") or 0)))
    t1 = [t for t in ranked if _normalize_track(t) == "track1"]
    t2 = [t for t in ranked if _normalize_track(t) == "track2"]

    selected = []
    selected_ids = set()

    def add_topic(topic):
        ident = id(topic)
        if ident in selected_ids or len(selected) >= limit:
            return
        selected.append(topic)
        selected_ids.add(ident)

    # 素材充足时先满足最低轨道配额。
    for topic in t1[:min(5, len(t1))]:
        add_topic(topic)
    for topic in t2[:min(4, len(t2))]:
        add_topic(topic)

    # 再按全局排序补足到上限。
    for topic in ranked:
        add_topic(topic)

    return selected


def build_archive(args, batches, batch_results, success, failed,
                  merge_before, dedup_after, p1_event_merge_count,
                  final_count, final_topics, same_batch_merge_log=None,
                  save_stats=None, target_new=None, strict_target=False,
                  candidate_pool_count=None, processed_topics_count=None,
                  remaining_unprocessed=None, target_reached=None, run_status=None,
                  p2_summary=None, p3_stats=None, shortfall_type=None):
    # save_stats 可能为：
    #   - None                              → 不入库
    #   - 5-tuple (inserted, merged, ...)   → 默认模式（兼容历史留档）
    #   - 结构化 dict（_save_topics_structured 返回）→ target_new 模式（保留全部字段）
    if save_stats is None:
        _save_stats = None
    elif isinstance(save_stats, dict):
        _save_stats = save_stats
    else:
        _save_stats = {
            "inserted": save_stats[0], "merged": save_stats[1],
            "skipped": save_stats[2], "errors": save_stats[3], "filtered": save_stats[4],
        }
    return {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "run_status": run_status,
        "config": {
            "shift": args.shift,
            "date": args.date,
            "batch_size": args.batch_size,
            "max_workers": args.max_workers,
            "model": DEEPSEEK_MODEL,
            "input_file": getattr(args, "input", None),
            "total_candidates": sum(len(b) for b in batches),
            "num_batches": len(batches),
        },
        "batches": [
            {
                "batch_idx": r["batch_idx"] + 1,
                "candidate_count": r["candidate_count"],
                "ok": r["ok"],
                "returned_count": r.get("returned_count", r.get("candidate_count", 0)),
                "attempts": r["attempts"],
                "error": r["error"],
            }
            for r in batch_results
        ],
        "summary": {
            "total_batches": len(batch_results),
            "success_batches": len(success),
            "failed_batches": [r["batch_idx"] + 1 for r in failed],
            "merge_before": merge_before,
            "dedup_after": dedup_after,
            "p1_event_merge_count": p1_event_merge_count,
            "final_count": final_count,
            "same_batch_merge_log": same_batch_merge_log,
            "save_stats": _save_stats,
            "track1_count": sum(1 for t in final_topics if _normalize_track(t) == "track1"),
            "track2_count": sum(1 for t in final_topics if _normalize_track(t) == "track2"),
            # ── target_new 定向新增留档字段 ──
            "target_new": target_new,
            "strict_target": strict_target,
            "target_reached": target_reached,
            "shortfall": (target_new - _save_stats["inserted"])
                         if (target_new is not None and isinstance(_save_stats, dict)) else None,
            "candidate_pool_count": candidate_pool_count,
            "processed_topics_count": processed_topics_count,
            "remaining_unprocessed": remaining_unprocessed,
            "run_status": run_status,
            # ── P2 质量门禁审计（来源可信度 / 事件时间 / 原子性 / 结论 / 重复边界）──
            "p2_quality_gate": p2_summary,
            # ── P3 target-aware 两阶段容量审计 ──
            "p3_stats": p3_stats,
            "shortfall_type": shortfall_type,
        },
        "final_topics": final_topics,
        # 实际入库统计（save_topics 返回的 (inserted, merged, skipped, errors, filtered)）
        "save_stats": _save_stats,
    }


# ══════════════════════════════════════════════════════
# 入库（沿用现有 INSERT/UPDATE 合并逻辑 + 分数过滤 + 事件去重）
# ══════════════════════════════════════════════════════
def _save_topics_structured(topics, fetched_at_iso, today, db_path=None, target_new=None):
    """内部结构化保存核心（供 target_new 模式调用）。

    单连接、单事务处理候选池。返回完整统计 dict：
      inserted / merged / skipped / errors / filtered
      processed / remaining_unprocessed
      target_new / target_reached
      outcomes / inserted_topics

    规则：
      - target_new 只计实际 INSERT；MERGE/SKIP/FILTER/ERROR 均不计入目标。
      - inserted == target_new 后立即停止，不处理尾部（尾部计入 remaining_unprocessed）。
      - 候选耗尽仍不足 → target_reached=False（partial），不伪装成技术错误。
      - processed == inserted + merged + skipped + filtered + errors。
      - 不降低 heat>=55 阈值，不伪造、不补低分候选。
    """
    # ── 参数校验 ──
    if target_new is not None:
        if isinstance(target_new, bool) or not isinstance(target_new, int) or target_new <= 0:
            raise ValueError(
                f"target_new must be a positive integer or None, got {target_new!r}"
            )

    if db_path is None:
        db_path = str(ROOT / "data" / "content_ops.db")
    db = sqlite3.connect(db_path)
    # 幂等 schema 迁移
    ensure_dedup_schema(db)

    inserted = 0
    merged = 0
    skipped = 0
    errors = 0
    filtered = 0
    outcomes = []
    inserted_topics = []

    # ── 同批内存去重（P1）：先扁平化 + 热度过滤，再按规范指纹合并 ──
    # 原始 topics 中的 event_structure 不被改写，_flatten_event 仅作匹配用提升。
    flat_list = []
    for t in topics:
        try:
            fd = _flatten_event(t)
            title = (fd.get("title") or "").strip()
            if not title:
                errors += 1
                outcomes.append({"title": "", "status": "error",
                                  "db_id": None, "match_method": None, "confidence": 0.0})
                continue
            heat = int(fd.get("heat_score") or 0)
            if heat < 55:
                filtered += 1
                outcomes.append({"title": title, "status": "filtered",
                                  "db_id": None, "match_method": None, "confidence": 0.0})
                continue
            flat_list.append(fd)
        except Exception as e:
            errors += 1
            _title = (t.get("title") if isinstance(t, dict) else "?") or "?"
            outcomes.append({"title": str(_title), "status": "error",
                              "db_id": None, "match_method": None, "confidence": 0.0})
            print(f"  [WARN] 扁平化失败: {_title[:40]} -> {e}")
    deduped, _merge_log = deduplicate_topics(flat_list)
    # 同批内存去重（P1.2）在本层消费掉的候选数：flat_list 中因同一事件被合并、
    # 未进入 DB 循环的条数（与 DB 层 merged 不同，属去重前损耗）。
    same_batch_merged = len(flat_list) - len(deduped)
    # DB 循环实际处理的候选数（含因达标提前 break 而未被处理的尾部之外的部分）。
    db_processed = 0

    for topic_dict in deduped:
        try:
            title = (topic_dict.get("title") or "").strip()
            category = topic_dict.get("category") or "行业选题"
            heat = int(topic_dict.get("heat_score") or 0)
            level = topic_dict.get("level") or ("S" if heat >= 85 else "A" if heat >= 70 else "B")
            source = topic_dict.get("source") or ""
            source_url = topic_dict.get("source_url") or ""
            pain = topic_dict.get("pain_point") or ""
            track = topic_dict.get("track", "industry")
            reason = topic_dict.get("topic_reason") or ""
            event_date = topic_dict.get("event_date") or topic_dict.get("published_at") or ""
            summary = topic_dict.get("summary") or ""
            keywords = topic_dict.get("keywords") or []
            if not isinstance(keywords, list):
                keywords = [str(keywords)]
            keywords_str = json.dumps(keywords, ensure_ascii=False)

            angles = topic_dict.get("angles", [])
            if isinstance(angles, str):
                try:
                    angles = json.loads(angles)
                except json.JSONDecodeError:
                    angles = [angles]
            angles_str = json.dumps(angles, ensure_ascii=False)

            # score_detail
            ENG_KEYS = {"virality", "timeliness", "topic_heat", "industry_impact",
                        "commercial_value", "big_tech_relevance", "actionability", "exclusivity"}
            raw_sd = topic_dict.get("score_detail")
            if isinstance(raw_sd, dict) and set(raw_sd.keys()) <= ENG_KEYS and len(raw_sd) >= 5:
                sd = raw_sd
            else:
                sd = ({"track": track, "传播力": 25, "时效性": 25} if track == "news"
                      else {"track": track, "可落地性": 25})
            score_detail = json.dumps(sd, ensure_ascii=False)

            # event_structure 已在 _flatten_event 中提升到 topic_dict 顶层，
            # find_existing_event / extract_event_fingerprint 直接读取（原始字段保留审计）。

            # ── v2: 事件级去重 ──
            existing = find_existing_event(db, topic_dict)
            match_method = None
            confidence = 0.0
            if existing:
                match_method = existing.pop("_match_method", "unknown")
                confidence = existing.pop("_confidence", 0.0)
                existing_id = existing["id"]

                # ── 写库防线：匹配元数据不可信时不 UPDATE（对齐 System B 的 confidence guard）──
                # 仅当 match_method 非空且非 "unknown"、且 confidence 是有效正数时才允许合并入库。
                # 正常 URL 精确匹配由 topic_dedup 返回 source_url_exact / 1.0（可信路径）才 UPDATE；
                # unknown / 0% 等不可信匹配一律不 UPDATE，统一走下方 fallback（绝不例外）。
                match_trusted = (
                    isinstance(match_method, str)
                    and bool(match_method)
                    and match_method != "unknown"
                    and isinstance(confidence, (int, float))
                    and confidence > 0
                )
                if not match_trusted:
                    print(f"  [DEDUP-UNTRUSTED] match_method={match_method!r} "
                          f"confidence={confidence} for '{title[:50]}' "
                          f"— 匹配元数据不可信，拒绝 UPDATE，走安全 fallback")
                    # 不 UPDATE、不丢弃：落到下方的全局 URL / 标题 fallback（不 continue）
                else:
                    # ── 字段一致性防线（P0 修复）──
                    # 即便 match_method 可信，也要确认两侧是「同一事件」。
                    # 当 incoming 带有显式 event_*（LLM event_structure）且与 existing
                    # 的主体/客体/动作明确冲突时，拒绝 UPDATE，回退到下方的 URL/标题
                    # fallback（即不混合不同事件的字段，宁可不合并）。
                    if not events_compatible(existing, topic_dict, match_method, confidence):
                        print(f"  [DEDUP-INCOMPATIBLE] match_method={match_method!r} "
                              f"confidence={confidence} for '{title[:50]}' "
                              f"— 事件指纹冲突（不同事件），拒绝 UPDATE，走安全 fallback")
                        # 不 UPDATE、不丢弃：落到下方的全局 URL / 标题 fallback（不 continue）
                    else:
                        merged_fields = merge_topic_fields(existing, topic_dict, match_method, confidence)
                        # P1.2: event_key 从代表记录重新计算（而非 incoming）
                        merged_event_key = build_event_key(merged_fields)

                        # P1.2: angles / keywords 从代表合并结果取（非 incoming 临时变量）
                        m_angles = merged_fields.get("angles", [])
                        if isinstance(m_angles, str):
                            try:
                                m_angles = json.loads(m_angles)
                            except (json.JSONDecodeError, ValueError):
                                m_angles = [m_angles]
                        elif not isinstance(m_angles, list):
                            m_angles = []
                        m_angles_str = json.dumps(m_angles, ensure_ascii=False)

                        m_keywords = merged_fields.get("keywords", [])
                        if not isinstance(m_keywords, list):
                            if isinstance(m_keywords, str):
                                try:
                                    parsed = json.loads(m_keywords)
                                    m_keywords = parsed if isinstance(parsed, list) else [m_keywords]
                                except (json.JSONDecodeError, ValueError):
                                    m_keywords = [m_keywords]
                            else:
                                m_keywords = []
                        m_keywords_str = json.dumps(m_keywords, ensure_ascii=False)

                        db.execute("""
                            UPDATE hot_topics SET
                                title = ?, heat_score = ?, level = ?,
                                summary = ?, topic_reason = ?, angles = ?,
                                keywords = ?, supporting_sources = ?,
                                source = COALESCE(NULLIF(?, ''), source),
                                source_url = COALESCE(NULLIF(?, ''), source_url),
                                published_at = COALESCE(NULLIF(?, ''), published_at),
                                event_key = COALESCE(NULLIF(?, ''), event_key),
                                event_subject = COALESCE(NULLIF(?, ''), event_subject),
                                event_object = COALESCE(NULLIF(?, ''), event_object),
                                event_action = COALESCE(NULLIF(?, ''), event_action),
                                event_delta = COALESCE(NULLIF(?, ''), event_delta),
                                event_stage = COALESCE(NULLIF(?, ''), event_stage),
                                canonical_title = COALESCE(NULLIF(?, ''), canonical_title),
                                dedup_confidence = MAX(COALESCE(dedup_confidence, 0), ?),
                                dedup_reason = COALESCE(dedup_reason || '; ', '') || ?
                            WHERE id = ?
                        """, (
                            merged_fields.get("title", title),
                            max(heat, existing.get("heat_score", 0) or 0),
                            level if heat > (existing.get("heat_score", 0) or 0) else existing.get("level", level),
                            merged_fields.get("summary", summary),
                            merged_fields.get("topic_reason", reason),
                            m_angles_str,
                            m_keywords_str,
                            merged_fields.get("supporting_sources") or "",
                            merged_fields.get("source") or "",
                            merged_fields.get("source_url") or "",
                            merged_fields.get("published_at") or merged_fields.get("event_date") or "",
                            merged_event_key,
                            merged_fields.get("event_subject") or "",
                            merged_fields.get("event_object") or "",
                            merged_fields.get("event_action") or "",
                            merged_fields.get("event_delta") or "",
                            merged_fields.get("event_stage") or "",
                            merged_fields.get("canonical_title") or topic_dict.get("canonical_title") or title,
                            confidence,
                            f"sysA_merged_from_{match_method}(conf={confidence:.2f})",
                            existing_id,
                        ))
                        merged += 1
                        db_processed += 1
                        outcomes.append({"title": title, "status": "merged",
                                         "db_id": existing_id, "match_method": match_method,
                                         "confidence": confidence})
                        continue

            # ── 全局 URL 去重（fallback，对齐 System B）──
            # 覆盖：不可信匹配 / find_existing_event 返回 None 两种情形；
            # 只要数据库已有完全相同的 source_url，就跳过，避免重复插入相同 URL 记录。
            if source_url:
                row = db.execute("SELECT id FROM hot_topics WHERE source_url = ?", (source_url,)).fetchone()
                if row:
                    skipped += 1
                    db_processed += 1
                    outcomes.append({"title": title, "status": "skipped",
                                     "db_id": row[0], "match_method": match_method,
                                     "confidence": confidence})
                    continue

            # ── 标题去重（fallback）──
            row = db.execute("SELECT id FROM hot_topics WHERE title=?", (title,)).fetchone()
            if row:
                skipped += 1
                db_processed += 1
                outcomes.append({"title": title, "status": "skipped",
                                 "db_id": row[0], "match_method": match_method,
                                 "confidence": confidence})
                continue

            # ── 入库完整性门禁（2026-07-13）──
            gate_ok, gate_reason = gate_insert_quality(topic_dict)
            if not gate_ok:
                filtered += 1
                db_processed += 1
                outcomes.append({"title": title, "status": "post_generation_quality_reject",
                                 "db_id": None, "match_method": None, "confidence": 0.0,
                                 "gate_reason": gate_reason})
                print(f"  [QUALITY-REJECT] '{title[:50]}...': {gate_reason}")
                continue

            # ── 新入库：填充事件指纹 ──
            fp = extract_event_fingerprint(topic_dict)
            event_key = build_event_key(topic_dict)

            cur = db.execute(
                """INSERT INTO hot_topics
                   (title, category, heat_score, topic_score, level, source, source_url,
                    pain_point, topic_reason, angles, fetched_at, published_at, summary,
                    keywords, score_detail,
                    event_key, event_subject, event_object, event_action,
                    event_delta, event_stage, canonical_title)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (title, category, heat, heat, level, source, source_url, pain, reason,
                 angles_str, fetched_at_iso, event_date, summary, keywords_str, score_detail,
                 event_key,
                 fp["event_subject"], fp["event_object"], fp["event_action"],
                 fp["event_delta"], fp["event_stage"],
                 topic_dict.get("canonical_title") or title),
            )
            inserted += 1
            db_processed += 1
            inserted_topics.append(topic_dict)
            outcomes.append({"title": title, "status": "inserted",
                             "db_id": cur.lastrowid, "match_method": None, "confidence": 0.0})

            # ── target_new 提前停止：只按实际 INSERT 计数 ──
            if target_new is not None and inserted >= target_new:
                break
        except Exception as e:
            errors += 1
            db_processed += 1
            _title = (topic_dict.get("title") if isinstance(topic_dict, dict) else "?") or "?"
            outcomes.append({"title": str(_title), "status": "error",
                             "db_id": None, "match_method": None, "confidence": 0.0})
            print(f"  [WARN] 入库失败: {_title[:40]} -> {e}")

    db.commit()
    db.close()

    input_total = len(topics)
    processed = inserted + merged + skipped + filtered + errors
    # remaining_unprocessed = 「去重后」因达标提前停止而【未进入 DB 循环】的候选尾部。
    # 注意：不能用「原始输入数 - processed」——process 已包含同批内存去重(同事件合并)
    # 损耗前的所有终端态；达标停止的尾部只来自 deduped 中未被 db 循环处理的剩余项。
    remaining_unprocessed = len(deduped) - db_processed
    target_reached = (target_new is not None and inserted >= target_new)

    return {
        "inserted": inserted,
        "merged": merged,
        "skipped": skipped,
        "errors": errors,
        "filtered": filtered,
        "processed": processed,
        "same_batch_merged": same_batch_merged,
        "input_total": input_total,
        "remaining_unprocessed": remaining_unprocessed,
        "target_new": target_new,
        "target_reached": target_reached,
        "outcomes": outcomes,
        "inserted_topics": inserted_topics,
    }


def gate_insert_quality(topic_dict):
    """轻量入库完整性门禁（2026-07-13）。

    正式新闻记录至少需要：
      - title：非空
      - source：非空且不是被禁弱源
      - source_url：有效
      - category：属于合法分类，不能只是默认"行业选题"无依据
      - summary：非空，且不是简单复制标题
      - keywords：有效非空列表
      - score_detail：有效非空结构，不能为 {}
      - 时间敏感新闻必须有证据可追溯的 event_date

    返回 (passed: bool, reason: str)。
    """
    title = (topic_dict.get("title") or "").strip()
    source = (topic_dict.get("source") or "").strip()
    source_url = (topic_dict.get("source_url") or "").strip()
    category = (topic_dict.get("category") or "").strip()
    summary = (topic_dict.get("summary") or "").strip()
    keywords = topic_dict.get("keywords") or []
    score_detail = topic_dict.get("score_detail") or {}
    event_date = (topic_dict.get("event_date") or topic_dict.get("published_at") or "").strip()

    # 1) title 非空
    if not title:
        return False, "post_generation_quality_reject: title为空"

    # 2) source 非空
    if not source:
        return False, "post_generation_quality_reject: source为空"

    # 3) source_url 有效
    if not source_url or not (source_url.startswith("http://") or source_url.startswith("https://")):
        return False, "post_generation_quality_reject: source_url无效"

    # 4) category 属于合法分类
    VALID_CATEGORIES = {"市场热点", "行业选题", "国家政策", "研报"}
    if category not in VALID_CATEGORIES:
        return False, f"post_generation_quality_reject: category='{category}'不在合法分类中"

    # 5) summary 非空，且不是简单复制标题
    if not summary:
        return False, "post_generation_quality_reject: summary为空"
    # 摘要不能只是标题的简单复制
    if summary == title:
        return False, "post_generation_quality_reject: summary等于title（简单复制）"
    # 摘要不能太短（< 20 chars 基本等于标题截断）
    if len(summary) < 20:
        return False, "post_generation_quality_reject: summary过短(<20字)"

    # 6) keywords 有效非空列表
    if not keywords or (isinstance(keywords, list) and len(keywords) == 0):
        return False, "post_generation_quality_reject: keywords为空列表"
    if isinstance(keywords, str):
        try:
            parsed = json.loads(keywords)
            if not parsed or (isinstance(parsed, list) and len(parsed) == 0):
                return False, "post_generation_quality_reject: keywords解析后为空"
        except Exception:
            return False, "post_generation_quality_reject: keywords无法解析"

    # 7) score_detail 有效非空结构
    if not score_detail or (isinstance(score_detail, dict) and len(score_detail) == 0):
        return False, "post_generation_quality_reject: score_detail为空对象"
    if isinstance(score_detail, str):
        try:
            parsed = json.loads(score_detail)
            if not parsed or (isinstance(parsed, dict) and len(parsed) == 0):
                return False, "post_generation_quality_reject: score_detail解析后为空"
        except Exception:
            return False, "post_generation_quality_reject: score_detail无法解析"

    # 8) 禁止机械填充检测
    # summary = title → already caught above
    # keywords only from title word-splitting → hard to detect automatically, skip
    # event_date = today → flag but don't reject (LLM may legitimately assign today)
    # category unconditionally "行业选题" → already caught above
    # score_detail = {} → already caught above

    return True, "ok"


def save_topics(topics, fetched_at_iso, today, db_path=None, target_new=None):
    """公开保存接口（保留五元 tuple 契约：(inserted, merged, skipped, errors, filtered)）。

    target_new 透传至内部结构化核心；默认 None 时行为完全不变。
    保留五元 tuple 契约以避免破坏既有测试（test_generate_topics_save_guard 等）。
    """
    stats = _save_topics_structured(topics, fetched_at_iso, today, db_path=db_path, target_new=target_new)
    return (stats["inserted"], stats["merged"], stats["skipped"], stats["errors"], stats["filtered"])


# ══════════════════════════════════════════════════════
# 流水线核心（与 main 解耦，便于测试注入 mock call_fn）
# ══════════════════════════════════════════════════════
def run_pipeline_core(items, args, system_prompt, call_fn=call_deepseek,
                      llm_raw_dir=None, eval_result_path=None, tracker=None,
                      do_save=True, target_new=None, strict_target=False):
    """Batch-Shard-Merge 核心。

    - items: 原始搜索结果列表
    - call_fn: 评分调用（默认 call_deepseek；测试可注入 mock）
    - target_new: 定向新增目标（仅按实际 INSERT 计数）；None 为普通模式
    - strict_target: 是否严格模式（未达标退出码 2）
    - 返回 dict: {status, final_count, archive, save_stats, success_batches, failed_batches,
                  target_new, target_reached, strict_target, shortfall,
                  candidate_pool_count, processed_topics_count, remaining_unprocessed}
      status: "ok" | "no_topics" | "all_failed" | "success"(target 达标) | "partial"(target 不足)
    """
    today = datetime.strptime(args.date, "%Y-%m-%d")
    date_str = args.date
    # 同一天重跑时追加时间戳，避免覆盖上一次的原始 LLM 响应落盘
    run_prefix = f"{date_str}_{args.shift}_{datetime.now().strftime('%H%M%S')}"
    if llm_raw_dir is None:
        llm_raw_dir = ROOT / "data" / "llm_raw"
    Path(llm_raw_dir).mkdir(parents=True, exist_ok=True)

    cleaned = preprocess(items, today)
    candidates = [normalize_candidate(r) for r in cleaned]
    candidates = [c for c in candidates if c["title"]]
    batches = distribute_balanced(candidates, args.batch_size)

    batch_results = []
    if batches:
        workers = min(args.max_workers, len(batches))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {
                executor.submit(
                    evaluate_batch, b, i, len(batches), system_prompt, call_fn,
                    BATCH_MAX_TOKENS, date_str, llm_raw_dir, run_prefix, tracker
                ): i
                for i, b in enumerate(batches)
            }
            for fut in as_completed(futures):
                try:
                    batch_results.append(fut.result(timeout=300))
                except Exception as e:
                    # 极端情况：线程本身抛异常（不应发生，evaluate_batch 已兜底），记为失败
                    bi = futures[fut]
                    batch_results.append({
                        "batch_idx": bi, "ok": False, "topics": [],
                        "candidate_count": len(batches[bi]) if bi < len(batches) else 0,
                        "returned_count": 0, "attempts": [],
                        "error": f"线程异常: {e}",
                    })
    batch_results.sort(key=lambda r: r["batch_idx"])

    success = [r for r in batch_results if r["ok"]]
    failed = [r for r in batch_results if not r["ok"]]

    all_topics = []
    for r in success:
        all_topics.extend(r["topics"])

    merge_before = len(all_topics)
    base_deduped = merge_results(all_topics)          # 基础去重（URL/标题/事件键）
    base_dedup_count = len(base_deduped)

    # P1 事件级同批归并（规范化指纹，进最终选题前先把已确认重复变体并掉）
    p1_deduped, same_batch_merge_log = deduplicate_topics(base_deduped)
    p1_event_merge_count = base_dedup_count - len(p1_deduped)

    # ── P2 质量门禁（来源可信度 / 真实事件时间 / 单事件原子性 / 结论一致性 / 重复边界）──
    # 默认关闭；通过 --enable-p2-gate 开启（离线验证阶段，避免影响既有 P1.3 / System B 行为）。
    # 门禁只做「过滤/降级/审计标注」，不改动 hot_topics 表结构（审计字段存 topic._p2_gate 与 archive.summary）。
    p2_summary = None
    if getattr(args, "enable_p2_gate", False):
        p1_deduped, p2_summary = apply_p2_quality_gate(p1_deduped, today)

    # fetched_at 语义：
    #   - 指定日期 == 今天（当天正常运行）：用真实当前时间；
    #   - 指定日期 != 今天（历史补跑）：用指定日期零点（标识该批归属日期）。
    if args.date != datetime.now().strftime("%Y-%m-%d"):
        fetched_at_iso = today.strftime("%Y-%m-%dT%H:%M:%S.000000")
    else:
        fetched_at_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%f")

    # ── 候选池与入库 ──
    # 默认模式：沿用当前 final limit（最多 50 条）与流程，final_topics = 选中的最终选题。
    # target_new 模式：不截断为 50，使用全部合格唯一候选作为补位池；final_topics 只含实际 INSERT。
    candidate_pool_count = None
    processed_topics_count = None
    remaining_unprocessed = None
    target_reached = None
    save_stats = None

    final = select_final(p1_deduped)            # 默认 final（截断到 50）
    final_topics = final
    final_count = len(final)

    if final and do_save:
        if target_new is not None:
            # 定向新增：全量合格唯一候选作为补位池，按现有 level/heat/轨道规则排序，不截断
            pool = select_final(p1_deduped, final_limit=None)
            candidate_pool_count = len(pool)
            save_struct = _save_topics_structured(pool, fetched_at_iso, today, target_new=target_new)
            save_stats = save_struct
            inserted_topics = save_struct["inserted_topics"]
            final_topics = inserted_topics              # 留档 final_topics = 实际 INSERT 的新选题
            final_count = len(inserted_topics)
            final = inserted_topics
            target_reached = save_struct["target_reached"]
            processed_topics_count = save_struct["processed"]
            remaining_unprocessed = save_struct["remaining_unprocessed"]
        else:
            # 默认：save_topics 内再做一次同批归并作为防御性兜底（直接调用场景）
            final_dedup = merge_results(final)
            save_stats = save_topics(final_dedup, fetched_at_iso, today)

    if target_new is not None and target_reached is None:
        # 候选池为空或 --no-save：未实际入库，视为未达标
        target_reached = False

    if not batch_results:
        status = "no_topics" if target_new is None else "partial"
    elif not success:
        status = "all_failed"
    elif not final:
        # 有成功批但合并后为空：默认 no_topics；target_new 模式视为 partial（候选不足，非技术错误）
        status = "no_topics" if target_new is None else "partial"
    else:
        status = "ok"

    # target_new 模式：基于实际 INSERT 数判定 success / partial
    if target_new is not None and status == "ok":
        status = "success" if (isinstance(save_stats, dict) and save_stats.get("target_reached")) else "partial"

    shortfall = None
    if target_new is not None:
        inserted_n = save_stats["inserted"] if isinstance(save_stats, dict) else 0
        shortfall = target_new - inserted_n

    # run_status：明确的流程终态，供 archive / checkpoint / 上游 wrapper 消费。
    #   ok/success(达标)      -> "success"
    #   partial(未达标/无候选) -> "partial"（非严格 shortfall 仍是 partial，进程 exit 0）
    #   no_topics             -> "no_topics"
    #   all_failed            -> "failed"
    _STATUS_TO_RUN = {
        "ok": "success",
        "success": "success",
        "partial": "partial",
        "no_topics": "no_topics",
        "all_failed": "failed",
    }
    run_status = _STATUS_TO_RUN.get(status, "partial")

    # 留档写在入库之后，确保记录实际入库统计（save_stats）
    archive = build_archive(args, batches, batch_results, success, failed,
                            merge_before, base_dedup_count, p1_event_merge_count,
                            final_count, final_topics,
                            same_batch_merge_log=same_batch_merge_log,
                            save_stats=save_stats, target_new=target_new,
                            strict_target=strict_target,
                            candidate_pool_count=candidate_pool_count,
                            processed_topics_count=processed_topics_count,
                            remaining_unprocessed=remaining_unprocessed,
                            target_reached=target_reached, run_status=run_status,
                            p2_summary=p2_summary)
    if eval_result_path:
        Path(eval_result_path).write_text(
            json.dumps(archive, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "status": status,
        "final_count": final_count,
        "archive": archive,
        "save_stats": save_stats,
        "success_batches": len(success),
        "failed_batches": len(failed),
        "target_new": target_new,
        "target_reached": target_reached,
        "strict_target": strict_target,
        "shortfall": shortfall,
        "candidate_pool_count": candidate_pool_count,
        "processed_topics_count": processed_topics_count,
        "remaining_unprocessed": remaining_unprocessed,
    }


# ════════════════════════════════════════════════════════════════════════════
# P2 质量门禁（System A 专用）
#   1) 来源可信度两层策略 : blocked_primary / weak_primary / official|credible
#   2) 真实事件时间门禁   : page_pub_date vs event_date，过期事件重包装
#   3) 单事件原子性       : 一选题一核心 event（禁拼盘标题）
#   4) 来源与结论一致性   : 强结论（排名/超越/增长率）需可信证据
#   5) 重复边界           : 基于 underlying_event 的同事件不同评论角度
# 不改动 hot_topics 表结构；审计字段(_p2_gate) 存 topic dict 与 archive.summary。
# 默认关闭，由 --enable-p2-gate 开启；离线回放直接调用 apply_p2_quality_gate。
# ════════════════════════════════════════════════════════════════════════════
from urllib.parse import urlparse as _urlparse

# ════════════════════════════════════════════════════════════════════════════
# P2.1 来源分层配置（host 为主判据；source 标签仅用于聚合器解包）
# ════════════════════════════════════════════════════════════════════════════
# 1) 黑名单主源（内容农场/下载站/镜像/转载农场）：可作搜索线索，绝不作最终主源
_BLOCKED_PRIMARY_HOSTS = {
    "csdn.net", "download.csdn.net", "blog.csdn.net",
    "ddooo.com", "downkuai.com", "www.downkuai.com",
    "yuanbao.xiake.pro", "intl-heibaisportstv.com", "ai-doubao.com.cn",
}
_BLOCKED_PRIMARY_HOST_SUFFIX = (".csdn.net", ".downkuai.com")
_BLOCKED_PRIMARY_HOST_RE = re.compile(r"(download|mirror|crack|fenxiang|xiake\.pro|heibaisportstv)", re.I)

# 2) 企业官网 / 产品官方站：official 仅证"该企业自身发布了什么"，
#    不能单独证行业排名/市场效果/性能超越/第三方评价。
_OFFICIAL_HOSTS = {
    "aliyun.com", "www.aliyun.com", "dashscope.aliyun.com", "data.aliyun.com",
    "cloud.tencent.com", "tencent.com", "www.tencent.com",
    "baidu.com", "www.baidu.com",
    "cloudflare.com", "www.cloudflare.com", "blog.cloudflare.com",
    # ── Wave3 主动查询的海外大厂官方发布渠道（仅证自身发布事实，不证第三方排名/效果）──
    "openai.com", "www.openai.com", "blog.openai.com",
    "anthropic.com", "www.anthropic.com", "www.deepmind.google",
    "deepmind.google", "blog.google", "research.google", "ai.google.dev",
    "ai.meta.com", "about.fb.com", "meta.com",
    "cloud.google.com", "developers.googleblog.com",
}

# 3) 独立权威媒体 / 监管 / 研究（可信主源）。仅媒体，不含企业自媒体/工具导航站。
#    注意区分：news.qq.com = 腾讯新闻（独立媒体，credible）；
#              cloud.tencent.com = 腾讯云（企业自证，official，结论受限）。
_CREDIBLE_MEDIA_HOSTS = {
    "caixin.com", "www.caixin.com",
    "stcn.com", "www.stcn.com", "cls.cn",
    "sina.com.cn", "sina.cn", "news.sina.com.cn", "tech.sina.com.cn",
    "finance.sina.com.cn", "sina.com",
    "ifeng.com", "news.ifeng.com", "tech.ifeng.com",
    "36kr.com", "www.36kr.com",
    "eastmoney.com", "www.eastmoney.com",
    "sohu.com", "www.sohu.com",
    "china.com", "www.china.com",
    "ifanr.com", "www.ifanr.com",
    "techradar.com", "www.techradar.com",
    "news.qq.com", "new.qq.com",   # 腾讯新闻（独立媒体），区别于腾讯云/腾讯官网；new.qq.com 为新域名
}

# 4) 弱源：社媒单帖 / 百科 / 个人博客 / 工具导航 / 厂商社区。
#    aitoollab(工具导航)、chinaz(站长之家)、doit、gaaao、风闻(ifeng 社区)、个人博客
#    默认 weak；除非有明确白名单理由 + 独立旁证，不得评为 credible。
_WEAK_HOSTS = {
    "linkedin.com", "www.linkedin.com",
    "instagram.com", "www.instagram.com",
    "facebook.com", "www.facebook.com",
    "wikipedia.org", "zh.wikipedia.org", "en.wikipedia.org",
    "medium.com", "blogspot.com", "wordpress.com",
    "aitoollab.cn", "www.aitoollab.cn",
    "chinaz.com", "www.chinaz.com",
    "doit.com.cn", "www.doit.com.cn",
    "gaaao.com", "www.gaaao.com",
    # 海外技术社区/自媒体（独立媒体之外，保持 weak；不视为权威主源）
    "hackernoon.com", "www.hackernoon.com",
}
_WEAK_HOST_SUFFIX = (".linkedin.com", ".instagram.com", ".facebook.com",
                     ".wikipedia.org", ".blogspot.com", ".wordpress.com",
                     ".aitoollab.cn", ".chinaz.com")

# 5) 聚合器（其真实出版方需靠 source 标签解包）
_AGGREGATOR_HOSTS = {"news.google.com"}

# 弱信号标签覆盖（P1-1）：即便 host 是权威媒体，只要来源标签含 UGC/社区/转载/自媒体
# 信号（风闻社区、个人博客、转载、知乎/百家号/头条/公众号等），一律按弱源处理。
# 因为"风闻"是 ifeng 的 UGC 社区而非其编辑部新闻；品牌词不能抬高可信度。
_WEAK_LABEL_OVERRIDE = ["风闻", "博客", "月光博客", "转载", "知乎", "百家号",
                        "今日头条", "头条", "企微", "公众号", "社区", "个人",
                        "微信", "微博", "小红书", "站长之家"]

# 聚合器解包表：仅当 host 是聚合器时使用 source 标签判定出版方。
# 关键：品牌词（腾讯/百度/美团/华为）本身不等于可信媒体；
#   - 腾讯新闻 / news.qq.com → 可信媒体
#   - 腾讯云 / 腾讯开发者 → 企业自证（official，结论受限）
#   - 裸"腾讯/百度/美团/华为"无"新闻"限定 → 不自动可信
_AGGREGATOR_CREDIBLE = ["财新", "证券时报", "财联社", "新浪", "腾讯新闻", "搜狐",
                        "中华网", "东方财富", "爱范儿", "网易", "澎湃", "第一财经",
                        "界面", "经济观察报", "36氪", "机器之心", "量子位", "InfoQ",
                        "新智元", "甲子光年", "极客公园", "深链财经",
                        # ── 海外独立权威媒体（聚合器经 source 标签解包为 credible）──
                        "CNBC", "Reuters", "Bloomberg", "TechCrunch", "The Verge",
                        "Wired", "Ars Technica", "Engadget", "VentureBeat",
                        "MIT Technology Review", "Fortune", "The Information",
                        "Financial Times", "WSJ", "The Wall Street Journal"]
_AGGREGATOR_OFFICIAL = ["官网", "官方", "达摩院", "阿里云", "腾讯云", "百度",
                        "华为", "智谱", "商汤", "美团", "快手", "支付宝", "DeepSeek",
                        "可灵", "科大讯飞", "文心", "360", "中国移动", "谷歌",
                        "字节", "豆包", "元宝", "混元", "千问", "Kimi", "月之暗面",
                        "阶跃", "MiniMax"]
_AGGREGATOR_WEAK = ["维基", "转载", "月光博客", "Facebook", "Instagram", "LinkedIn",
                    "阳合", "rhkb", "Real Internet Sales", "风闻", "博客", "个人"]

# 厂商品牌集（用于"官方只证自身"判断：官方源能否佐证某弱源的具体事实）
_VENDOR_BRANDS = ["阿里", "腾讯", "百度", "华为", "字节", "美团", "快手", "商汤",
                 "智谱", "DeepSeek", "科大讯飞", "360", "中国移动", "谷歌",
                 "月之暗面", "MiniMax", "阶跃", "Kimi", "文心", "元宝", "混元", "千问"]

# ── 其他门禁用常量（保留）──
_NEW_DEV_KEYWORDS = ["新融资", "新一轮融资", "监管决定", "正式更新", "新规落地",
                     "新版发布", "重新发布", "二次发布", "重大更新", "正式回应",
                     "官方回应", "立案", "处罚", "下架整改", "监管批复"]
_REPACKAGE_KEYWORDS = ["已发布近", "时隔", "再现", "重提", "重新", "重建后", "再度",
                       "旧闻", "此前发布", "早在", "三个月前", "几个月前", "去年",
                       "时隔数月", "卷土重来"]
_COMPOSITE_PHRASES = ["三大事件", "三事件", "N大事件", "同日发布", "三件事", "多项发布",
                      "多事件", "一并发布", "集中爆发", "三大信号", "三大"]
# 重复边界：underlying_event 的 facet 细分，避免把同一大事件的不同角度误并为一条
_FACET_KEYWORDS = [
    ("上市", "上市传闻"), ("IPO", "上市传闻"), ("ipo", "上市传闻"),
    ("军令状", "上市传闻"), ("拟上市", "上市传闻"), ("分拆上市", "上市传闻"),
    ("融资", "融资估值"), ("估值", "融资估值"), ("增资", "融资估值"), ("投资", "融资估值"),
    ("出版商", "出版商流量"), ("流量损失", "出版商流量"), ("零点击", "出版商流量"),
    ("品牌搜索", "品牌搜索"), ("品牌词", "品牌搜索"), ("点击率", "品牌搜索"), ("CTR", "品牌搜索"),
    ("横评", "横评对比"), ("评测", "横评对比"), ("价格战", "横评对比"),
    ("下线", "合规管制"), ("合规", "合规管制"), ("管制", "合规管制"),
    ("新规", "合规管制"), ("办法", "合规管制"),
    ("MAU", "月活数据"), ("月活", "月活数据"), ("用户数", "月活数据"),
]
_ENTITY_ALIAS = {
    "快手": "可灵", "可灵AI": "可灵", "可灵": "可灵",
    "DeepSeek": "DeepSeek", "月之暗面": "月之暗面", "Kimi": "月之暗面",
    "美团": "美团", "龙猫": "美团", "LongCat": "美团",
}


def _host_of(url):
    if not url:
        return ""
    try:
        h = _urlparse(url).netloc.lower()
        return h[4:] if h.startswith("www.") else h
    except Exception:
        return ""


# ── P3.4 三：来源根域匹配 ──
# 人工维护的可信/官方根域支持 host == root 或 host.endswith("." + root)，
# 修正 data.eastmoney.com 等合法子域被误判 weak 的问题。
# 仅对下列人工维护列表启用根域匹配；未知 .com / 自媒体 / 聚合站不享受此宽松，
# 仍按精确匹配或 weak 处理（不因本项放宽未知来源）。
def _strip_www(h):
    return h[4:] if h.startswith("www.") else h


_OFFICIAL_ROOTS = {_strip_www(h) for h in _OFFICIAL_HOSTS}
_CREDIBLE_ROOTS = {_strip_www(h) for h in _CREDIBLE_MEDIA_HOSTS}
# 监管/官方：中国政府官方域名 *.gov.cn
_OFFICIAL_ROOTS.add("gov.cn")
# 可信科技媒体：极客公园
_CREDIBLE_ROOTS.add("geekpark.net")


def _host_in_roots(host, roots):
    """host 是否匹配某个根域：精确相等或为其子域（边界用 '.' 锚定，
    避免 fakeeastmoney.com 误匹配 eastmoney.com、evilgov.cn 误匹配 gov.cn）。"""
    if not host:
        return False
    h = host.lower()
    if h in roots:
        return True
    return any(h == r or h.endswith("." + r) for r in roots)


def classify_source_tier(source, source_url):
    """来源可信度两层策略（P1-1 收紧）。

    判定优先级：
      1) host 黑名单 → blocked_primary（内容农场/下载站/镜像）
      2) host 主判据：official / credible / weak
      3) 聚合器（news.google.com 等）→ 仅靠 source 标签解包出真实出版方
      4) 未知 host → weak

    source 标签里的品牌词（腾讯/百度/美团/华为）不再自动 credible；
    企业主体名 ≠ 出版方可信度；official 只能证自身发布事实。
    """
    src = (source or "").strip()
    host = _host_of(source_url)
    low = src.lower()

    # 0) 黑名单主源
    if ("csdn" in low
            or host in _BLOCKED_PRIMARY_HOSTS
            or host.endswith(_BLOCKED_PRIMARY_HOST_SUFFIX)
            or _BLOCKED_PRIMARY_HOST_RE.search(host or "")
            or _BLOCKED_PRIMARY_HOST_RE.search(low)):
        return "blocked_primary", ("搜索线索可保留，但作为最终选题主/唯一来源被拒"
                                    "（内容农场/下载站/镜像站）")

    # 0.5) 弱信号标签覆盖：UGC/社区/转载/自媒体（风闻/博客/知乎/头条…）一律弱源，
    #      即便 host 是权威媒体也不得凭品牌词抬高可信度。
    if any(k in src for k in _WEAK_LABEL_OVERRIDE):
        return "weak_primary", ("来源标签含 UGC/社区/转载/自媒体信号(%s)，按弱源处理（不得 S/A）"
                                 % next((k for k in _WEAK_LABEL_OVERRIDE if k in src), ""))

    # 1) host 主判据（P3.4：人工维护的可信/官方根域支持子域匹配）
    if host in _OFFICIAL_HOSTS or _host_in_roots(host, _OFFICIAL_ROOTS) or "官网" in src:
        return "official", ("企业/产品官方网站，仅可证明'该企业自身发布了什么'；"
                            "不能单独证明行业排名/市场效果/性能超越/第三方评价")
    if host in _CREDIBLE_MEDIA_HOSTS or _host_in_roots(host, _CREDIBLE_ROOTS):
        return "credible", "独立权威媒体/监管/研究来源，可作为可信主源"
    if host in _WEAK_HOSTS or host.endswith(_WEAK_HOST_SUFFIX):
        return "weak_primary", "社媒单帖/百科/个人博客/工具导航站，单一弱源不得评为 S/A"
    if host in _AGGREGATOR_HOSTS:
        return _unpack_aggregator_label(src)
    # 2) 未知 host → 弱
    return "weak_primary", "无法识别主体的未知/转载域，按弱源处理（不得 S/A）"


def _unpack_aggregator_label(src):
    """聚合器 URL（如 news.google.com）的真实出版方解包。仅在此处 source 标签生效。"""
    if not src:
        return "weak_primary", "聚合源且来源标签为空，按弱源处理（不得 S/A）"
    # 可信媒体（需明确媒体名；品牌词无"新闻"等媒体限定不算）
    for kw in _AGGREGATOR_CREDIBLE:
        if kw in src:
            return "credible", "聚合源解包为独立权威媒体(%s)，可信主源" % kw
    # 企业自证（official，结论受限）
    for kw in _AGGREGATOR_OFFICIAL:
        if kw in src:
            return "official", ("聚合源解包为企业官方/自媒源(%s)，仅证自身发布事实，"
                                "不能证排名/市场/第三方" % kw)
    # 弱源
    for kw in _AGGREGATOR_WEAK:
        if kw in src:
            return "weak_primary", "聚合源解包为弱源(%s)，单一弱源不得 S/A" % kw
    return "weak_primary", "聚合源且来源标签未识别，按弱源处理（不得 S/A）"


def _same_vendor(t, c):
    """t 与 c 是否同一厂商主体（用于'官方只证自身'判定）。"""
    blob_t = ((t.get("source") or "") + " " + (t.get("title") or "")).lower()
    blob_c = ((c.get("source") or "") + " " + (c.get("title") or "")).lower()
    for b in _VENDOR_BRANDS:
        if b.lower() in blob_c:
            # c 所属厂商出现在 t 中 -> 同厂商
            for b2 in _VENDOR_BRANDS:
                if b2.lower() in blob_t and b2.lower() == b.lower():
                    return True
    return False


def _split_entities(s):
    return [x.strip() for x in re.split(r"[/、,，与和及+]", s or "") if x.strip()]


def _extract_signal_date(text, year=None):
    """从文本抽取事件真实日期（最早）。返回 date 或 None。year 用于'M月D日'解析。"""
    if not text:
        return None
    if year is None:
        year = datetime.now().year
    dates = []
    for m in re.finditer(r"(\d{4})-(\d{2})-(\d{2})", text):
        try:
            dates.append(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date())
        except Exception:
            pass
    for m in re.finditer(r"(\d{1,2})月(\d{1,2})日", text):
        try:
            dates.append(datetime(year, int(m.group(1)), int(m.group(2))).date())
        except Exception:
            pass
    return min(dates) if dates else None


def _parse_event_date(ed):
    if not ed:
        return None
    s = str(ed).strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
        except Exception:
            return None
    return None  # 截断/畸形（如 "Thu, 09 Ju"）按缺失处理


def gate_event_recency(topic, today, page_pub_date=None, category_max_age=None):
    """真实事件时间门禁（P1-3 收紧）：page_pub_date vs event_date 契约 + 分类时效窗口。

    返回 dict: decision(keep|flag|reject), reason, signal_date, event_date,
               page_pub_date, stale_repackage
    """
    title = topic.get("title") or ""
    summary = topic.get("summary") or ""
    text = title + "。" + summary
    ed = _parse_event_date(topic.get("event_date"))
    ppd = _parse_event_date(page_pub_date) if page_pub_date else None
    sig = _extract_signal_date(text, year=today.year)
    res = {
        "decision": "keep", "reason": "",
        "signal_date": sig.isoformat() if sig else None,
        "event_date": ed.isoformat() if ed else None,
        "page_pub_date": ppd.isoformat() if ppd else None,
        "stale_repackage": False,
    }
    if ed is None:
        if sig is None:
            res["reason"] = "event_date 缺失/畸形且无文本信号，本门禁不拒绝"
            return res
        res["decision"] = "flag"
        res["reason"] = ("event_date 缺失/畸形，但文本含明确事件日期(%s)，"
                         "需回填真实事件时间" % sig.isoformat())
        return res
    # 过期重包装：event_date 远早于文本信号（页面重现旧事件）
    if sig is not None:
        delta = (ed - sig).days
        if delta > 14:
            repkg = any(k in text for k in _REPACKAGE_KEYWORDS)
            newdev = any(k in text for k in _NEW_DEV_KEYWORDS)
            matched = next((k for k in _REPACKAGE_KEYWORDS if k in text), "")
            if repkg and not newdev:
                res["decision"] = "reject"
                res["reason"] = ("真实事件发生于 %s（文本'%s'），但 event_date 被标为 %s（晚 %d 天）；"
                                 "页面重现旧事件且无新进展(新融资/监管/正式更新)，按过期重包装拒绝"
                                 % (sig.isoformat(), matched, ed.isoformat(), delta))
                res["stale_repackage"] = True
                return res
    # 分类时效窗口：无新进展且 event_date 超出所属分类时效 -> reject（不仅 flag）
    if category_max_age is not None:
        base = today.date() if isinstance(today, datetime) else today
        age = (base - ed).days
        if age > category_max_age:
            newdev = any(k in text for k in _NEW_DEV_KEYWORDS)
            if newdev:
                res["decision"] = "flag"
                res["reason"] = ("event_date(%s) 距运行日 %d 天，超出分类时效窗口(%d天)但含新进展引用，"
                                 "需人工确认" % (ed.isoformat(), age, category_max_age))
            else:
                res["decision"] = "reject"
                res["reason"] = ("event_date(%s) 距运行日 %d 天，超出分类时效窗口(%d天)且无新进展引用，"
                                 "按过期事件拒绝" % (ed.isoformat(), age, category_max_age))
                return res
    return res


def gate_single_event_atomicity(topic):
    """单事件原子性：一个选题只能有一个核心 event_subject/object/action。

    返回 dict: decision(keep|reject), reason, is_composite, n_subject, n_object, n_action
    """
    title = topic.get("title") or ""
    summary = topic.get("summary") or ""
    es = topic.get("event_subject") or ""
    eo = topic.get("event_object") or ""
    ea = topic.get("event_action") or ""
    # 去除括号示例列表（如「AI原生IDE（CodeBuddy/通义灵码/TRAE等）」）再计实体，
    # 避免 LLM 格式产物把「单主题多示例」误判为多个独立事件。
    es_clean = re.sub(r"[（(][^）)]*[）)]", "", es)
    eo_clean = re.sub(r"[（(][^）)]*[）)]", "", eo)
    ea_clean = re.sub(r"[（(][^）)]*[）)]", "", ea)
    n_subj = len(_split_entities(es_clean))
    n_obj = len(_split_entities(eo_clean))
    n_act = len(_split_entities(ea_clean))
    has_phrase = any(p in title or p in summary for p in _COMPOSITE_PHRASES)
    # 多主体联合发布但若为同一事件（单一 object/action）仍允许；
    # 仅当 主体≥2 且 客体≥2 且 动作≥2（两条互不依赖的独立事件拼盘）才拒绝，
    # 不扩大到误杀正常联合事件（如两公司联合发布同一产品/同一动作）。
    is_composite = (n_obj >= 3) or has_phrase or (n_subj >= 2 and n_obj >= 2 and n_act >= 2)
    if is_composite:
        return {
            "decision": "reject",
            "reason": ("单事件原子性违规：一个选题含多个互不依赖的核心事件"
                       "(subject×%d, object×%d, action×%d)%s；禁止拼盘入库，"
                       "应择一或拆分独立候选"
                       % (n_subj, n_obj, n_act,
                          "；命中复合词" if has_phrase else "")),
            "is_composite": True, "n_subject": n_subj, "n_object": n_obj,
            "n_action": n_act,
        }
    return {"decision": "keep", "reason": "", "is_composite": False,
            "n_subject": n_subj, "n_object": n_obj, "n_action": n_act}


# ── 强结论检测（P0-2）──
_STRONG_CLAIM_KEYWORDS = ["登顶", "第一", "领先", "碾压", "远超", "最强", "性能登顶",
                          "断层领先", "逆袭登顶", "称王", "吊打", "超越", "反超",
                          "暴涨", "暴跌", "飙升", "骤降", "断崖", "流量下降", "流量暴跌",
                          "零点击", "SOTA"]
# 数字（整数或小数）
_CLAIM_NUM = r"\d+(?:\.\d+)?"
# 指标名/动词 与 数字 之间的常见连接词（突破/达到/达/提升/增长/下降/下滑 等）
_CLAIM_CONN = (r"(?:突破|达到|达|提升至|提升为|增至|涨至|回落至|降为|"
               r"提高|提高至|增长|提升|下降|下滑|暴跌|飙升|骤降|上涨|"
               r"减少|缩减|翻|猛增|扩大|增加|回落)?")
_STRONG_CLAIM_REGEX = [
    # 准确率 / 精度 / 精确率 / 召回率 / F1 + 连接词 + 数字 + %
    re.compile(r"(?:准确率|精度|精确率|召回率|F1|识别率)\s*" + _CLAIM_CONN +
               r"\s*" + _CLAIM_NUM + r"\s*%"),
    # 提升 / 增长 / 下降 / 下滑 ... + 数字（整数或小数）+ 倍
    re.compile(r"(?:提升|增长|下降|下滑|暴跌|飙升|骤降|上涨|减少|缩减|"
               r"回落|翻|猛增|扩大|提高|增加)\s*" + _CLAIM_NUM + r"\s*倍"),
    # 提升 / 增长 / 下降 / 下滑 ... + 数字（整数或小数）+ %（或 个百分点）
    re.compile(r"(?:提升|增长|下降|下滑|暴跌|飙升|骤降|上涨|减少|缩减|"
               r"回落|提高|增加)\s*" + _CLAIM_NUM + r"\s*(?:%|个百分点)"),
    # 流量 + 下降/下滑/暴跌/暴涨/飙升/骤降/断崖/回落 + 数字（支持小数，保留流量语义）
    re.compile(r"流量\s*(?:下降|下滑|暴跌|暴涨|飙升|骤降|断崖|回落)\s*" +
               _CLAIM_NUM + r"\s*%?"),
]
_CONTRA_KEYWORDS = ["未登顶", "未能登顶", "并未领先", "不敌", "落后于人",
                    "无缘榜首", "并未超越"]


def _detect_strong_claims(text):
    claims = []
    for kw in _STRONG_CLAIM_KEYWORDS:
        if kw in text:
            claims.append(kw)
    for rx in _STRONG_CLAIM_REGEX:
        for m in rx.finditer(text):
            claims.append(m.group(0))
    seen, out = set(), []
    for c in claims:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _claim_tokens_present(text, tokens):
    """检查 text 中是否出现任一强结论 token（具体数字/排名/超越/增长率）。

    用于 strong_claim_corroborated：判断独立 credible/official 源是否『明确支持同一具体结论』，
    而非仅仅报道了同一事件。
    """
    if not tokens:
        return False
    text = text or ""
    return any(tok in text for tok in tokens)


def _rewrite_title_conservative(title, claims):
    """从标题剥离强结论从句，仅保留已证实事实。无法安全改写返回 None。

    关键：仅当确实有强结论从句被剥离（kept 数量减少）才返回改写结果；
    否则返回 None，避免仅因分隔符规范化(：→，)而误判为"已改写"。
    """
    seps = re.compile(r"[：:；;、，,。]+")
    clauses = [c.strip() for c in seps.split(title) if c.strip()]
    if not clauses:
        return None
    kept = [c for c in clauses if not any(kw in c for kw in claims)]
    if len(kept) == len(clauses):
        return None  # 没有任何强结论从句被剥离，无需改写
    if not kept:
        return None
    new_title = "，".join(kept).strip("，, 。. ")
    return new_title or None


def gate_conclusion_consistency(topic, tier, strong_claim_corroborated):
    """来源与结论一致性（P0-2 改写版）：强结论无独立可信证据必须改写或拒绝，不得保留再降级。

    返回 dict: decision(keep|reject), reason, flagged_claims, unsubstantiated_rank, rewrite
      - rewrite: {"original_title","conservative_title","claims","reason"} 或 None
    """
    title = topic.get("title") or ""
    summary = topic.get("summary") or ""
    # 强结论检测只看标题（P0-2：针对"登顶/第一"等标题强结论；摘要为分析语境，
    # 其中出现的强结论词不应触发改写/拒绝，否则会把无标题强结论的可信源误杀）。
    claims = _detect_strong_claims(title)
    res = {"decision": "keep", "reason": "", "flagged_claims": [],
           "unsubstantiated_rank": False, "rewrite": None,
           "strong_claim_corroborated": bool(strong_claim_corroborated)}
    if not claims:
        return res
    # 自相矛盾 -> 直接 reject
    if any(k in summary for k in _CONTRA_KEYWORDS):
        res["decision"] = "reject"
        res["reason"] = "标题强结论(%s)与摘要自相矛盾，拒绝而非降分" % "/".join(claims)
        res["flagged_claims"] = claims
        return res
    # 具体强结论已被充分证据支持（≥2 独立 credible 同源事件同结论，或官方报告直含该数字）-> 保留
    if strong_claim_corroborated:
        return res
    # 无独立可信证据 -> 必须改写或拒绝（不得保留"登顶"标题再降级 S→A）
    conservative = _rewrite_title_conservative(title, claims)
    if conservative and conservative != title.strip():
        res["unsubstantiated_rank"] = True   # 仍封顶 S->A
        res["flagged_claims"] = claims
        res["rewrite"] = {
            "original_title": title,
            "conservative_title": conservative,
            "claims": claims,
            "reason": "强结论(%s)无充分独立证据（仅事件存在被旁证，不等于具体结论成立），已改写为仅陈述已证实事实" % "/".join(claims),
        }
        res["reason"] = res["rewrite"]["reason"]
        return res
    # 强结论占满标题时，回退到事件身份字段，不因无证数字/排名整条淘汰。
    subject = (topic.get("event_subject") or "").strip()
    obj = (topic.get("event_object") or "").strip()
    if subject or obj:
        conservative = (subject + obj + "相关动态").strip()
        res["unsubstantiated_rank"] = True
        res["flagged_claims"] = claims
        res["rewrite"] = {
            "original_title": title,
            "conservative_title": conservative,
            "claims": claims,
            "reason": "无证强结论已移除，回退为事件事实标题",
        }
        res["reason"] = res["rewrite"]["reason"]
        return res
    res["decision"] = "reject"
    res["flagged_claims"] = claims
    res["reason"] = "强结论无证据且缺少可用事件身份，拒绝"
    return res


def extract_underlying_event(topic):
    """基于 实体|事件类型|切面 的 underlying_event 键，用于重复边界（同事件不同角度）。"""
    title = topic.get("title") or ""
    summary = topic.get("summary") or ""
    es = topic.get("event_subject") or ""
    eo = topic.get("event_object") or ""
    text = title + "。" + summary
    ent_parts = _split_entities(es)
    entity = ent_parts[0] if ent_parts else ""
    entity = _ENTITY_ALIAS.get(entity, entity)
    # 事件类型
    if any(k in text for k in ("独立上市", "上市传闻", "IPO", "ipo", "军令状", "拟上市", "分拆上市")):
        etype = "上市传闻"
    elif any(k in text for k in ("融资", "估值", "增资", "投资")):
        etype = "融资估值"
    elif any(k in text for k in ("发布", "上线", "开源", "推出", "首发")):
        etype = "发布上线"
    elif any(k in text for k in ("下线", "整改", "合规", "管制", "新规", "办法")):
        etype = "合规管制"
    else:
        etype = (topic.get("event_action") or "unknown")
    # 切面细分
    facet = ""
    for kw, f in _FACET_KEYWORDS:
        if kw in text:
            facet = f
            break
    if not facet:
        obj_parts = _split_entities(eo)
        facet = obj_parts[0][:8] if obj_parts else etype
    return "%s|%s|%s" % (entity, etype, facet)


def _keeper_key(t):
    """重复边界中'保留哪条'的排序键：可信度 > 来源权威 > heat > 摘要完整度。"""
    gate = t.get("_p2_gate") or {}
    tier = gate.get("source_tier", "weak_primary")
    torder = {"official": 0, "credible": 1, "weak_primary": 2, "blocked_primary": 3}
    src = t.get("source") or ""
    if any(k in src for k in ("证券时报", "财新", "证券", "研报", "研究院", "官网")):
        auth = 0
    elif any(k in src for k in ("新浪", "腾讯新闻", "搜狐", "中华网", "东方财富", "网易")):
        auth = 1
    else:
        auth = 2
    return (torder.get(tier, 2), auth, -(t.get("heat_score") or 0),
            -(len(t.get("summary") or "")))


def _find_canonical_source(t, topics):
    """为 blocked_primary 寻找同『具体事件』(完整 underlying_event，含切面) 的独立可信 canonical 主源。

    必须用完整 underlying_event（entity|type|facet）匹配，不能只用粗粒度 entity|type：
    否则会把"腾讯混元"误归因到同厂但不同事件的"腾讯Hy3调用量"可信源，造成来源错配。
    """
    ue = extract_underlying_event(t)
    th = _host_of(t.get("source_url"))
    for c in topics:
        if c is t:
            continue
        if extract_underlying_event(c) != ue:
            continue
        if c.get("_p2_gate", {}).get("source_tier") == "credible":
            ch = _host_of(c.get("source_url"))
            if ch and ch != th:
                return {"source": c.get("source"), "source_url": c.get("source_url")}
    return None


def gate_duplicate_boundary(topics):
    """基于 underlying_event 的同事件不同评论角度（P0-3：仅处理前置通过的候选）。

    入参 topics 必须是已通过前置门禁的候选（eligible）；rejected 候选不参与，
    既不会成为 keeper，也不会导致有效候选被丢弃。

    返回 {title: (is_dup_angle, keep_title, drop)}；drop=True 表示应被丢弃。
    """
    by_event = {}
    for t in topics:
        by_event.setdefault(extract_underlying_event(t), []).append(t)
    result = {}
    for group in by_event.values():
        if len(group) <= 1:
            for t in group:
                result[t.get("title")] = (False, None, False)
            continue
        keeper = min(group, key=_keeper_key)
        for t in group:
            if t is keeper:
                result[t.get("title")] = (True, keeper.get("title"), False)
            else:
                result[t.get("title")] = (True, keeper.get("title"), True)
    return result


def apply_p2_quality_gate(topics, today=None):
    """对候选列表执行全部 P2 门禁（P2.1）。

    返回 (gated_topics, summary)：
      - gated_topics: 通过/降级后的候选（被 reject 的已移出）
      - summary     : 审计汇总（keep/downgrade/reject 计数 + 每条决策明细 + 标题改写）

    审计字段写入每个 topic 的 _p2_gate（不改动 hot_topics 表结构）。
    """
    if today is None:
        today = datetime.now()
    elif isinstance(today, str):
        today = datetime.strptime(today, "%Y-%m-%d")

    def _cat_age(t):
        cat = t.get("category") or "市场热点"
        return CATEGORY_MAX_AGE.get(cat, 7)

    # 1) 来源分层（供 corroboration 使用）
    for t in topics:
        tier, reason = classify_source_tier(t.get("source"), t.get("source_url"))
        t.setdefault("_p2_gate", {})
        g = t["_p2_gate"]
        g["source_tier"] = tier
        g["source_policy_reason"] = reason
        g["event_corroborated"] = False
        g["strong_claim_corroborated"] = False
        g["corroborating_sources"] = []
        g["canonical_source"] = None
        g["canonical_counterpart"] = None

    # 2) 池级旁证（P2.3：使用 topic_dedup.normalized_events_mergeable 作为真正的完整规范化事件键）
    #    event_corroborated：弱/黑名单候选是否被独立 credible/official 证明为同一『具体事件』。
    #        仅 credible/official -> weak/blocked 单向；弱/黑名单绝不能反向佐证可信源。
    #    strong_claim_corroborated：标题具体数字/排名/超越/增长率是否被充分证据直接支持。
    #        仅当 ≥2 独立 credible 同源事件明确支持同一具体结论，或官方/原始报告直接包含该
    #        数字/结论；"报道同一事件"不等于"支持登顶/10倍/79%等具体结论"。
    #    事件兼容依据：复用 topic_dedup.normalized_events_mergeable（P1/P1.2 能力），
    #        要求显式 event_subject + event_object + event_action 三者齐全且规范化兼容才互证；
    #        缺字段默认不自动旁证；facet 作为额外约束（其内部由 action/object 兼容承载），
    #        不能替代完整的 subject/object/action。extract_underlying_event 仅保留给
    #        gate_duplicate_boundary（评论角度去重）与审计字段，不再作为旁证证据键。
    def _same_event(a, b):
        # 完整规范化同事件兼容（含显式字段校验、客体一致、共享主体、日期≤3天、动作互斥、证据）
        ok, _, _ = normalized_events_mergeable(a, b)
        return ok

    # 2a) event_corroborated（单向：credible/official 佐证 weak/blocked 的事件存在）
    for t in topics:
        tier = t["_p2_gate"]["source_tier"]
        if tier not in ("weak_primary", "blocked_primary"):
            continue
        th = _host_of(t.get("source_url"))
        for c in topics:
            if c is t:
                continue
            ctier = c["_p2_gate"]["source_tier"]
            if ctier not in ("credible", "official"):
                continue
            # 官方只证自身：不能做他厂弱源的独立旁证
            if ctier == "official" and not _same_vendor(t, c):
                continue
            ch = _host_of(c.get("source_url"))
            if not ch or ch == th:
                continue  # 同 host / 同稿转载，不算独立
            # 仅当完整规范化同事件（显式 subject/object/action 齐全且兼容）才互证
            if not _same_event(c, t):
                continue
            # 单向：credible/official 佐证 weak/blocked 的事件存在（不反向标记可信源）
            t["_p2_gate"]["event_corroborated"] = True
            t["_p2_gate"]["corroborating_sources"].append(
                c.get("source") or c.get("title"))
            break

    # 2b) strong_claim_corroborated（具体强结论的充分证据，独立 credible / 官方报告）
    for t in topics:
        claims = _detect_strong_claims(t.get("title") or "")
        if not claims:
            continue
        cred_hosts = set()
        official_support = False
        th_self = _host_of(t.get("source_url"))
        ctier_self = t["_p2_gate"]["source_tier"]
        if ctier_self == "credible" and th_self:
            # 候选自身即一条可信源（其标题已含该具体结论），计入"≥2 独立 credible"
            cred_hosts.add(th_self)
        for c in topics:
            if c is t:
                continue
            ctier = c["_p2_gate"]["source_tier"]
            if ctier not in ("credible", "official"):
                continue
            # 必须完整规范化同事件（显式 subject/object/action 齐全且兼容）
            if not _same_event(c, t):
                continue
            if not _claim_tokens_present(
                    (c.get("title") or "") + " " + (c.get("summary") or ""), claims):
                continue
            if ctier == "official" and _same_vendor(t, c):
                official_support = True
            elif ctier == "credible":
                ch = _host_of(c.get("source_url"))
                if ch and ch != th_self:
                    cred_hosts.add(ch)
        # "≥2 独立 credible 同源事件明确支持同一具体结论" 或 "官方/原始报告直接包含该数字"
        if official_support or len(cred_hosts) >= 2:
            t["_p2_gate"]["strong_claim_corroborated"] = True

    # 3) 逐条门禁（来源 / 事件时间 / 原子性 / 结论）
    decisions = []
    for t in topics:
        g = t["_p2_gate"]
        tier = g["source_tier"]
        # 3a) 来源两层策略
        #     weak_primary 通过日期/原子性底线后统一降级为 B；
        #     blocked_primary 始终拒绝（P2.2 三）：绝不把可信 source_url 挂到 CSDN 标题生成的
        #         候选上；可信同事件候选由其自身保留。canonical 同源候选仅写入审计字段解释。
        src_decision = "keep"
        src_reason = ""
        canonical = None
        if tier == "blocked_primary":
            # 始终拒绝；可信同事件候选仅作审计记录，不改变 blocked 来源/入选结果
            canon = _find_canonical_source(t, topics)
            g["canonical_counterpart"] = canon["source"] if canon else None
            src_decision = "reject"
            src_reason = ("blocked_primary(内容农场/黑名单 host) 始终拒绝；"
                          "可信同事件候选由其自身保留，不挂接其来源"
                          + ("（审计：存在可信同事件候选 %s）" % canon["source"] if canon else ""))
        elif tier == "weak_primary":
            event_complete = all((t.get(k) or "").strip() for k in (
                "event_subject", "event_object", "event_action"))
            if event_complete:
                src_decision = "downgrade"
                src_reason = "weak_primary 事件完整，降级为 B"
            else:
                src_decision = "reject"
                src_reason = "weak_primary 缺少完整事件主体/客体/动作，拒绝"

        # 3b) 事件时间（page_pub_date/event_date 契约 + 分类时效）
        ev = gate_event_recency(t, today, page_pub_date=t.get("page_pub_date"),
                                category_max_age=_cat_age(t))
        at = gate_single_event_atomicity(t)
        cc = gate_conclusion_consistency(t, tier, g["strong_claim_corroborated"])

        rej = []
        if src_decision == "reject":
            rej.append("来源:" + src_reason)
        if ev["decision"] == "reject":
            rej.append("事件时间:" + ev["reason"])
        if at["decision"] == "reject":
            rej.append("原子性:" + at["reason"])
        if cc["decision"] == "reject":
            rej.append("结论:" + cc["reason"])

        final_decision = "reject" if rej else (
            "downgrade" if src_decision == "downgrade" else "keep")

        # 降级：弱有旁证 -> 降 B；或强结论无旁证且当前 S -> 降 A
        downgraded_to = None
        if final_decision == "downgrade":
            downgraded_to = "B"
        elif final_decision == "keep" and cc.get("unsubstantiated_rank") and t.get("level") == "S":
            downgraded_to = "A"
        if downgraded_to and downgraded_to != t.get("level"):
            t["level"] = downgraded_to

        # 应用标题改写（强结论无证据 -> 仅陈述已证实事实）。
        # 降级（weak 有旁证->B）同样必须剥离强结论标题（P0-2：不得保留"登顶"标题再降级）。
        if cc.get("rewrite") and final_decision != "reject":
            t["title"] = cc["rewrite"]["conservative_title"]

        ue = extract_underlying_event(t)
        g.update({
            "event_time": ev,
            "atomicity": at,
            "conclusion": cc,
            "source_decision": src_decision,
            "decision": final_decision,
            "decision_reason": ("；".join(rej) if rej else
                                (src_reason if src_decision == "downgrade"
                                 else (cc.get("rewrite", {}).get("reason", "")
                                       if cc.get("unsubstantiated_rank") else ""))),
            "downgraded_to": downgraded_to,
            "underlying_event": ue,
            "canonical_source": None,
            "canonical_counterpart": g["canonical_counterpart"],
        })
        decisions.append({
            "title": t.get("title"), "source": t.get("source"),
            "source_url": t.get("source_url"), "level": t.get("level"),
            "heat_score": t.get("heat_score"), "source_tier": g["source_tier"],
            "source_policy_reason": g["source_policy_reason"],
            "event_corroborated": g["event_corroborated"],
            "strong_claim_corroborated": g["strong_claim_corroborated"],
            "corroborating_sources": g["corroborating_sources"],
            "canonical_source": g["canonical_source"],
            "canonical_counterpart": g["canonical_counterpart"],
            "source_decision": src_decision,
            "decision": final_decision, "decision_reason": g["decision_reason"],
            "downgraded_to": downgraded_to, "underlying_event": ue,
            "is_composite": at["is_composite"], "stale_repackage": ev["stale_repackage"],
            "event_time": ev, "title_rewrite": cc.get("rewrite"),
        })

    # 4) 重复边界（仅处理前置通过的候选；rejected 不参与 keeper/丢弃）
    eligible = [t for t in topics if t["_p2_gate"]["decision"] != "reject"]
    dup_map = gate_duplicate_boundary(eligible)
    for t in eligible:
        info = dup_map.get(t.get("title"))
        if info and info[2]:  # drop
            t["_p2_gate"]["decision"] = "reject"
            ue = t["_p2_gate"].get("underlying_event")
            reason = ("重复边界: 与同事件不同角度候选「%s」归为同一 underlying_event(%s)，"
                      "保留更完整/可信的一条" % (info[1], ue))
            t["_p2_gate"]["decision_reason"] = reason
            for d in decisions:
                if d["title"] == t.get("title"):
                    d["decision"] = "reject"
                    d["decision_reason"] = reason

    kept = [t for t in topics if t.get("_p2_gate", {}).get("decision") != "reject"]
    summary = {
        "total": len(topics),
        "keep": sum(1 for d in decisions if d["decision"] == "keep"),
        "downgrade": sum(1 for d in decisions if d["decision"] == "downgrade"),
        "reject": sum(1 for d in decisions if d["decision"] == "reject"),
        "rejects": [d for d in decisions if d["decision"] == "reject"],
        "downgrades": [d for d in decisions if d["decision"] == "downgrade"],
        "keeps": [d for d in decisions if d["decision"] == "keep"],
        "composite_rejected": [d["title"] for d in decisions if d.get("is_composite")],
        "stale_repackage_rejected": [d["title"] for d in decisions if d.get("stale_repackage")],
        "title_rewrites": [d["title_rewrite"] for d in decisions if d.get("title_rewrite")],
        # P2.2 四：kept 改写 vs 已拒绝候选的"假设改写"分开统计，避免把已拒绝记录算成实际改写产出
        "kept_title_rewrites": [
            d["title_rewrite"] for d in decisions
            if d.get("title_rewrite") and d["decision"] in ("keep", "downgrade")],
        "rejected_hypothetical_rewrites": [
            d["title_rewrite"] for d in decisions
            if d.get("title_rewrite") and d["decision"] == "reject"],
        "decisions": decisions,
    }
    return kept, summary


def count_today(date_tag):
    db = sqlite3.connect(str(ROOT / "data" / "content_ops.db"))
    c = db.execute(
        "SELECT COUNT(*) FROM hot_topics WHERE date(fetched_at)=?", (date_tag,)
    ).fetchone()[0]
    db.close()
    return c


# ══════════════════════════════════════════════════════
# 主流程
# ══════════════════════════════════════════════════════
# ════════════════════════════════════════════════════════════════
# P3 · target-aware 两阶段容量（triage 轻量预筛 + 完整生成 + 质量护栏）
# 仅影响 target_new 模式；默认模式（run_pipeline_core）完全不变。
# ════════════════════════════════════════════════════════════════

TRIAGE_OUTPUT_CONTRACT = """
# 轻量预筛任务（不生成完整选题，仅输出结构化 verdict）
- 你面对一批【原始搜索候选】（不是选题）。请对【每一条】候选给出轻量 verdict，不要只返回 Top 5。
- 必须覆盖输入中全部候选（以提示中的 [#{id}] 编号为准），不得遗漏；信息不足仍须输出该 id 并说明 reason。
- 输出严格 JSON 对象：{"triage":[{"candidate_id":"#k","keep":true|false,"reason":"最多30字",
  "event_subject":"","event_object":"","event_action":"",
  "event_date":"YYYY-MM-DD 或 null","category":"市场热点|行业选题|国家政策|研报",
  "track":"track1|track2","preliminary_heat":0-100,
  "source_evidence":"credible|official|weak|blocked|unknown"}]}
- candidate_id 必须用井号格式 "#k"（如第一条为 "#1"）；若返回纯数字 "1" 也兼容，但优先使用 "#k"。
- reason 不得超过 30 个中文字符，简明说明 keep/reject 依据即可。
- 仅输出该 JSON，不要解释或 markdown。
- 粗筛：明显无关/诈骗/纯软广/内容农场(csdn、下载站、镜像) → keep=false 并 reason 注明；其余 keep=true 并填事件字段。
"""

# P3 容量与质量常量（集中、可审计，禁止散落魔法数字）
P3_SA_MIN_RATIO = 0.80          # S/A 至少占实际 INSERT 的 80%
P3_B_MAX_RATIO = 0.20           # B 最多占 20%
P3_ENTITY_CAP = 5               # 单一主体最多 5 条
P3_DOMAIN_CAP = 10              # 单一来源域最多 10 条
P3_TRACK1_SUGGEST = (65, 75)    # track1 建议占比区间(%)
P3_TRACK2_SUGGEST = (25, 35)    # track2 建议占比区间(%)
P3_TRIAGE_MAX_TOKENS = 3000     # 轻量预筛 token 上限（控制成本；2000 易触发 length 截断，提至 3000）
P3_BUFFER_RATIO = 1.20          # Pass 2 目标缓冲系数


def p3_soft_floor(target_new):
    """动态软下限：target_new 的一半（向下取整），至少 1。

    - target_new=50 → 25；target_new=100 → 50。
    取代原先硬编码的 70（旧值对应 target_new=100 的首次真实验收下限，已不再适用）。
    仅作审计 / 降级成功判定参考，不强制失败。
    """
    return max(1, (target_new or 0) // 2)


def compute_search_budget(target_new):
    """target-aware 搜索容量预算（可审计，非魔法数字）。

    - target_new=50  → 约 450 候选
    - target_new=100 → 约 900 候选
    - 线性 budget=target_new*9，并对 50/100 锚定取整；按波次提前停止，不要求耗满。
    """
    if not target_new or target_new <= 0:
        return 0
    budget = target_new * 9
    if target_new <= 50:
        budget = max(budget, 450)
    else:
        budget = max(budget, 900)
    return int(budget)


def _host_of_url(url):
    if not url:
        return ""
    try:
        from urllib.parse import urlparse
        net = urlparse(url).netloc.lower()
        if net.startswith("www."):
            net = net[4:]
        return net
    except Exception:
        return ""


def _source_quota_key(topic):
    """返回 P3 来源容量配额使用的稳定身份键。

    普通 URL 继续按真实域名限流。Google News 等聚合器的 URL 全部落在
    news.google.com；若仍按 URL host 计数，会把不同出版方误判成同一家媒体。
    聚合器因此优先使用 recover/事实锁定后保存的真实 source 标签，并做大小写、
    空白归一化。来源标签缺失时保守回退到聚合器域名，继续受单域上限约束。
    """
    source = (topic.get("source") or topic.get("publisher")
              or topic.get("account") or "").strip()
    domain = _host_of_url(topic.get("source_url") or "")
    if domain in _AGGREGATOR_HOSTS and source:
        normalized = re.sub(r"\s+", " ", source).strip().casefold()
        if normalized:
            return "publisher:%s" % normalized
    return domain or source or "unknown"


def _derive_entity(t):
    es = (t.get("event_subject") or "").strip()
    if es:
        return es
    title = (t.get("title") or "").strip()
    if title:
        return title.split()[0][:20]
    return (t.get("source") or "unknown")


def _level_of(t):
    lvl = (t.get("level") or "").upper()
    if lvl in ("S", "A", "B"):
        return lvl
    heat = int(t.get("heat_score") or 0)
    return "S" if heat >= 85 else "A" if heat >= 70 else "B"


def parse_triage_json(raw_text):
    """解析 triage 轻量预筛输出，返回 list[dict]。容错去 ``` 与数组。"""
    if not raw_text:
        return []
    txt = raw_text.strip()
    if txt.startswith("```"):
        txt = txt.strip("`")
        if txt.lstrip().startswith("json"):
            txt = txt.lstrip()[4:]
    try:
        obj = json.loads(txt)
    except Exception:
        return []
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        if "triage" in obj and isinstance(obj["triage"], list):
            return obj["triage"]
        for v in obj.values():
            if isinstance(v, list) and v and isinstance(v[0], dict) and "candidate_id" in v[0]:
                return v
    return []


def _normalize_cid(cid):
    """把 candidate_id 统一成整数候选索引（1-based）。

    同时接受 "#1" 与 "1" 两种格式（prompt 要求 "#k"，但向后兼容历史数字格式），
    内部统一成 int；无法解析返回 None。
    """
    if cid is None:
        return None
    s = str(cid).strip()
    if not s:
        return None
    if s.startswith("#"):
        s = s[1:]
    try:
        return int(s)
    except Exception:
        return None


def _cap_reason(s, n=30):
    """reason 截断为至多 n 个中文字符，减少无效输出与 token 浪费。"""
    s = (s or "").strip()
    return s[:n]


def format_triage_user_prompt(batch, batch_idx, total_batches, date_str):
    header = (
        f"今天是 {date_str}。以下是第 {batch_idx + 1}/{total_batches} 批搜索候选"
        f"（共 {len(batch)} 条）。请对【每一条】做轻量预筛 verdict，覆盖全部 [#{id}]。\n"
        "仅输出 JSON：{\"triage\":[{\"candidate_id\":\"#k\",\"keep\":true|false,"
        "\"reason\":\"最多30字\",\"event_subject\":\"\",\"event_object\":\"\",\"event_action\":\"\","
        "\"event_date\":\"YYYY-MM-DD 或 null\",\"category\":\"市场热点|行业选题|国家政策|研报\","
        "\"track\":\"track1|track2\",\"preliminary_heat\":0-100,"
        "\"source_evidence\":\"credible|official|weak|blocked|unknown\"}]}。\n"
        "candidate_id 必须用井号格式 \"#k\"（如首条为 \"#1\"）。\n\n"
        "## 本批候选\n"
    )
    blocks = "\n".join(format_candidate_block(c, i + 1) for i, c in enumerate(batch))
    return header + blocks


def evaluate_triage_batch(batch, batch_idx, total_batches, system_prompt, call_fn,
                          date_str, llm_raw_dir, run_prefix, max_tokens=P3_TRIAGE_MAX_TOKENS,
                          tracker=None, max_batch_retries=2):
    """Pass 1 轻量预筛：对整批候选产出 verdict（覆盖全部 candidate_id）。

    缺失项自动重试一次；仍缺失记为 triage_error（keep=false，不静默丢失）。
    返回 topics：长度 == len(batch)，每条 = 原始候选字段 + triage verdict。
    """
    user_prompt = format_triage_user_prompt(batch, batch_idx, total_batches, date_str)
    result = {
        "batch_idx": batch_idx, "ok": False, "candidate_count": len(batch),
        "topics": [], "triage_error_ids": [], "attempts": [], "error": None,
    }
    if tracker:
        tracker.acquire()
    try:
        topics_out = [None] * len(batch)
        for attempt in range(1, max_batch_retries + 1):
            resp = call_fn(system_prompt, user_prompt, max_tokens)
            content = resp.get("content", "") or ""
            err = resp.get("error")
            finish_reason = resp.get("finish_reason")
            raw_path = (Path(llm_raw_dir) /
                        f"{run_prefix}_triage_batch_{batch_idx + 1:02d}_attempt_{attempt}.json")
            save_raw_response(raw_path, {
                "batch_idx": batch_idx + 1, "candidate_count": len(batch),
                "request_time": datetime.now().isoformat(timespec="seconds"),
                "finish_reason": finish_reason,
                "usage": resp.get("usage"), "error": str(err) if err else None,
                "content": content,
            })
            result["attempts"].append({
                "attempt": attempt, "error": str(err) if err else None,
                "content_len": len(content), "finish_reason": finish_reason,
            })
            verdicts = []
            if not err and content:
                try:
                    verdicts = parse_triage_json(content)
                except Exception:
                    verdicts = []
            by_id = {}
            for v in verdicts:
                # candidate_id 同时接受 "#1" 与 "1"（prompt 要求 "#k"，向后兼容数字格式）
                idx = _normalize_cid(v.get("candidate_id"))
                if idx is not None and 1 <= idx <= len(batch):
                    by_id[idx - 1] = v
            missing = []
            for i in range(len(batch)):
                if i in by_id:
                    topics_out[i] = by_id[i]
                else:
                    missing.append(i)
            # 成功条件：全部覆盖 且 未被 length 截断（截断可能丢失尾部候选 verdict）
            truncated = (finish_reason == "length")
            if not missing and not truncated:
                result["ok"] = True
                break
            if attempt < max_batch_retries:
                # finish_reason=length 必须重试；缺失也重试；用尽重试后再判定
                continue
            # 已用尽重试：仍缺失的候选记为 triage_error（仅真正缺失的 ID，不冤杀已返回者）
            for i in missing:
                topics_out[i] = {
                    "candidate_id": str(i + 1), "keep": False,
                    "reason": "triage_error: 模型未返回该候选 verdict",
                    "event_subject": "", "event_object": "", "event_action": "",
                    "event_date": None, "category": "行业选题", "track": "industry",
                    "preliminary_heat": 0, "source_evidence": "unknown",
                    "_triage_error": True,
                }
            result["triage_error_ids"] = [i + 1 for i in missing]
            result["ok"] = True  # 批已处理完（含 error 标记），不视为整批失败
        assembled = []
        for i, c in enumerate(batch):
            tv = topics_out[i] or {
                "candidate_id": str(i + 1), "keep": False, "reason": "triage_error",
                "_triage_error": True,
            }
            # reason 截断为至多 30 中文字符，减少无效输出
            if isinstance(tv, dict) and "reason" in tv:
                tv = dict(tv)
                tv["reason"] = _cap_reason(tv.get("reason"), 30)
            merged = dict(c)
            merged["triage"] = tv
            merged["triage_keep"] = bool(tv.get("keep")) and not tv.get("_triage_error")
            merged["triage_error"] = bool(tv.get("_triage_error"))
            assembled.append(merged)
        result["topics"] = assembled
        return result
    finally:
        if tracker:
            tracker.release()


def _p3_topic_from_candidate(cand):
    """把通过 Pass 1 的候选+verdict 组装成可进 P2/去重/入库的 topic dict。"""
    tv = cand.get("triage") or {}
    heat = int(tv.get("preliminary_heat") or cand.get("heat_score") or 60)
    lvl = "S" if heat >= 85 else "A" if heat >= 70 else "B"
    return {
        "title": cand.get("title", "") or tv.get("title", ""),
        "source_url": cand.get("url", "") or "",
        "source": cand.get("source") or cand.get("_source_type") or "",
        "event_date": tv.get("event_date") or cand.get("pub_time") or "",
        "category": tv.get("category") or cand.get("category") or "行业选题",
        "track": tv.get("track") or "industry",
        "heat_score": heat,
        "level": lvl,
        "event_subject": tv.get("event_subject") or "",
        "event_object": tv.get("event_object") or "",
        "event_action": tv.get("event_action") or "",
        "summary": cand.get("summary") or "",
        "source_evidence": tv.get("source_evidence") or "unknown",
        "_triage_reason": tv.get("reason") or "",
    }


def _simple_pass2_topic(cand, candidate_id):
    """Pass2 未生成完整内容时，用已通过 P2 的原始事实生成简版选题。"""
    t = dict(cand)
    title = (t.get("title") or "").strip()
    t["candidate_id"] = "#%d" % candidate_id
    t["summary"] = (t.get("summary") or title).strip()
    t["topic_reason"] = t.get("topic_reason") or "基于公开事件事实整理的简版选题。"
    t["angles"] = t.get("angles") or ([title] if title else [])
    t["keywords"] = t.get("keywords") or [x for x in (
        t.get("event_subject"), t.get("event_object")) if x]
    t["score_detail"] = t.get("score_detail") or {}
    t["_simple_pass2_fallback"] = True
    return t


def _hard_pass2_reject(reason):
    text = (reason or "").lower()
    return any(k in text for k in (
        "多事件", "拼盘", "日期无效", "时效性已过", "陈年旧闻",
        "内容农场", "下载站", "镜像站", "csdn", "跨品牌", "诈骗"))


def apply_p3_capacity_guard(pool, target_new):
    """P3 质量护栏：在 P2 通过 + 事件去重后的候选池上，按配额选出最终有序列表。

    - 数量优先：B 级可补足容量，不再要求旁证配额；blocked 已由 P2 排除。
    - blocked_primary 已被 P2 排除；每条规范化事件仅 1 条（去重已保证）。
    - 单一主体最多 5 条、单一真实来源最多 10 条；Google News 等聚合器按真实
      publisher/source 计数，不把 news.google.com 当作一家媒体。
    - track1 建议 65-75、track2 建议 25-35（软约束，不强制失败）。
    返回 (selected_list, stats)。
    """
    import math
    if target_new is None or target_new <= 0:
        target_new = len(pool)
    ordered = sorted(
        pool,
        key=lambda t: (LEVEL_RANK.get(_level_of(t), 9), -(t.get("heat_score") or 0)),
    )
    sa_cap = math.ceil(target_new * P3_SA_MIN_RATIO)
    entity_counts = {}
    domain_counts = {}
    selected = []
    s_count = a_count = b_count = 0
    dropped = {"entity_cap": 0, "domain_cap": 0, "b_no_corrob": 0, "b_cap": 0,
               "sa_cap": 0, "target_reached": 0}
    entity_dist = {}
    domain_dist = {}
    track_counts = {"track1": 0, "track2": 0}
    for t in ordered:
        # P3.4.1 五：达到 target_new 后不再选入，但必须将剩余候选计入 target_reached，
        # 禁止静默消失（守恒不变量：pool = selected + sum(dropped.values())）。
        if len(selected) >= target_new:
            dropped["target_reached"] += 1
            continue
        lvl = _level_of(t)
        entity = (t.get("event_subject") or "").strip() or _derive_entity(t)
        domain = _source_quota_key(t)
        is_b = (lvl == "B")
        if entity_counts.get(entity, 0) >= P3_ENTITY_CAP:
            dropped["entity_cap"] += 1
            continue
        if domain_counts.get(domain, 0) >= P3_DOMAIN_CAP:
            dropped["domain_cap"] += 1
            continue
        if is_b:
            pass
        else:
            if (s_count + a_count) >= sa_cap and len(selected) >= target_new:
                dropped["sa_cap"] += 1
                continue
        selected.append(t)
        entity_counts[entity] = entity_counts.get(entity, 0) + 1
        domain_counts[domain] = domain_counts.get(domain, 0) + 1
        entity_dist[entity] = entity_dist.get(entity, 0) + 1
        domain_dist[domain] = domain_dist.get(domain, 0) + 1
        tr = _normalize_track(t)
        track_counts[tr] = track_counts.get(tr, 0) + 1
        if is_b:
            b_count += 1
        elif lvl == "S":
            s_count += 1
        else:
            a_count += 1
    n = len(selected)
    quality_floor_met = (n > 0) and ((s_count + a_count) >= math.ceil(n * P3_SA_MIN_RATIO)) \
        and (b_count <= math.floor(n * P3_B_MAX_RATIO))
    stats = {
        "selected": n,
        "s_count": s_count,
        "a_count": a_count,
        "b_count": b_count,
        "entity_distribution": entity_dist,
        "source_domain_distribution": domain_dist,
        "track_distribution": track_counts,
        "quality_floor_met": quality_floor_met,
        "dropped": dropped,
    }
    return selected, stats


# P3.4 四：分段瓶颈优先级（并列时偏向更下游，使 generation/post_generation 优先于
# source/db_merge，符合「阻止 Pass2 制造新事实」的归因意图）。
_SEG_PRIORITY = {
    "source_quality_shortfall": 1,
    "db_merge_shortfall": 2,
    "generation_shortfall": 3,
    "post_generation_quality_shortfall": 4,
}


def classify_shortfall(stats):
    """P3.4 短缺分段归因：不再单一 search_shortfall，按主要瓶颈判定。

    合法类型：target_reached / triage_shortfall / source_quality_shortfall /
    db_merge_shortfall / generation_shortfall / post_generation_quality_shortfall /
    search_shortfall。

    优先级（从最具体的根因到最上游）：
      1. target_reached                       — 实际/预计 INSERT 已达标
      2. 分段瓶颈（提供分段损失时）— 取损失最大的段；并列偏向更下游
         (source_quality < db_merge < generation < post_generation)
      3. 回退（无分段数据时兼容旧测试）：
         quality_floor_met=False -> p2_quality_shortfall
         triage_keep<t          -> triage_shortfall
         projected_insert>=t    -> db_merge_shortfall
         其余                   -> search_shortfall
    注：search_to_triage 属预期预处理丢弃（去重/预筛），不计入 shortfall 根因。
    """
    t = stats.get("target_new") or 0
    ins = stats.get("final_projected_insert",
                    stats.get("actual_insert", 0))
    if ins >= t:
        return "target_reached"
    # 分段瓶颈（P3.4）：若提供分段损失，按主要瓶颈判定
    seg = {
        "source_quality_shortfall": stats.get("triage_to_p2", 0),
        "db_merge_shortfall": stats.get("p2_to_predb", 0),
        "generation_shortfall": (stats.get("predb_to_pass2", 0)
                                 + stats.get("pass2_generation_reject", 0)),
        "post_generation_quality_shortfall": stats.get("pass2_post_p2_reject", 0),
    }
    if any(v > 0 for v in seg.values()):
        best = max(seg, key=lambda k: (seg[k], _SEG_PRIORITY[k]))
        return best
    # 回退：无分段数据时兼容旧逻辑（旧测试用旧字段）
    if not stats.get("quality_floor_met", True):
        return "p2_quality_shortfall"
    if stats.get("triage_keep", 0) < t:
        return "triage_shortfall"
    if stats.get("projected_insert", 0) >= t:
        return "db_merge_shortfall"
    return "search_shortfall"


class DBPrecheckError(Exception):
    """no-save 只读模式的 DB 预检失败：DB 缺失或 schema 不兼容（绝不创建/迁移）。"""


def open_readonly_db(db_path):
    """以只读模式打开真实 DB 供 no-save 预匹配；不创建、不写、不迁移 schema。

    - DB 文件不存在 → 抛 DBPrecheckError（no-save 绝不创建数据库）。
    - schema 不兼容（hot_topics 缺必要列）→ 抛 DBPrecheckError。
    - 仅做 SELECT；任何 CREATE/ALTER/INSERT/UPDATE 都会被 SQLite 拒绝。
    """
    if not os.path.exists(db_path):
        raise DBPrecheckError(
            f"DB 不存在（no-save 只读模式不会创建）: {db_path}")
    try:
        uri = Path(os.path.abspath(db_path)).as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.OperationalError as e:
        raise DBPrecheckError(f"无法以只读模式打开 DB: {e}")
    # schema 兼容检查：hot_topics 必须存在且含必要列（不迁移）
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(hot_topics)")}
    except sqlite3.OperationalError:
        conn.close()
        raise DBPrecheckError(
            "hot_topics 表不存在（no-save 只读模式不迁移 schema）")
    required = {"id", "source_url", "event_key", "event_subject",
                "event_object", "event_action", "published_at", "title"}
    missing = required - cols
    if missing:
        conn.close()
        raise DBPrecheckError(
            f"hot_topics 缺少必要列 {sorted(missing)}（no-save 只读模式不迁移 schema）")
    return conn


def _match_is_trusted(match_method, confidence):
    """初始 DB 预匹配可信防线：仅 method 非空且非 unknown 且 confidence 有效正数才可信。

    与 _save_topics_structured 的 P0 守卫保持一致：不可信匹配一律计 likely_insert。
    """
    return (isinstance(match_method, str) and bool(match_method)
            and match_method != "unknown"
            and isinstance(confidence, (int, float)) and confidence > 0)


def _projected_insert_count(topics, db_path, enable_p2_gate, today, read_only=False):
    """估算当前生成池在 P2 + 去重 + 可信 DB 预匹配后的「预计可 INSERT」条数。

    用于 Pass 2 缓冲停止点判定（Section 4）：仅当 method 非空且非 unknown 且
    confidence>0 的既有匹配才记为 merge（不计入 INSERT）；其余一律计入 likely_insert。
    read_only=True 时以只读模式打开 DB（no-save），预检失败降级为全部计 INSERT。
    """
    if not topics:
        return 0
    pool = list(topics)
    if enable_p2_gate:
        pool, _ = apply_p2_quality_gate(pool, today)
    deduped, _ = deduplicate_topics(pool)
    if db_path is None:
        db_path = str(ROOT / "data" / "content_ops.db")
    try:
        if read_only:
            conn = open_readonly_db(db_path)
        else:
            conn = sqlite3.connect(db_path)
            ensure_dedup_schema(conn)
    except DBPrecheckError:
        # no-save 只读预检失败（DB 缺失/不兼容）：降级为全部计 INSERT（不再查 DB）
        return len(deduped)
    try:
        cnt = 0
        for t in deduped:
            existing = find_existing_event(conn, t)
            if existing:
                mm = existing.pop("_match_method", "unknown")
                cf = existing.pop("_confidence", 0.0)
                if _match_is_trusted(mm, cf):
                    continue  # 可信既有匹配 → 视为 merge，不计入 INSERT
            cnt += 1
    finally:
        conn.close()
    return cnt


def run_pipeline_target_aware(items, args, system_prompt, triage_call_fn=call_deepseek,
                              full_call_fn=call_deepseek, llm_raw_dir=None, eval_result_path=None,
                              db_path=None, target_new=None, strict_target=False,
                              enable_p2_gate=False, tracker=None, do_save=True,
                              search_meta=None):
    """P3 两阶段容量编排（仅 target_new 模式调用；默认模式走 run_pipeline_core）。

    Pass 1：全候选轻量 triage（覆盖全部 candidate_id）→ recover → P2 → P1.2 去重 →
            DB 预匹配（likely_insert/likely_merge/reject）。
    Pass 2：仅为 likely_insert 生成完整选题（分波次 + 1.20 缓冲）→ 再 P2+去重 →
            P3 质量护栏 → _save_topics_structured(target_new)（达 100 即停）。
    返回 dict（兼容 run_pipeline_core 返回结构 + p3_stats/shortfall_type）。
    """
    import math
    today = datetime.strptime(args.date, "%Y-%m-%d")
    date_str = args.date
    run_prefix = f"{date_str}_{args.shift}_{datetime.now().strftime('%H%M%S')}"
    if llm_raw_dir is None:
        llm_raw_dir = ROOT / "data" / "llm_raw"
    Path(llm_raw_dir).mkdir(parents=True, exist_ok=True)

    budget = compute_search_budget(target_new)
    cleaned = preprocess(items, today)
    candidates = [normalize_candidate(r) for r in cleaned]
    candidates = [c for c in candidates if c["title"]]
    search_unique = len(candidates)

    # ── target 模式：triage 前剔除 blocked host（仅 target_new 模式；默认流程不变）──
    # 复用 P2 blocked_primary host 判定（内容农场/下载站/镜像站），提前剔除 CSDN/下载站/镜像站，
    # 减少无谓的 LLM triage 调用。不删除所有 weak 源（weak 仍可等待可信旁证）。
    source_prefilter_reject = 0
    source_prefilter_domain_distribution = {}
    if target_new:
        _kept = []
        for c in candidates:
            _tier, _ = classify_source_tier(c.get("source"), c.get("url") or c.get("source_url"))
            if _tier == "blocked_primary":
                source_prefilter_reject += 1
                _h = _host_of_url(c.get("url") or c.get("source_url") or "") \
                    or (c.get("source") or "unknown")
                source_prefilter_domain_distribution[_h] = \
                    source_prefilter_domain_distribution.get(_h, 0) + 1
            else:
                _kept.append(c)
        candidates = _kept
    batches = distribute_balanced(candidates, args.batch_size)

    # ── Pass 1：轻量 triage ──
    triage_system = system_prompt + "\n\n" + TRIAGE_OUTPUT_CONTRACT
    triage_results = []
    if batches:
        workers = min(args.max_workers, len(batches))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {
                executor.submit(
                    evaluate_triage_batch, b, i, len(batches), triage_system,
                    triage_call_fn, date_str, llm_raw_dir, run_prefix,
                    P3_TRIAGE_MAX_TOKENS, tracker
                ): i
                for i, b in enumerate(batches)
            }
            for fut in as_completed(futures):
                try:
                    triage_results.append(fut.result(timeout=300))
                except Exception as e:
                    bi = futures[fut]
                    triage_results.append({
                        "batch_idx": bi, "ok": False, "candidate_count": len(batches[bi]),
                        "topics": [], "triage_error_ids": [], "attempts": [],
                        "error": f"线程异常: {e}",
                    })
    triage_results.sort(key=lambda r: r["batch_idx"])

    triage_input = sum(r["candidate_count"] for r in triage_results)
    triage_keep = 0
    triage_reject = 0
    triage_error = 0
    kept_topics = []
    for r in triage_results:
        for cand in r.get("topics", []):
            if cand.get("triage_error"):
                triage_error += 1
                continue
            if cand.get("triage_keep"):
                triage_keep += 1
                kept_topics.append(_p3_topic_from_candidate(cand))
            else:
                triage_reject += 1

    # Pass 1 后：recover_candidate_data（按 title/url 匹配原始候选，补全 source_url/event_date）
    if kept_topics:
        all_candidates = [c for b in batches for c in b]
        recover_candidate_data(kept_topics, all_candidates)

    # ── Pass 1 后：P2 来源/日期/原子性门禁 ──
    p2_keep = len(kept_topics)
    p2_reject = 0
    p2_summary = None
    if enable_p2_gate and kept_topics:
        kept_topics, p2_summary = apply_p2_quality_gate(kept_topics, today)
        p2_reject = p2_keep - len(kept_topics)  # Pass1 keep 中被 P2 拒绝数
        p2_keep = len(kept_topics)

    # ── P1.2 规范化事件去重 ──
    deduped, _merge_log = deduplicate_topics(kept_topics)
    event_dedup_merged = len(kept_topics) - len(deduped)

    # ── DB 预匹配：likely_insert / likely_merge / reject ──
    if db_path is None:
        db_path = str(ROOT / "data" / "content_ops.db")
    db_precheck_error = None
    likely_insert = []
    likely_merge = 0
    untrusted_precheck = 0
    try:
        if do_save:
            predb = sqlite3.connect(db_path)
            ensure_dedup_schema(predb)  # 入库模式：幂等迁移 schema
        else:
            # no-save（dry_run）：以只读模式打开真实 DB，绝不创建/写入/迁移 schema
            predb = open_readonly_db(db_path)
        for t in deduped:
            existing = find_existing_event(predb, t)
            if existing:
                mm = existing.pop("_match_method", "unknown")
                cf = existing.pop("_confidence", 0.0)
                if _match_is_trusted(mm, cf):
                    likely_merge += 1           # 可信既有匹配 → likely_merge
                else:
                    untrusted_precheck += 1      # 不可信匹配 → 仍计 likely_insert
                    likely_insert.append(t)
            else:
                likely_insert.append(t)
        predb.close()
    except DBPrecheckError as e:
        # DB 缺失或 schema 不兼容（no-save 不创建/迁移）：降级为全部计 INSERT，
        # 并记录明确错误（不得静默当作达标）。
        db_precheck_error = str(e)
        likely_insert = list(deduped)
        likely_merge = 0
        untrusted_precheck = 0
    projected_insert = len(likely_insert)
    projected_merge = likely_merge

    # ── Pass 2：完整选题生成（target 模式：覆盖全部候选，分波次 + 1.20 缓冲）──
    pass2_generated = 0
    pass2_simple_fallback = 0
    pass2_rejected = {"generation_reject": 0, "pass2_error": 0,
                      "p2_reject": 0, "event_dedup_merged": 0}
    full_topics = []
    waves = []
    # remaining_target：Pass 2 期间尚未入库，固定为 target_new（无已 INSERT 抵扣）
    remaining_target = target_new if target_new else (len(likely_insert) or 1)
    desired_pool = max(1, math.ceil(remaining_target * P3_BUFFER_RATIO))
    # Pass2 批次上限 5：避免单批过大触发旧 Top5 契约，并保证逐条候选可追踪
    pass2_batch_size = min(args.batch_size, 5)
    wave_batches = distribute_balanced(likely_insert, pass2_batch_size) if likely_insert else []
    stop_reason = "no_likely_insert"
    # P3.4.1 一：禁止使用跨批 int candidate_id 作为唯一键。
    # 使用稳定键 (wave_idx, local_candidate_id)；不同波次可各自含 #1 而不碰撞。
    _orig_by_stable_key = {}   # (wave_idx, local_cid_int) -> 原始候选（含 8 项不可变事实）
    for wi, wb in enumerate(wave_batches):
        resp = evaluate_batch(wb, wi, len(wave_batches), system_prompt, full_call_fn,
                              BATCH_MAX_TOKENS, date_str, llm_raw_dir, run_prefix,
                              tracker, target_mode=True)
        # 记录本波产出：已生成的条目进入生成池；显式拒绝 / 缺失错误分别计入统计，
        # 绝不静默丢弃 triage/P2 已通过的候选。
        wtopics = resp.get("topics", []) or []
        wrejects = resp.get("rejected", []) or []
        werrors = resp.get("pass2_error_ids", []) or []
        covered_ids = {_normalize_cid(t.get("candidate_id")) for t in wtopics
                       if isinstance(t, dict)}
        hard_rejects = [r for r in wrejects if isinstance(r, dict)
                        and _hard_pass2_reject(r.get("reason"))]
        fallback_ids = {_normalize_cid(r.get("candidate_id")) for r in wrejects
                        if isinstance(r, dict) and r not in hard_rejects}
        fallback_ids.update(_normalize_cid(cid) for cid in werrors)
        for nid in sorted(x for x in fallback_ids if x is not None):
            if nid in covered_ids or not (1 <= nid <= len(wb)):
                continue
            wtopics.append(_simple_pass2_topic(wb[nid - 1], nid))
            covered_ids.add(nid)
            pass2_simple_fallback += 1
        # 已由简版选题补回的 reject/error 不再计为淘汰。
        wrejects = hard_rejects
        werrors = []
        pass2_generated += len(wtopics)
        pass2_rejected["generation_reject"] += len(wrejects)
        pass2_rejected["pass2_error"] += len(werrors)
        recover_candidate_data(wtopics, wb)
        # P3.4 一：锁定候选事实身份 + 标记事实漂移
        # P3.4.1 一：使用稳定键 (wave_idx, local_cid) 防止跨批 #1 碰撞
        for i, c in enumerate(wb):
            nid = _normalize_cid("#%d" % (i + 1))
            if nid is not None:
                _orig_by_stable_key[(wi, nid)] = c
        for t in wtopics:
            nid = _normalize_cid(t.get("candidate_id"))
            # 标记波次索引供恢复阶段查找原始候选
            t["_wave_idx"] = wi
            orig = _orig_by_stable_key.get((wi, nid)) if nid is not None else None
            if orig is not None:
                # 强制回填 8 项不可变事实，禁止 LLM 覆盖来源/URL/日期/事件身份
                _lock_immutable_facts(t, orig)
            # 检测 Pass2 是否制造了原候选证据中没有的无证强结论/新事实
            drift, detail = (detect_factual_drift(orig, t)
                             if orig is not None else (False, None))
            t["_factual_drift"] = drift
            t["_drift_detail"] = detail
        full_topics.extend(wtopics)
        if not resp.get("ok") and not wtopics and not wrejects and not werrors:
            waves.append({"wave": wi + 1, "consumed": len(wb),
                          "produced": 0, "stop_reason": "gen_failed"})
        else:
            waves.append({"wave": wi + 1, "consumed": len(wb),
                          "produced": len(wtopics),
                          "rejected": len(wrejects), "pass2_error": len(werrors),
                          "stop_reason": "ok"})
        # ── 缓冲停止点（Section 4）──
        # 仅当 post-P2、post-dedup、预计可 INSERT 数量达到 ceil(remaining_target*1.20)
        # 才停止；不再基于原始 generated 计数（generated_so_far*1.2）提前停止。
        proj = _projected_insert_count(full_topics, db_path, enable_p2_gate, today,
                                       read_only=not do_save)
        if proj >= desired_pool:
            stop_reason = "buffer_reached"
            break
    if wave_batches and stop_reason == "no_likely_insert":
        stop_reason = "exhausted"

    # Pass 2 后再 P2 + 去重（规格要求：生成后再次执行 P2 和去重）
    gen_count = len(full_topics)
    recovery_log = []
    pass2_factual_drift_reject = 0
    pass2_conservative_recovered = 0
    pass2_conservative_recovery_failed = 0
    if enable_p2_gate and full_topics:
        gated, _ = apply_p2_quality_gate(full_topics, today)
        pass2_rejected["p2_reject"] = gen_count - len(gated)
        # P3.4 二：Pass2 失败保守恢复——仅对「因生成阶段新增无证强结论被第二遍 P2 拒绝」
        # 的候选，回退到原始候选标题/锁定事件事实做一次保守编辑恢复，并重新过 P2。
        # 来源/日期/原子性不合格仍拒绝；禁止用回退绕过 blocked/weak 无旁证/过期/拼盘。
        rejected = [t for t in full_topics
                    if t.get("_p2_gate", {}).get("decision") == "reject"]
        recovered_list = []
        for t in rejected:
            if not t.get("_factual_drift"):
                continue
            pass2_factual_drift_reject += 1
            # P3.4.1 一：使用稳定键 (wave_idx, local_cid) 查找原始候选
            nid = _normalize_cid(t.get("candidate_id"))
            wi = t.get("_wave_idx")
            stable_key = (wi, nid) if (wi is not None and nid is not None) else None
            orig = _orig_by_stable_key.get(stable_key) if stable_key else None
            rec = _conservative_recover_topic(t, orig, t.get("_drift_detail"))

            # P3.4.1 二：恢复后再次执行 detect_factual_drift，仍有漂移则恢复失败
            post_drift, post_detail = detect_factual_drift(orig, rec)
            if post_drift:
                pass2_conservative_recovery_failed += 1
                recovery_log.append({
                    "stable_batch_key": str(stable_key),
                    "candidate_id": t.get("candidate_id"),
                    "wave_idx": wi,
                    "original_facts": {f: (orig or {}).get(f) for f in _IMMUTABLE_FACT_FIELDS},
                    "original_title": (orig or {}).get("title"),
                    "pass2_title": t.get("title"),
                    "pass2_summary": t.get("summary"),
                    "drift_detail": t.get("_drift_detail"),
                    "post_recovery_drift": post_detail,
                    "p2_reject_reason": t.get("_p2_gate", {}).get("decision_reason"),
                    "recovery_result": "failed",
                    "failed_reason": "post-recovery drift: %s" % post_detail,
                })
                continue

            rkept, rsum = apply_p2_quality_gate([rec], today)
            if rkept:
                recovered_list.append(rkept[0])
                pass2_conservative_recovered += 1
                recovery_log.append({
                    "stable_batch_key": str(stable_key),
                    "candidate_id": t.get("candidate_id"),
                    "wave_idx": wi,
                    "original_facts": {f: (orig or {}).get(f) for f in _IMMUTABLE_FACT_FIELDS},
                    "original_title": (orig or {}).get("title"),
                    "pass2_title": t.get("title"),
                    "pass2_summary": t.get("summary"),
                    "drift_detail": t.get("_drift_detail"),
                    "p2_reject_reason": t.get("_p2_gate", {}).get("decision_reason"),
                    "recovery_result": "recovered",
                    "recovered_title": rkept[0].get("title"),
                })
            else:
                pass2_conservative_recovery_failed += 1
                recovery_log.append({
                    "stable_batch_key": str(stable_key),
                    "candidate_id": t.get("candidate_id"),
                    "wave_idx": wi,
                    "original_facts": {f: (orig or {}).get(f) for f in _IMMUTABLE_FACT_FIELDS},
                    "original_title": (orig or {}).get("title"),
                    "pass2_title": t.get("title"),
                    "pass2_summary": t.get("summary"),
                    "drift_detail": t.get("_drift_detail"),
                    "p2_reject_reason": t.get("_p2_gate", {}).get("decision_reason"),
                    "recovery_result": "failed",
                    "failed_reason": (rsum or {}).get("rejects", [{}])[0].get("decision_reason")
                    if rsum and (rsum.get("rejects") or [{}]) else None,
                })
        full_topics = gated + recovered_list
    pass2_deduped, _ = deduplicate_topics(full_topics)
    pass2_rejected["event_dedup_merged"] = len(full_topics) - len(pass2_deduped)

    # ── P3 质量护栏 ──
    selected, guard_stats = apply_p3_capacity_guard(pass2_deduped, target_new)

    # fetched_at
    if args.date != datetime.now().strftime("%Y-%m-%d"):
        fetched_at_iso = today.strftime("%Y-%m-%dT%H:%M:%S.000000")
    else:
        fetched_at_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%f")

    # ── 入库（target_new 只计 INSERT；达 100 即停）──
    actual_insert = 0
    actual_merge = 0
    save_struct = None
    final_topics = []
    target_reached = False
    if selected and do_save:
        save_struct = _save_topics_structured(selected, fetched_at_iso, today,
                                              db_path=db_path, target_new=target_new)
        actual_insert = save_struct["inserted"]
        actual_merge = save_struct["merged"]
        final_topics = save_struct["inserted_topics"]
        target_reached = save_struct["target_reached"]
        processed_topics_count = save_struct["processed"]
        remaining_unprocessed = save_struct["remaining_unprocessed"]
    else:
        processed_topics_count = len(selected)
        remaining_unprocessed = len(selected)
        target_reached = False

    candidate_pool_count = len(selected)
    completion_ratio = (actual_insert / target_new) if target_new else 0.0

    # search_meta 由 hot_topic_search（target 模式）写入搜索原始文件，结构为
    # {"target_new":..., "search_budget": {"budget_limit":..., "budget_used":..., "waves":...}}。
    # 必须从嵌套的 search_budget 读取；budget_used 取真实搜索去重后条数（如 301），
    # 不得用 preprocess 后的 search_unique（如 194）冒充。
    _sm = (search_meta or {}).get("search_budget", {}) or {}
    _soft_floor = p3_soft_floor(target_new)
    # 干跑容量状态：no-save 用 projected_insert_final 判定软下限；
    # 写库模式用 actual_insert 判定。quality_floor_met 只表达比例质量，不替代数量软下限。
    _pif = _projected_insert_count(
        selected, db_path, enable_p2_gate, today, read_only=not do_save)
    _soft_floor_met = (actual_insert if do_save else _pif) >= _soft_floor

    p3_stats = {
        "target_new": target_new,
        "soft_floor": _soft_floor,
        "soft_floor_met": _soft_floor_met,
        "search_unique": search_unique,
        "search_budget": {
            "budget_limit": _sm.get("budget_limit", budget),
            "budget_used": _sm.get("budget_used", search_unique),
            "waves": _sm.get("waves"),
        },
        "triage_input": triage_input,
        "triage_keep": triage_keep,
        "triage_reject": triage_reject,
        "triage_error": triage_error,
        "source_prefilter_reject": source_prefilter_reject,
        "source_prefilter_domain_distribution": source_prefilter_domain_distribution,
        "p2_keep": p2_keep,
        "p2_reject": p2_reject,
        "event_dedup_merged": event_dedup_merged,
        "projected_insert": projected_insert,
        "projected_merge": projected_merge,
        "untrusted_precheck": untrusted_precheck,
        "db_precheck_error": db_precheck_error,
        "projected_insert_final": _pif,
        "pass2_generated": pass2_generated,
        "pass2_simple_fallback": pass2_simple_fallback,
        "pass2_rejected": pass2_rejected,
        # P3.4 四：短缺分段归因（不再单一 search_shortfall，按主要瓶颈判定）
        # P3.4.1 三：各段互斥——predb_to_pass2 只统计未被 Pass2 处理的候选
        # （projected_insert - pass2_generated - generation_reject - pass2_error），最小 0。
        # pass2_generation_reject 单独统计 generation_reject + pass2_error。
        # 避免与 pass2_generation_reject 双计数。
        "search_to_triage": search_unique - triage_input,
        "triage_to_p2": triage_keep - p2_keep,
        "p2_to_predb": p2_keep - projected_insert,
        "predb_to_pass2": max(0, projected_insert - pass2_generated
                              - pass2_rejected["generation_reject"]
                              - pass2_rejected["pass2_error"]),
        "pass2_generation_reject": pass2_rejected["generation_reject"]
                                  + pass2_rejected["pass2_error"],
        "pass2_post_p2_reject": pass2_rejected["p2_reject"]
                                  - pass2_conservative_recovered,
        "pass2_factual_drift_reject": pass2_factual_drift_reject,
        "pass2_conservative_recovered": pass2_conservative_recovered,
        "pass2_conservative_recovery_failed": pass2_conservative_recovery_failed,
        "recovery_log": recovery_log,
        "final_projected_insert": _pif,
        "actual_insert": actual_insert,
        "actual_merge": actual_merge,
        "completion_ratio": round(completion_ratio, 4),
        "quality_floor_met": guard_stats["quality_floor_met"],
        "source_domain_distribution": guard_stats["source_domain_distribution"],
        "entity_distribution": guard_stats["entity_distribution"],
        "level_distribution": {"S": guard_stats["s_count"], "A": guard_stats["a_count"],
                               "B": guard_stats["b_count"]},
        "track_distribution": guard_stats["track_distribution"],
        "waves": waves,
        "stop_reason": stop_reason,
        "guard_dropped": guard_stats["dropped"],
    }
    shortfall_type = classify_shortfall(p3_stats)

    any_ok = any(r.get("ok") for r in triage_results)
    if triage_results and not any_ok:
        status = "all_failed"
    elif not selected and not kept_topics:
        status = "partial" if target_new else "no_topics"
    else:
        status = "success" if target_reached else "partial"

    _STATUS_TO_RUN = {
        "ok": "success", "success": "success", "partial": "partial",
        "no_topics": "no_topics", "all_failed": "failed",
        "db_precheck_error": "db_precheck_error",
    }
    run_status = _STATUS_TO_RUN.get(status, "partial")

    # ── 状态优先级：db_precheck_error > dry_run > 计算状态 ──
    if db_precheck_error:
        status = "db_precheck_error"
        run_status = "db_precheck_error"
    elif not do_save:
        status = "dry_run"
        run_status = "dry_run"

    archive = build_archive(args, batches, triage_results,
                            [r for r in triage_results if r.get("ok")],
                            [r for r in triage_results if not r.get("ok")],
                            len(kept_topics), len(deduped), event_dedup_merged,
                            len(selected), final_topics,
                            save_stats=save_struct, target_new=target_new,
                            strict_target=strict_target,
                            candidate_pool_count=candidate_pool_count,
                            processed_topics_count=processed_topics_count,
                            remaining_unprocessed=remaining_unprocessed,
                            target_reached=target_reached, run_status=run_status,
                            p2_summary=p2_summary, p3_stats=p3_stats,
                            shortfall_type=shortfall_type)
    if eval_result_path:
        Path(eval_result_path).write_text(
            json.dumps(archive, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "status": status,
        "db_precheck_error": db_precheck_error,
        "final_count": len(final_topics),
        "archive": archive,
        "save_stats": save_struct,
        "success_batches": sum(1 for r in triage_results if r.get("ok")),
        "failed_batches": sum(1 for r in triage_results if not r.get("ok")),
        "target_new": target_new,
        "target_reached": target_reached,
        "strict_target": strict_target,
        "shortfall": (target_new - actual_insert) if target_new else None,
        "candidate_pool_count": candidate_pool_count,
        "processed_topics_count": processed_topics_count,
        "remaining_unprocessed": remaining_unprocessed,
        "p3_stats": p3_stats,
        "shortfall_type": shortfall_type,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shift", choices=["morning", "evening"], default="morning")
    ap.add_argument("--date", default=datetime.now().strftime("%Y-%m-%d"))
    ap.add_argument("--batch-size", type=int, default=15, help="每批候选数（默认15）")
    ap.add_argument("--max-workers", type=int, default=5, help="并发 DeepSeek 调用数（默认5）")
    ap.add_argument("--input", default=None,
                    help="搜索结果 JSON 路径；- 表示从 stdin 读取。"
                         "默认读取 data/search_raw_{date}[_evening].json")
    ap.add_argument("--no-save", action="store_true", help="仅评分不入库（调试用）")
    ap.add_argument("--target-new", type=int, default=None, metavar="N",
                    help="定向新增：仅按实际 INSERT 计数，达到 N 条即停止（仅入库模式）")
    ap.add_argument("--strict-target", action="store_true",
                    help="严格定向新增：未达标 N 条则退出码 2（须与 --target-new 同时用）")
    ap.add_argument("--enable-p2-gate", action="store_true",
                    help="启用 P2 质量门禁（来源可信度/真实事件时间/单事件原子性/结论一致性/重复边界）；"
                         "默认关闭，离线验证/正式启用时再加")
    args = ap.parse_args()

    # ── 参数合法性校验 ──
    if args.batch_size < 1:
        print("[ERROR] --batch-size 必须 >= 1")
        sys.exit(1)
    if args.max_workers < 1:
        print("[ERROR] --max-workers 必须 >= 1")
        sys.exit(1)

    # ── target_new / strict_target 校验 ──
    target_new = args.target_new
    strict_target = args.strict_target
    if target_new is not None:
        # 拒绝 bool / 0 / 负数（argparse type=int 已拦住非整数，这里补语义校验）
        if isinstance(target_new, bool) or target_new < 1:
            print("[ERROR] --target-new 必须为正整数")
            sys.exit(1)
    if strict_target and target_new is None:
        print("[ERROR] --strict-target 必须与 --target-new 同时使用")
        sys.exit(1)
    if args.no_save and strict_target:
        print("[ERROR] --no-save 与 --strict-target 不能同时指定（无入库则无法判定达标）")
        sys.exit(1)

    today = datetime.strptime(args.date, "%Y-%m-%d")
    date_tag = args.date
    suffix = "_evening" if args.shift == "evening" else ""

    # ── 解析输入 ──
    if args.input == "-":
        print(f"=== 生成选题 (shift={args.shift}, date={args.date}, 从 stdin 读取) ===")
        raw = json.load(io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8"))
    elif args.input:
        raw_path = Path(args.input)
        if not raw_path.exists():
            print(f"[ERROR] 指定的搜索结果文件不存在: {raw_path}")
            sys.exit(1)
        print(f"=== 生成选题 (shift={args.shift}, date={args.date}, input={raw_path}) ===")
        with open(raw_path, encoding="utf-8") as _f:
            raw = json.load(_f)
    else:
        raw_path = ROOT / "data" / f"search_raw_{date_tag}{suffix}.json"
        if not raw_path.exists():
            print(f"[ERROR] 搜索结果文件不存在: {raw_path}")
            print("请先运行: python scripts/hot_topic_search.py --shift " + args.shift)
            sys.exit(1)
        print(f"=== 生成选题 (shift={args.shift}, date={args.date}) ===")
        print(f"读取: {raw_path}")
        with open(raw_path, encoding="utf-8") as _f:
            raw = json.load(_f)

    items = raw.get("raw_results", raw) if isinstance(raw, dict) else raw
    # search_meta：由 hot_topic_search（target 模式）写入搜索原始文件，含
    # budget_limit / budget_used / waves，供 P3 统计审计。
    search_meta = raw.get("search_meta") if isinstance(raw, dict) else None
    print(f"原始条目: {len(items)}")

    # ── 规则源：仍然只来自 prompts/evaluation.md ──
    eval_prompt, from_file = load_evaluation_prompt()
    system_prompt = eval_prompt + "\n\n" + OUTPUT_CONTRACT + "\n\n" + BATCH_OVERRIDE
    print(f"SYSTEM_PROMPT 来源: {'prompts/evaluation.md' if from_file else '内置FALLBACK（evaluation.md 读取失败）'}")

    eval_result_path = ROOT / "data" / f"eval_result_system_a_{date_tag}_{args.shift}.json"
    if target_new is not None:
        # P3 两阶段容量编排（triage 轻量预筛 + 完整生成 + 质量护栏）
        result = run_pipeline_target_aware(
            items, args, system_prompt,
            triage_call_fn=call_deepseek, full_call_fn=call_deepseek,
            eval_result_path=eval_result_path, db_path=None,
            target_new=target_new, strict_target=strict_target,
            enable_p2_gate=getattr(args, "enable_p2_gate", False),
            do_save=not args.no_save, search_meta=search_meta,
        )
    else:
        result = run_pipeline_core(
            items, args, system_prompt, call_fn=call_deepseek,
            eval_result_path=eval_result_path, do_save=not args.no_save,
            target_new=target_new, strict_target=strict_target,
        )

    # ── 合并日志 ──
    arch = result["archive"]
    cfg = arch["config"]
    summ = arch["summary"]
    print(f"\n--- 合并日志 ---")
    print(f"批次配置: batch_size={cfg['batch_size']} max_workers={cfg['max_workers']} "
          f"候选总数={cfg['total_candidates']} 批数={cfg['num_batches']}")
    for b in arch["batches"]:
        flag = "OK" if b["ok"] else f"FAIL({b['error']})"
        print(f"  批#{b['batch_idx']}: 候选{b['candidate_count']} -> 返回{b['returned_count']} [{flag}]")
    print(f"失败批次: {summ['failed_batches'] or '无'}")
    print(f"合并前数量: {summ['merge_before']} | 去重后: {summ['dedup_after']} | 最终: {summ['final_count']}")
    print(f"最终轨道分布: 轨道1={summ['track1_count']} 轨道2={summ['track2_count']}")

    if result["status"] == "all_failed":
        print(f"\n[ERROR] 所有批次均失败，未入库。原始响应见 data/llm_raw/")
        sys.exit(2)
    if result["status"] == "no_topics":
        print(f"\n[WARN] 无可用选题，未入库（成功批={result['success_batches']}）。")
        sys.exit(0)

    s = result["save_stats"]
    if s:
        # save_stats 可能是 5-tuple（默认模式）或 dict（target_new 模式）
        if isinstance(s, dict):
            inserted = s["inserted"]
            merged = s["merged"]
            skipped = s["skipped"]
            errors = s["errors"]
            filtered = s["filtered"]
            print(f"\n定向新增结果（target_new={result['target_new']}）：")
            print(f"  实际入库(INSERT) {inserted} 条 | 合并(MERGE) {merged} 条"
                  f" | 跳过重复 {skipped} 条 | 低分过滤 {filtered} 条 | 失败 {errors} 条")
            if result.get("target_new") is not None:
                reached = result.get("target_reached")
                shortfall = result.get("shortfall")
                print(f"  达标: {'是' if reached else '否'} | 缺口: {shortfall}")
                print(f"  候选池: {result.get('candidate_pool_count')} | 已处理: {result.get('processed_topics_count')}"
                      f" | 未处理余量: {result.get('remaining_unprocessed')}")
        else:
            print(f"\n完成：新入库 {s[0]} 条"
                  f"{f' | 合并 {s[1]} 条' if s[1] else ''}"
                  f" | 跳过重复 {s[2]} 条 | 低分过滤 {s[4]} 条 | 失败 {s[3]} 条")
    print(f"今日累计: {count_today(date_tag)} 条")
    print(f"结果留档: {eval_result_path}")

    # ── 退出码：定向新增严格模式未达标 → 2 ──
    if result.get("target_new") is not None and result.get("strict_target") \
            and not result.get("target_reached"):
        print(f"\n[STRICT] 定向新增未达标（目标 {result['target_new']} 条，实际 {result['save_stats']['inserted'] if isinstance(result['save_stats'], dict) else 0} 条）")
        sys.exit(2)


if __name__ == "__main__":
    main()
