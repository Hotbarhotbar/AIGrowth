#!/usr/bin/env python3
"""
topic_dedup.py — 事件级去重共享模块
====================================
System A (generate_topics.py) 和 System B (save_topics.py / run_full_pipeline.py)
共用此模块进行事件级去重，不再各自维护去重逻辑。

核心思路:
  1. 提取事件指纹 (actor + object + action + delta + date_window)
  2. 生成 event_key 用于匹配
  3. 标题相似度作为辅助信号
  4. 同一事件合并，不新增独立记录

不写死具体新闻规则。所有事件抽象字段通用。
"""

import re
import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

# ── 路径 ─────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "content_ops.db"

# ── 事件阶段枚举 ─────────────────────────────────────────
EVENT_STAGES = [
    "initial_test",           # 内测/灰度
    "regional_expansion",     # 区域扩展
    "self_service_launch",    # 自助/正式上线
    "feature_update",         # 功能更新/新增
    "official_doc_update",    # 帮助文档/FAQ更新
    "policy_update",          # 政策/法规更新
    "financing",              # 融资
    "partnership",            # 合作/招标
    "research_release",       # 研报/白皮书发布
    "unknown",
]

# ── 事件动作动词库（用于从标题/摘要抽取 action）─────────
_ACTION_PATTERNS = [
    (re.compile(r'(发布|上线|推出|公开|开源|开放|启动|开启|上线|面世)'), 'launch'),
    (re.compile(r'(更新|升级|新增|增加|加入|添加|优化)'), 'update'),
    (re.compile(r'(收购|并购|合并|入股)'), 'acquisition'),
    (re.compile(r'(融资|获投|完成[^，。，,.\n:：;；]{0,30}?轮|种子轮|A轮|B轮|C轮)'), 'financing'),
    (re.compile(r'(被罚|处罚|罚款|整治|约谈|调查|起诉|诉讼)'), 'penalty'),
    (re.compile(r'(下线|关闭|停止|禁用|封禁|限制|禁止)'), 'restrict'),
    (re.compile(r'(合作|联手|携手|达成|签约|招标|中标)'), 'partnership'),
    (re.compile(r'(发布[^，。，,.\n:：;；]{0,30}?(报告|白皮书|研报|指数))'), 'research_release'),
    (re.compile(r'(测试|内测|灰度|beta|Beta)'), 'test'),
    (re.compile(r'(宣布|声称|表示|透露|报道|独家)'), 'announce'),
    (re.compile(r'(自研|研发|开发|打造|构建|建设)'), 'develop'),
    (re.compile(r'(投资|注资)'), 'invest'),
]

# ── 已知实体归一化表（通用，不写死具体新闻）─────────────
# 将常见变体统一为 canonical 名称
_ENTITY_NORMALIZE = {
    # 公司/组织
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "deepseek": "DeepSeek",
    "deep seek": "DeepSeek",
    "深度求索": "DeepSeek",
    "google": "Google",
    "microsoft": "Microsoft",
    "微软": "Microsoft",
    "meta": "Meta",
    "字节跳动": "字节跳动",
    "字节": "字节跳动",
    "bytedance": "字节跳动",
    "腾讯": "腾讯",
    "tencent": "腾讯",
    "阿里巴巴": "阿里巴巴",
    "阿里": "阿里巴巴",
    "alibaba": "阿里巴巴",
    "百度": "百度",
    "baidu": "百度",
    "华为": "华为",
    "huawei": "华为",
    "美团": "美团",
    "meituan": "美团",
    "京东": "京东",
    "jd": "京东",
    "苏宁": "苏宁",
    "suning": "苏宁",
    "支付宝": "支付宝",
    "alipay": "支付宝",
    "小米": "小米",
    "xiaomi": "小米",
    "英伟达": "NVIDIA",
    "nvidia": "NVIDIA",
    # 产品
    "chatgpt": "ChatGPT",
    "gpt-5": "GPT-5.6",
    "gpt5": "GPT-5.6",
    "claude": "Claude",
    "gemini": "Gemini",
    "豆包": "豆包",
    "doubao": "豆包",
    "元宝": "元宝",
    "yuanbao": "元宝",
    "文心一言": "文心一言",
    "千问": "千问",
    "通义": "千问",
    "qwen": "千问",
    "混元": "混元",
    "hunyuan": "混元",
    "kimi": "Kimi",
    "盘古": "盘古",
    "阿宝": "阿宝",
}


def normalize_text(text: str) -> str:
    """归一化文本：去空白、统一大小写、去标点符号噪音。"""
    if not text:
        return ""
    text = text.strip()
    text = re.sub(r'\s+', ' ', text)
    text = text.lower()
    # 去掉常见噪音字符
    text = re.sub(r'[「」『』“”‘’【】《》（）\(\)\[\]]', '', text)
    return text


def title_similarity(a: str, b: str) -> float:
    """基于 2-char shingle 的 Jaccard 相似度。"""
    if not a or not b:
        return 0.0

    def shingles(s):
        return set(s[i:i + 2] for i in range(len(s) - 1))

    sa, sb = shingles(a), shingles(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _extract_action(text: str) -> tuple[str, str]:
    """从标题/摘要文本中抽取事件动作。
    Returns (action_label, matched_text)"""
    text_lower = text.lower()
    for pattern, label in _ACTION_PATTERNS:
        m = pattern.search(text_lower)
        if m:
            return label, m.group(0)
    return "unknown", ""


# 这些实体是产品名，不应被提取为 actor（应由其所属公司作为 actor）
_OBJECT_ONLY_ENTITIES = {
    "chatgpt", "gpt-5", "gpt", "claude", "gemini", "copilot",
    "豆包", "元宝", "文心一言", "千问", "混元", "kimi",
    "盘古", "阿宝", "perplexity",
    "ai芯片", "智能体", "agent", "ai搜索",
    "广告", "ads", "开放平台",
}

# ── 泛对象/泛动作：这些不能单独构成强 event_key ──
# 必须搭配具体 event_delta 或高 title_similarity 才能合并
_GENERIC_OBJECTS = {
    "ai搜索", "chatgpt", "广告", "广告系统", "广告平台",
    "大模型", "智能体", "agent", "开放平台",
    "行业报告", "白皮书", "基准报告", "研报",
    "geo", "浏览器", "搜索引擎", "ai手机",
}

_GENERIC_ACTIONS = {
    "launch", "update", "announce", "unknown",
}

# ── 噪声关键词：太泛，不计入关键词重叠统计 ──
# 这些词在几乎所有 GEO/AI 选题中都会出现，不能作为"同一事件"的证据
_NOISE_KEYWORDS = {
    "ai", "geo", "大模型", "ai搜索", "openai", "chatgpt",
    "广告", "品牌", "优化", "搜索", "营销", "合规",
    "效果归因", "可见度", "监测", "报告", "行业",
    "generative engine", "brand visibility",
    "ai search", "marketing",
}


# ════════════════════════════════════════════════════════════
# P1: 规范化事件指纹（比较用，不污染原始 event_* 审计字段）
# ════════════════════════════════════════════════════════════
# 主体别名表（精确、可审计）：变体 → canonical 实体。
# 仅收录「同一法律/商业主体或其核心 AI 子品牌」的稳定映射；
# 不做模糊泛化，避免把不同公司/不同产品误并。
_SUBJECT_ALIASES = {
    # 公司 ↔ 其核心 AI 产品/子品牌（同一新闻的不同写法）
    "可灵ai": "快手",
    "kling": "快手",
    "keling": "快手",
    "可灵": "快手",
    "元宝": "腾讯",
    "yuanbao": "腾讯",
    "阿宝": "支付宝",
    "豆包": "字节跳动",
    "doubao": "字节跳动",
    "通义": "阿里巴巴",
    "qwen": "阿里巴巴",
    "千问": "阿里巴巴",
    "混元": "腾讯",
    "hunyuan": "腾讯",
    "kimi": "月之暗面",
    "moonshot": "月之暗面",
    "kimi k2.6": "月之暗面",
    "spacexai": "xAI",
    # 同一公司不同叫法
    "中兴通讯": "中兴",
    "zte": "中兴",
    "蚂蚁集团": "蚂蚁集团",   # 与支付宝同主体家族，靠共享主体信号合并
    "蚂蚁": "蚂蚁集团",
}

# 客体保守归一化表（稳定同义，绝不泛化型号/产品线）
_OBJECT_NORMALIZE = {
    "ai chip": "ai芯片",
    "aichip": "ai芯片",
    "ai芯片": "ai芯片",
    "自研芯片": "ai芯片",
    "ai agent": "ai智能体",
    "ai智能体": "ai智能体",
    "ai智能体手机": "ai智能体手机",
    "ai 智能体手机": "ai智能体手机",
    "ai手机": "ai智能体手机",
    "ai 手机": "ai智能体手机",
    "ai开放平台（阿宝）": "ai开放平台",
    "ai开放平台(阿宝)": "ai开放平台",
    "ai开放平台": "ai开放平台",
    "开放平台": "开放平台",
}

# 合作转发布的明确语义信号（标题/摘要/Delta 含其一 → 主事件规范为 launch）
_LAUNCH_HINTS = ["联合发布", "将发布", "发布", "上线", "开售", "推出", "正式发布",
                "全球首发", "首发", "官宣发布", "重磅发布"]

# 动作互斥（不同生命周期事件，绝不自动合并）
_INCOMPATIBLE_ACTIONS = {
    ("launch", "restrict"), ("launch", "penalty"),
    ("update", "restrict"), ("update", "penalty"),
    ("launch", "financing"), ("launch", "估值"),
    ("restrict", "partnership"), ("financing", "估值"),
    ("penalty", "partnership"), ("penalty", "financing"),
}


def _parse_subjects(raw: str) -> set:
    """将主体字段解析为规范化实体集合。

    - 复合主体（'阶跃星辰、中兴通讯' / '蚂蚁集团/支付宝'）拆分为多实体
    - 每个实体经 _SUBJECT_ALIASES 精确映射为 canonical
    - 空输入返回空集合
    """
    if not raw:
        return set()
    parts = re.split(r'[、，,;；/与及和]+', raw)
    subs = set()
    for p in parts:
        p = p.strip()
        if not p:
            continue
        key = normalize_text(p)
        c = _SUBJECT_ALIASES.get(key, p)
        if c:
            subs.add(c)
    return subs


def _normalize_object(raw: str) -> str:
    """客体保守归一化：去括号注释 + 大小写/空白 + 稳定同义映射。

    不泛化型号/产品线：'AI Chip'→'ai芯片'、'AI开放平台（阿宝）'→'ai开放平台'、
    'AI手机'→'ai智能体手机'，但 'GPT-5' 与 'GPT-4' 仍是不同客体。
    """
    if not raw:
        return ""
    # 先去括号注释（如 '（阿宝）'），避免注释污染匹配
    o = re.sub(r'[（(][^）)]*[)）]', '', raw).strip()
    ol = normalize_text(o)
    if ol in _OBJECT_NORMALIZE:
        return _OBJECT_NORMALIZE[ol]
    if "ai chip" in ol or "aichip" in ol:
        return "ai芯片"
    if "智能体手机" in ol or "ai手机" in ol or "ai 手机" in ol:
        return "ai智能体手机"
    if "ai agent" in ol or "ai智能体" in ol:
        return "ai智能体"
    if "开放平台" in ol:
        return "ai开放平台" if "ai" in ol else "开放平台"
    return ol


def _normalize_action(action: str, text: str) -> tuple:
    """动作规范化：主事件 + 关系属性。

    - partnership 且文本含发布语义（联合发布/将发布/上线/开售…）→
      主事件规范为 launch，合作仅作附属关系（relation='partnership'）
    - 纯合作/签约/渠道合作（无发布语义）→ 保持 partnership，不与发布自动合并
    - 其他动作原样保留（可能是 LLM 误标，合并判定交由规范化客体+共享主体+标题证据）
    """
    if action == "partnership":
        if any(h in text for h in _LAUNCH_HINTS):
            return "launch", "partnership"
        return "partnership", ""
    return action, ""


def normalize_event_fingerprint(topic: dict) -> dict:
    """比较用规范化事件指纹（不修改原始 event_*）。

    原始 event_* 继续作为审计证据存库；本函数仅在匹配时计算：
      - subjects: 规范化实体集合（复合主体已拆分+别名映射）
      - object: 保守归一化客体
      - action: 主事件（partnership 转 launch 当含发布语义）
      - relation: 合作关系标记
      - event_date / delta / title / summary: 用于证据判定
    """
    fp = extract_event_fingerprint(topic)
    text = " ".join([
        topic.get("title") or "",
        topic.get("summary") or "",
        fp.get("event_delta") or "",
    ])
    subjects = _parse_subjects(fp["event_subject"])
    obj = _normalize_object(fp["event_object"])
    action, relation = _normalize_action(fp["event_action"], text)
    return {
        "subjects": subjects,
        "object": obj,
        "action": action,
        "relation": relation,
        "event_date": fp["event_date"],
        "delta": normalize_text(fp["event_delta"]),
        "title": topic.get("title") or "",
        "summary": topic.get("summary") or "",
    }


def _keyword_overlap(a: dict, b: dict) -> int:
    """关键词重叠数（排除噪声词）。"""
    def _parse(kw_val):
        if not kw_val:
            return set()
        if isinstance(kw_val, str):
            try:
                return set(json.loads(kw_val))
            except (json.JSONDecodeError, TypeError):
                return set()
        if isinstance(kw_val, list):
            return set(kw_val)
        return set()
    k1 = {kw for kw in _parse(a.get("keywords")) if kw and kw.lower() not in _NOISE_KEYWORDS}
    k2 = {kw for kw in _parse(b.get("keywords")) if kw and kw.lower() not in _NOISE_KEYWORDS}
    return len(k1 & k2) if k1 and k2 else 0


def _delta_overlap(d1: str, d2: str) -> bool:
    """Delta 文本是否指向同一变化点（中文 2-char shingles Jaccard，抗英文/数字噪声）。

    title_similarity 对「中文+英文/数字」文本的 2-char shingles 极不稳定，
    但同一事件的 Delta 往往共享中文关键片段（如「完成…融资」「自研AI芯片」）。
    仅取 CJK 连续段做 2-char shingles，>0.15 视为指向同一变化点。
    """
    if not d1 or not d2:
        return False

    def _cn2(s):
        shingles = set()
        for run in re.findall(r'[一-鿿]+', s):
            for i in range(len(run) - 1):
                shingles.add(run[i:i + 2])
        return shingles

    p1, p2 = _cn2(d1), _cn2(d2)
    if not p1 or not p2:
        return False
    return len(p1 & p2) / len(p1 | p2) > 0.15


def _has_explicit_event(t: dict) -> bool:
    """是否有完整的显式 LLM event_structure（主体+客体+动作三者均明确）。

    P1.2 收紧：仅当 subject / object / action 三者均非空才视为显式，
    避免部分缺失的 event_structure 触发语义归并（从而误并不同事件）。
    DB 行若已回填三者也视为显式（与 LLM 显式同源）。
    """
    return bool((t.get("event_subject") or "").strip()
                and (t.get("event_object") or "").strip()
                and (t.get("event_action") or "").strip())


def normalized_events_mergeable(existing: dict, incoming: dict) -> tuple:
    """判定两条 topic 是否为「同一事件」（规范化指纹，P1 合并核心）。

    Returns: (mergeable, reason, confidence)

    自动合并须同时满足（保守）：
      1. 规范化客体一致（不同型号/产品线绝不合并）
      2. 共享核心主体（仅共享主体不够，还需客体+证据）
      3. 同一事件日期或 ≤3 天
      4. 具备发布语义 或 足够标题/Delta/关键词证据
    且不得触犯：动作互斥、产品发布 vs 纯合作。
    不满足时返回 False（保留为不同事件，不静默丢弃）。
    """
    # P1.1: 仅当双方均有显式 event_* 才允许规范化语义归并；
    # 否则（regex 回退 / 无 event_* 旧记录）不自动合并，回退到上游判定。
    if not (_has_explicit_event(existing) and _has_explicit_event(incoming)):
        return False, "双方缺乏显式 event_*（不自动规范化合并）", 0.0

    n_e = normalize_event_fingerprint(existing)
    n_i = normalize_event_fingerprint(incoming)
    subj_e, subj_i = n_e["subjects"], n_i["subjects"]
    obj_e, obj_i = n_e["object"], n_i["object"]
    act_e, act_i = n_e["action"], n_i["action"]

    # 1) 不同规范客体 → 绝不合并（不同产品/型号）
    if obj_e and obj_i and obj_e != obj_i:
        return False, f"规范客体不同:{obj_e}≠{obj_i}", 0.0
    if not obj_e or not obj_i:
        return False, "规范客体缺失(不自动合并)", 0.0

    # 2) 无共享核心主体 → 不合并（共享主体仅为候选信号）
    if subj_e and subj_i and not (subj_e & subj_i):
        return False, f"无共享核心主体:{sorted(subj_e)}vs{sorted(subj_i)}", 0.0
    if not subj_e or not subj_i:
        return False, "主体缺失", 0.0

    # 3) 日期窗口 ≤3 天
    date_ok = True
    if n_e["event_date"] and n_i["event_date"]:
        try:
            d1 = date.fromisoformat(n_e["event_date"][:10])
            d2 = date.fromisoformat(n_i["event_date"][:10])
            if abs((d1 - d2).days) > 3:
                date_ok = False
        except (ValueError, TypeError):
            pass
    if not date_ok:
        return False, "事件日期超3天窗口", 0.0

    # 4a) 动作互斥（不同生命周期事件）
    if (act_e, act_i) in _INCOMPATIBLE_ACTIONS or (act_i, act_e) in _INCOMPATIBLE_ACTIONS:
        return False, f"动作互斥:{act_e}vs{act_i}", 0.3

    # 4b) 产品发布 vs 纯合作（无发布语义的合作不自动合并）
    if {act_e, act_i} == {"launch", "partnership"}:
        return False, "产品发布(launch) vs 纯合作(partnership)不自动合并", 0.3

    # 4c) 需要发布语义或标题/Delta/关键词证据
    sim = title_similarity(n_e["title"], n_i["title"])
    has_launch = (act_e == "launch" or act_i == "launch")
    same_action = (act_e == act_i)
    delta_overlap = _delta_overlap(n_e["delta"], n_i["delta"])
    kw = _keyword_overlap(existing, incoming)
    has_evidence = (
        has_launch
        or sim >= 0.45
        or delta_overlap
        or (same_action and kw >= 2 and (delta_overlap or sim >= 0.25))
        or (kw >= 3)
    )
    if not has_evidence:
        return False, f"证据不足(sim={sim:.2f},kw={kw},launch={has_launch},delta={delta_overlap})", 0.45

    conf = 0.88 if (has_launch and sim >= 0.45) else (0.82 if sim >= 0.55 else 0.78)
    return True, f"规范客体一致+共享主体+日期≤3天+证据(sim={sim:.2f},kw={kw})", conf


def _flatten_event(t: dict) -> dict:
    """将 topic 扁平化为匹配层可用 dict（event_structure 提升到顶层）。

    不修改原始 t，返回新 dict；保留所有原始字段，仅把 event_structure
    中的显式 event_* 提升到顶层供规范化指纹使用。
    """
    ev = t.get("event_structure") or {}
    if not isinstance(ev, dict):
        ev = {}
    out = dict(t)
    out["event_subject"] = (t.get("event_subject") or ev.get("event_subject") or "").strip()
    out["event_object"] = (t.get("event_object") or ev.get("event_object") or "").strip()
    out["event_action"] = (t.get("event_action") or ev.get("event_action") or "").strip()
    out["event_delta"] = (t.get("event_delta") or ev.get("event_delta") or "").strip()
    out["event_stage"] = (t.get("event_stage") or ev.get("event_stage") or "").strip()
    out["canonical_title"] = (t.get("canonical_title") or ev.get("canonical_title") or "").strip()
    return out


def deduplicate_topics(topics: list) -> tuple:
    """同批（内存）去重：将同一事件的多个 LLM 变体合并为一个。

    仅当 normalized_events_mergeable 判定为同一事件时合并；合并用
    merge_topic_fields（保留原审计字段、仅聚合来源链接）。原始 topic
    中的 event_structure 不被改写，仅用于匹配。

    Returns: (deduped_list, merge_log)
      - deduped_list: 合并后的 topic 列表（顺序保持，合并项取更完整/更高热）
      - merge_log: [{"action","into","title","reason","conf"}, ...]
    """
    flat = [_flatten_event(t) for t in topics]
    deduped = []
    merge_log = []
    for t in flat:
        merged_idx = None
        for i, existing in enumerate(deduped):
            ok, reason, conf = normalized_events_mergeable(existing, t)
            if ok:
                deduped[i] = merge_topic_fields(existing, t, "norm_event", conf)
                merged_idx = i
                merge_log.append({
                    "action": "merged",
                    "into": existing.get("title"),
                    "title": t.get("title"),
                    "reason": reason,
                    "conf": conf,
                })
                break
        if merged_idx is None:
            deduped.append(t)
    return deduped, merge_log


def _extract_actor(text: str, source: str = "") -> str:
    """从文本中抽取主体（公司/组织）。

    优先匹配公司/组织名，排除纯产品名。
    如果文本同时包含公司和产品，返回公司。
    """
    text_lower = text.lower()
    source_lower = source.lower()

    # 筛选出组织名（排除 _OBJECT_ONLY_ENTITIES）
    org_entities = {
        k: v for k, v in _ENTITY_NORMALIZE.items()
        if v.lower() not in _OBJECT_ONLY_ENTITIES
    }

    # 按 key 长度降序匹配（优先匹配长名称）
    sorted_entities = sorted(org_entities.keys(), key=len, reverse=True)
    for entity in sorted_entities:
        if entity in text_lower or entity in source_lower:
            return _ENTITY_NORMALIZE[entity]
    return ""


def _extract_object(text: str) -> str:
    """从文本中抽取事件客体（产品/对象）。
    启发式：在动作词附近的名词短语。"""
    # 先尝试用归一化表中的产品名匹配
    product_keys = [
        "chatgpt", "gpt-5", "gpt", "claude", "gemini", "copilot",
        "豆包", "元宝", "文心一言", "千问", "混元", "kimi",
        "盘古", "阿宝", "deepseek", "perplexity",
        "自研芯片", "ai芯片", "智能体", "agent", "ai搜索",
        "广告系统", "广告平台", "广告", "ads", "开放平台",
        "深度阅读", "图表生成", "图片生成", "brainstorm",
        "白皮书", "行业报告", "基准报告",
    ]
    text_lower = text.lower()
    for pk in sorted(product_keys, key=len, reverse=True):
        if pk in text_lower:
            return _ENTITY_NORMALIZE.get(pk, pk)
    return ""


def extract_event_fingerprint(topic: dict) -> dict:
    """从一条 topic 中提取事件指纹字段。

    所有字段通用，不写死具体新闻：
      - event_subject / actor: 谁
      - event_object: 对什么产品/对象
      - event_action: 做了什么
      - event_delta: 新增/变化点
      - event_stage: 生命周期阶段
      - event_date: 事件日期
    """
    # 显式 event_* 字段（由 LLM event_structure 提供，最可靠）优先；
    # 仅当显式字段缺失时才回退正则抽取。这是修复"指纹被正则误抽"的根本手段：
    # 例如标题里出现"超越 GPT-5"不应把 event_object 误抽成 GPT-5.x。
    explicit_subject = topic.get("event_subject") or ""
    explicit_object = topic.get("event_object") or ""
    explicit_action = topic.get("event_action") or ""
    explicit_delta = topic.get("event_delta") or ""
    explicit_stage = topic.get("event_stage") or ""

    title = topic.get("title") or ""
    summary = topic.get("summary") or ""
    topic_reason = topic.get("topic_reason") or ""
    source = topic.get("source") or ""
    keywords = topic.get("keywords") or []

    # 合并所有文本用于抽取
    full_text = " ".join([
        title, summary, topic_reason,
        " ".join(keywords) if isinstance(keywords, list) else str(keywords),
    ])

    # 1) Actor
    if explicit_subject:
        actor = explicit_subject
    else:
        actor = _extract_actor(title + " " + source, source)
        if not actor:
            actor = _extract_actor(summary, source)

    # 2) Action
    if explicit_action:
        action_label = explicit_action
    else:
        action_label, _ = _extract_action(full_text)

    # 3) Object
    if explicit_object:
        obj = explicit_object
    else:
        obj = _extract_object(full_text)

    # 4) Delta (变化点——从标题中提取核心新增/变化)
    if explicit_delta:
        delta = explicit_delta[:100]
    else:
        delta = ""
        if action_label in ("update", "launch", "develop"):
            # 尝试从标题中提取"了什么"的部分
            delta_patterns = [
                re.compile(r'(?:新增|上线|推出|发布|增加|加入|支持)([^，。,\.]{4,30})'),
                re.compile(r'([^，。,\.]{4,30})(?:功能|能力|模式|系统|平台)'),
            ]
            for pat in delta_patterns:
                m = pat.search(title)
                if m:
                    delta = m.group(1).strip()
                    break
            if not delta and summary:
                delta = summary[:80]

    # 5) Stage (推断)
    if explicit_stage:
        stage = explicit_stage
    else:
        stage = _infer_stage(title, summary, action_label)

    # 6) Event date
    event_date = topic.get("event_date") or topic.get("published_at") or ""

    return {
        "event_subject": actor,
        "event_object": obj,
        "event_action": action_label,
        "event_delta": delta[:100] if delta else "",
        "event_stage": stage,
        "event_date": event_date[:10] if event_date else "",
    }


def _infer_stage(title: str, summary: str, action_label: str) -> str:
    """从标题/摘要推断事件阶段。"""
    text = (title + " " + summary).lower()

    stage_signals = [
        (["内测", "灰度", "beta", "测试版", "试用"], "initial_test"),
        (["正式上线", "全面开放", "正式发布", "公测", "ga版"], "self_service_launch"),
        (["新增功能", "功能更新", "升级", "新能力", "新增[^，。，,.\n:：;；]{0,30}?功能"], "feature_update"),
        (["帮助中心", "faq", "文档", "官方文档"], "official_doc_update"),
        (["区域", "扩展", "海外", "国际市场", "进入[^，。，,.\n:：;；]{0,30}?市场"], "regional_expansion"),
        (["融资", "种子轮", "a轮", "b轮", "c轮", "估值", "投资"], "financing"),
        (["合作", "联手", "携手", "签约", "招标", "中标"], "partnership"),
        (["政策", "新规", "法规", "管理办法", "通知", "公告", "处罚", "被罚"], "policy_update"),
        (["白皮书", "报告", "研报", "指数", "趋势"], "research_release"),
        (["下线", "关闭", "停止", "禁用", "封禁", "限制"], "restrict"),
    ]

    for signals, stage in stage_signals:
        for sig in signals:
            if re.search(sig, text):
                return stage

    # Fallback: use action to infer
    action_to_stage = {
        "launch": "self_service_launch",
        "update": "feature_update",
        "test": "initial_test",
        "financing": "financing",
        "partnership": "partnership",
        "penalty": "policy_update",
        "restrict": "policy_update",
        "research_release": "research_release",
        "develop": "feature_update",
    }
    return action_to_stage.get(action_label, "unknown")


def build_event_key(topic: dict, date_window: int = 3) -> str:
    """生成 event_key，用于跨记录匹配。

    格式: actor|object|action|date_window

    保守策略：泛对象 + 泛动作 + 无具体 delta → 不生成 key，返回 ""。
    key 必须至少有 2 个非日期部件才有意义。

    date_window: 日期允许 ±N 天窗口内合并。0=精确日匹配。
    """
    fp = extract_event_fingerprint(topic)

    actor = normalize_text(fp["event_subject"])
    obj = normalize_text(fp["event_object"])
    action = fp["event_action"]
    delta = normalize_text(fp["event_delta"])[:60] if fp["event_delta"] else ""

    # ── 硬约束：必须至少有 actor ──
    if not actor:
        return ""

    # ── 泛对象保护 ──
    obj_is_generic = obj in _GENERIC_OBJECTS
    action_is_generic = action in _GENERIC_ACTIONS

    # 泛对象 + 泛动作 + 无具体 delta → 太模糊，不生成 key
    if obj_is_generic and action_is_generic and not delta:
        return ""

    # ── 日期窗口 ──
    date_part = ""
    event_date = fp["event_date"]
    if event_date:
        try:
            d = date.fromisoformat(event_date[:10])
            if date_window > 0:
                day_of_epoch = d.toordinal()
                window_start = (day_of_epoch // date_window) * date_window
                d_rounded = date.fromordinal(window_start)
                date_part = d_rounded.isoformat()
            else:
                date_part = d.isoformat()
        except (ValueError, TypeError):
            pass

    # ── 构建 key ──
    key_parts = [actor]

    # 泛对象只在搭配具体 action（非 launch/update）或具体 delta 时才加入
    if obj:
        if not obj_is_generic:
            key_parts.append(obj)
        elif not action_is_generic:
            key_parts.append(obj)  # 对象泛但动作具体 (如 penalty/restrict/partnership)
        elif delta:
            key_parts.append(obj)  # 对象泛但有具体 delta

    # action: 只加入具体的（非 unknown/announce）
    if action and action not in ("unknown", "announce"):
        key_parts.append(action)

    # delta: 当 action 是泛动作时，delta 补充特异性
    if delta and action_is_generic and action not in ("unknown",):
        delta_key = delta[:30]
        if delta_key:
            key_parts.append(delta_key)

    if date_part:
        key_parts.append(date_part)

    key = "|".join(p for p in key_parts if p)

    # ── 最终保守检查：至少 2 个非日期部件 ──
    non_date_parts = [p for p in key_parts if p != date_part]
    if len(non_date_parts) < 2:
        return ""

    return key


def find_existing_event(conn: sqlite3.Connection, topic: dict) -> Optional[dict]:
    """在数据库中查找与 topic 匹配的已存在事件。

    匹配策略（由严格到宽松）:
      1. event_key 精确匹配 (最高置信度)
      2. actor + object + action 匹配 + 日期在窗口内
      3. 标题相似度 > 0.65 + actor 相同
      4. source_url 精确匹配 (已有逻辑)

    Returns: 匹配到的已有记录 dict，或 None
    """
    title = topic.get("title", "")
    source_url = topic.get("source_url", "")

    # 0) URL 精确匹配（快速路径）
    if source_url:
        cur = conn.execute(
            "SELECT * FROM hot_topics WHERE source_url = ? LIMIT 1",
            (source_url,),
        )
        row = cur.fetchone()
        if row:
            result = _row_to_dict(cur, row)
            result["_match_method"] = "source_url_exact"
            result["_confidence"] = 1.0
            return result

    # 生成 event_key（含3天日期窗口）
    event_key = build_event_key(topic, date_window=3)
    fp = extract_event_fingerprint(topic)

    # ── 从 fp 中提取匹配所需字段（必须在任何使用之前赋值）──
    actor = fp.get("event_subject") or ""
    obj = fp.get("event_object") or ""
    action = fp.get("event_action") or ""
    event_date = fp.get("event_date") or ""

    # 1) event_key 精确匹配
    if event_key:
        try:
            cur = conn.execute(
                "SELECT * FROM hot_topics WHERE event_key = ? AND event_key != '' LIMIT 1",
                (event_key,),
            )
            row = cur.fetchone()
            if row:
                result = _row_to_dict(cur, row)
                # Secondary check: event_key matched but are they really the same event?
                should_merge, reason, conf = should_merge_topics(result, topic)
                if should_merge:
                    # P1.2: 双方均带显式 event_* 时，event_key_exact 也必须通过
                    # normalized_events_mergeable（防止 financing vs 传闻 等
                    # event_key 碰撞的误并）。无显式 event_* 的旧路径保持兼容。
                    if _has_explicit_event(result) and _has_explicit_event(topic):
                        ok, _, _ = normalized_events_mergeable(result, topic)
                        if ok:
                            result["_match_method"] = "event_key_exact"
                            result["_confidence"] = 0.95
                            return result
                        # else: 双方显式但规范化判定不同事件 → fall through
                    else:
                        result["_match_method"] = "event_key_exact"
                        result["_confidence"] = 0.95
                        return result
                # else: event_key match but should_merge says no — fall through to other methods
        except sqlite3.OperationalError:
            pass  # event_key column may not exist yet

    # 2a) （已移除）原 actor+object+date 自动合并路径。
    #     仅凭 actor+object+日期窗口合并过于宽松——当事件指纹被正则误抽
    #     （如把"超越 GPT-5"误抽成 event_object=GPT-5.x）时，会把不同产品
    #     的错误合并，最终 merge_topic_fields 按字段独立择优拼出混合记录。
    #     现改为：合并必须依赖高置信 event_key / source_url_exact，或
    #     明确同主体+同产品+同动作（见 2b）+ 强标题/关键词一致（见 should_merge_topics）。
    #     严禁仅凭 actor+object+date 合并。

    # 2b) actor + object + action 匹配 + 日期窗口
    if actor and action and (obj or fp["event_delta"]):
        try:
            conditions = ["event_subject = ?", "event_action = ?"]
            params = [actor, action]
            if obj:
                conditions.append("event_object = ?")
                params.append(obj)

            cur = conn.execute(
                f"SELECT * FROM hot_topics WHERE {' AND '.join(conditions)} ORDER BY id DESC LIMIT 5",
                params,
            )
            for row in cur.fetchall():
                row_dict = _row_to_dict(cur, row)
                row_date = row_dict.get("published_at") or ""
                # Check date proximity
                date_ok = False
                if event_date and row_date:
                    try:
                        d1 = date.fromisoformat(event_date[:10])
                        d2 = date.fromisoformat(row_date[:10])
                        if abs((d1 - d2).days) <= 3:
                            date_ok = True
                    except (ValueError, TypeError):
                        pass
                if not event_date:
                    date_ok = True  # no date → looser match

                if date_ok:
                    # Secondary check via should_merge_topics
                    should_merge, reason, conf = should_merge_topics(row_dict, topic)
                    if should_merge:
                        # P1.2: 双方均带显式 event_* 时，actor_object_action_date 也须
                        # 通过 normalized_events_mergeable（防止 event_key 碰撞绕过
                        # branch 1 后经此路径误并，如 financing vs 传闻）。
                        if _has_explicit_event(row_dict) and _has_explicit_event(topic):
                            ok, _, _ = normalized_events_mergeable(row_dict, topic)
                            if ok:
                                row_dict["_match_method"] = "actor_object_action_date"
                                row_dict["_confidence"] = conf
                                return row_dict
                            # else: 继续检查下一个候选行
                        else:
                            row_dict["_match_method"] = "actor_object_action_date"
                            row_dict["_confidence"] = conf
                            return row_dict
        except sqlite3.OperationalError:
            pass

    # 2c) 规范化同事件匹配（P1）：规范化客体一致 + 共享核心主体 + 日期窗口 + 发布/标题证据
    #     覆盖「LLM 把同一新闻写成不同主体/客体/动作变体」的重复：
    #     复合主体（阶跃星辰、中兴通讯）、客体变体（AI Chip↔AI芯片）、
    #     合作含发布语义（联合发布→launch）。原始 event_* 不参与匹配，仅审计。
    inc_norm = normalize_event_fingerprint(topic)
    if inc_norm["subjects"]:
        try:
            for subj in inc_norm["subjects"]:
                cur = conn.execute(
                    "SELECT * FROM hot_topics WHERE event_subject LIKE ? "
                    "ORDER BY id DESC LIMIT 20",
                    (f"%{subj}%",),
                )
                for row in cur.fetchall():
                    row_dict = _row_to_dict(cur, row)
                    ok, reason, conf = normalized_events_mergeable(row_dict, topic)
                    if ok:
                        row_dict["_match_method"] = "norm_event"
                        row_dict["_confidence"] = conf
                        return row_dict
        except sqlite3.OperationalError:
            pass

    # 3) 标题相似度 > 0.65 + actor 相同
    if actor:
        try:
            cur = conn.execute(
                "SELECT * FROM hot_topics WHERE event_subject = ? ORDER BY id DESC LIMIT 10",
                (actor,),
            )
            for row in cur.fetchall():
                row_dict = _row_to_dict(cur, row)
                row_title = row_dict.get("title", "")
                sim = title_similarity(title, row_title)
                if sim > 0.65:
                    # P1.1 字段一致性防线：标题相似但动作互斥/纯合作等不同源事件
                    # 不得合并（如 launch vs financing）；不兼容则跳过该候选。
                    if events_compatible(row_dict, topic, "title_similarity", 0.70):
                        row_dict["_match_method"] = "title_similarity"
                        row_dict["_confidence"] = 0.70
                        return row_dict
        except sqlite3.OperationalError:
            pass

    # 4) 标题相似度 > 0.55（无 actor 时宽松匹配）
    try:
        # Get recent topics for comparison
        cur = conn.execute(
            "SELECT * FROM hot_topics ORDER BY id DESC LIMIT 100",
        )
        for row in cur.fetchall():
            row_dict = _row_to_dict(cur, row)
            row_title = row_dict.get("title", "")
            sim = title_similarity(title, row_title)
            if sim > 0.55:
                # Extra check: keywords overlap
                k1 = set(topic.get("keywords", []))
                k2 = set(row_dict.get("keywords", []))
                if k1 and k2 and len(k1 & k2) >= 2:
                    if events_compatible(row_dict, topic,
                                         "title_similarity_keyword_overlap", 0.55):
                        row_dict["_match_method"] = "title_similarity_keyword_overlap"
                        row_dict["_confidence"] = 0.55
                        return row_dict
    except sqlite3.OperationalError:
        pass

    return None


def _find_shared_distinctive_phrases(title_a: str, title_b: str) -> list[str]:
    """从两个标题中提取共享的 3-6 字中文专有短语。
    用于关键词为空时的 fallback 匹配。
    排除常见停用词。"""
    stop_words = {
        "服务商", "意味着", "如何让", "怎么做", "是什么",
        "最新", "发布", "上线", "正式", "独家", "报道",
        "geo", "ai", "GEO", "AI",
    }
    shared = []
    # 提取 3-6 字 n-gram
    for n in (4, 3, 5, 6):
        for i in range(len(title_a) - n + 1):
            phrase = title_a[i:i + n]
            # 必须包含至少一个中文字符，避免英文碎片匹配
            if not re.search(r'[一-鿿]', phrase):
                continue
            if phrase in stop_words:
                continue
            if phrase in title_b:
                if phrase not in shared:
                    shared.append(phrase)
        if shared:
            break
    return shared[:3]


def should_merge_topics(existing: dict, incoming: dict) -> tuple[bool, str, float]:
    """判断两条 topic 是否应该合并。

    Returns: (should_merge, reason, confidence)

    必须避免误合并:
      - 同一公司不同产品 → 不合并
      - 同一产品不同功能阶段 → 不轻易合并
      - 同一主题不同报告/白皮书（不同发布方）→ 保留独立
      - 泛对象(ai搜索/chatgpt/广告/GEO等) → 必须标题高度相似才能合并
      - 相似度中等时返回 False，交给 P2 复核
    """
    title_a = existing.get("title", "")
    title_b = incoming.get("title", "")
    sim = title_similarity(title_a, title_b)

    fp_a = extract_event_fingerprint(existing)
    fp_b = extract_event_fingerprint(incoming)

    actor_a = fp_a["event_subject"]
    actor_b = fp_b["event_subject"]
    obj_a = fp_a["event_object"]
    obj_b = fp_b["event_object"]
    action_a = fp_a["event_action"]
    action_b = fp_b["event_action"]
    stage_a = fp_a["event_stage"]
    stage_b = fp_b["event_stage"]
    delta_a = normalize_text(fp_a["event_delta"]) if fp_a["event_delta"] else ""
    delta_b = normalize_text(fp_b["event_delta"]) if fp_b["event_delta"] else ""

    # ── 关键词重叠（预计算，多处使用）──
    # 排除噪声关键词，只统计有区分度的重叠
    # keywords 可能是 JSON 字符串或 list，统一解析
    def _parse_keywords(kw_val):
        if not kw_val:
            return set()
        if isinstance(kw_val, str):
            try:
                parsed = json.loads(kw_val)
                return set(parsed) if isinstance(parsed, list) else set()
            except (json.JSONDecodeError, TypeError):
                return set()
        if isinstance(kw_val, list):
            return set(kw_val)
        return set()

    k1_raw = _parse_keywords(existing.get("keywords"))
    k2_raw = _parse_keywords(incoming.get("keywords"))
    k1 = {kw for kw in k1_raw if kw.lower() not in _NOISE_KEYWORDS}
    k2 = {kw for kw in k2_raw if kw.lower() not in _NOISE_KEYWORDS}
    kw_overlap = len(k1 & k2) if k1 and k2 else 0

    # ── 关键词重叠 + 同主体 escape hatch（最高优先级）──
    # LLM 改写标题后 shingle 相似度可能很低（如 0.33），但关键词重叠说明是同一事件。
    # 必须优先于所有阶段/动作冲突检查，因为阶段/动作提取可能在复合标题上误判。
    # 同时计算模糊重叠：一方的关键词是否包含另一方关键词的子串
    fuzzy_overlap = 0
    for ka in k1:
        for kb in k2:
            if ka in kb or kb in ka:
                fuzzy_overlap += 1
                break
    effective_overlap = max(kw_overlap, fuzzy_overlap)

    if effective_overlap >= 3 and actor_a == actor_b and sim > 0.20:
        return True, f"关键词重叠({effective_overlap})+同主体+标题{sim:.2f}", 0.70
    if effective_overlap >= 2 and actor_a == actor_b and sim > 0.28:
        return True, f"关键词部分重叠({effective_overlap})+同主体+标题{sim:.2f}", 0.65

    # ── 共享特征短语 fallback ──
    # 当关键词稀疏时（如 System A 没存 keywords），检查标题是否有共享的
    # 3+ 字中文专有名词（如 "韬定律"、"AI芯片"、"自研芯片"）
    if effective_overlap == 0 and actor_a == actor_b:
        shared_phrases = _find_shared_distinctive_phrases(title_a, title_b)
        if shared_phrases and sim > 0.22:
            return True, (
                f"共享特征短语({','.join(shared_phrases[:2])})+"
                f"同主体+标题{sim:.2f}"
            ), 0.60

    # ── 硬约束：不能合并的情况 ──

    # 不同公司
    if actor_a and actor_b and actor_a != actor_b:
        return False, f"不同主体: {actor_a} vs {actor_b}", 0.0

    # 同一公司、不同产品（产品名明确且不同）
    if obj_a and obj_b and obj_a != obj_b:
        if obj_a not in obj_b and obj_b not in obj_a:
            return False, f"不同产品: {obj_a} vs {obj_b}", 0.1

    # 都是研报/白皮书，但发布方不同
    if (stage_a == "research_release" and stage_b == "research_release"):
        src_a = existing.get("source", "")
        src_b = incoming.get("source", "")
        if src_a and src_b:
            if normalize_text(src_a)[:20] != normalize_text(src_b)[:20]:
                return False, f"不同发布方: {src_a[:30]} vs {src_b[:30]}", 0.2

    # 不同阶段不轻易合并
    if stage_a and stage_b and stage_a != stage_b:
        conflicting_pairs = {
            ("feature_update", "self_service_launch"),
            ("initial_test", "self_service_launch"),
            ("official_doc_update", "self_service_launch"),
            ("restrict", "self_service_launch"),
            ("restrict", "feature_update"),
            ("policy_update", "self_service_launch"),
        }
        if (stage_a, stage_b) in conflicting_pairs or (stage_b, stage_a) in conflicting_pairs:
            return False, f"不同阶段: {stage_a} vs {stage_b}", 0.3

    # 不同动作且不兼容
    if action_a and action_b and action_a != action_b:
        incompatible_actions = {
            ("launch", "restrict"),
            ("launch", "penalty"),
            ("update", "restrict"),
            ("update", "penalty"),
            ("launch", "financing"),
            ("restrict", "partnership"),
        }
        if (action_a, action_b) in incompatible_actions or (action_b, action_a) in incompatible_actions:
            return False, f"不同动作: {action_a} vs {action_b}", 0.25

    # ── 泛对象保护（新增）──
    # 当 object 是 ai搜索/chatgpt/广告/GEO/行业报告等泛对象时，
    # 不能仅凭 actor+object+action 合并，必须标题高度相似或关键词强重叠
    obj_a_is_generic = normalize_text(obj_a) in _GENERIC_OBJECTS
    obj_b_is_generic = normalize_text(obj_b) in _GENERIC_OBJECTS

    if obj_a_is_generic or obj_b_is_generic:
        if sim < 0.55:
            return False, f"泛对象({obj_a or obj_b})+标题相似度不足({sim:.2f}<0.55)", 0.30
        # 即使 sim >= 0.55，也要检查 delta 是否一致
        delta_sim = title_similarity(delta_a[:80], delta_b[:80]) if (delta_a and delta_b) else 0.0
        if sim < 0.65 and delta_sim < 0.30:
            return False, f"泛对象({obj_a})+标题{sim:.2f}+delta不相似({delta_sim:.2f})", 0.35
        # 检查 source 是否指向明显不同的事件
        src_a_norm = normalize_text(existing.get("source", ""))[:20]
        src_b_norm = normalize_text(incoming.get("source", ""))[:20]
        if src_a_norm and src_b_norm and src_a_norm != src_b_norm:
            # 不同来源 + 泛对象 → 降低置信度但不直接拒绝
            if sim < 0.75:
                return False, f"泛对象({obj_a})+不同来源({src_a_norm[:15]} vs {src_b_norm[:15]})+标题{sim:.2f}<0.75", 0.40

    # ── 可以合并的情况 ──

    # 高相似度 + 同 actor + 同 object
    if sim > 0.65 and actor_a == actor_b and obj_a == obj_b:
        return True, f"高相似度({sim:.2f})+同主体+同产品", 0.90

    # event_key 匹配 + 二次确认
    key_a = build_event_key(existing)
    key_b = build_event_key(incoming)
    if key_a and key_b and key_a == key_b:
        # 泛对象 + event_key 匹配：必须再检查标题相似度
        if obj_a_is_generic and sim < 0.55:
            return False, f"event_key匹配但泛对象({obj_a})+标题相似度不足({sim:.2f})", 0.45
        return True, f"event_key精确匹配(sim={sim:.2f})", 0.90

    # 同 actor + object + action，日期接近
    if (actor_a == actor_b and obj_a == obj_b
            and action_a == action_b and action_a != "unknown"):
        # 泛对象额外检查
        if obj_a_is_generic and sim < 0.50:
            return False, f"泛对象({obj_a})+同动作+标题相似度不足({sim:.2f})", 0.40
        date_a = fp_a["event_date"]
        date_b = fp_b["event_date"]
        if date_a and date_b:
            try:
                d1 = date.fromisoformat(date_a[:10])
                d2 = date.fromisoformat(date_b[:10])
                if abs((d1 - d2).days) <= 3:
                    return True, "同主体+产品+动作+日期接近", 0.85
            except (ValueError, TypeError):
                pass
        if not date_a or not date_b:
            return True, "同主体+产品+动作(无日期)", 0.60

    # 中等相似度 → 不自动合并，交给 P2 复核
    if sim > 0.50 and actor_a == actor_b:
        return False, f"中等相似度({sim:.2f})需人工复核", 0.45

    return False, "不满足合并条件", 0.0


def events_compatible(existing: dict, topic: dict, match_method: str = None,
                      confidence: float = 0.0) -> bool:
    """判断 incoming topic 与 existing 是否为「同一事件」，低置信合并是否安全。

    规则:
      - 高可信合并（source_url_exact，或 event_key_exact 且 confidence>=0.9）
        直接视为安全（同一 URL / 同一事件键，可信）。
      - 仅当 incoming 提供【显式】event_* 字段（System A 的 LLM event_structure）
        时才强制一致性校验；若两侧都无显式字段（纯正则回退，如 System B 旧流程），
        则沿用旧行为（信任 match_method / should_merge 的判定，不额外拦截）。
      - 显式字段冲突（主体/客体/动作明确不同）→ 非同一事件，不安全。

    返回 True 表示可安全合并（允许字段择优），False 表示应拒绝混合。
    """
    # 高可信 -> 安全
    if match_method == "source_url_exact":
        return True
    if match_method == "event_key_exact" and isinstance(confidence, (int, float)) and confidence >= 0.9:
        # P1.2: 双方均带显式 event_* 时，event_key_exact 也须通过规范化归并
        # （防止 financing vs 传闻等 event_key 碰撞的误并）。
        if _has_explicit_event(existing) and _has_explicit_event(topic):
            ok, _, _ = normalized_events_mergeable(existing, topic)
            if not ok:
                return False
        return True

    # 仅当 incoming 提供显式 event_* 时才强制校验（这是 System A 修复后的可靠信号）
    inc_subj = (topic.get("event_subject") or "").strip()
    inc_obj = (topic.get("event_object") or "").strip()
    inc_act = (topic.get("event_action") or "").strip()
    if not (inc_subj or inc_obj or inc_act):
        # 无显式字段 -> 沿用旧行为，信任上游 match_method/should_merge
        return True

    # P1: 改用规范化比较（主体按实体集合、客体保守归一、动作含合作→发布语义）
    #     这样「阶跃星辰」与「阶跃星辰、中兴通讯」因共享核心主体被视为兼容，
    #     而「月之暗面(Kimi)」与「MiniMax(LongCat)」因无共享主体被拒。
    n_inc = normalize_event_fingerprint(topic)
    n_ext = normalize_event_fingerprint(existing)
    subj_i, subj_e = n_inc["subjects"], n_ext["subjects"]
    obj_i, obj_e = n_inc["object"], n_ext["object"]
    act_i, act_e = n_inc["action"], n_ext["action"]

    # 无共享核心主体 -> 不同事件
    if subj_i and subj_e and not (subj_i & subj_e):
        return False
    # 规范客体不同（不同产品/型号） -> 不同事件
    if obj_i and obj_e and obj_i != obj_e:
        return False
    # 动作互斥：产品发布 vs 纯合作
    if {act_i, act_e} == {"launch", "partnership"}:
        return False
    # 动作互斥（不同生命周期事件，绝不自动合并）：
    # launch vs financing/penalty/restrict、penalty vs partnership/financing 等
    if (act_i, act_e) in _INCOMPATIBLE_ACTIONS or (act_e, act_i) in _INCOMPATIBLE_ACTIONS:
        return False
    return True


def _as_list(v):
    """将 keywords / supporting_sources 字段统一为 list（兼容 list 或 JSON 字符串）。"""
    if isinstance(v, list):
        return v
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return []
        try:
            parsed = json.loads(s)
        except (json.JSONDecodeError, ValueError):
            return [s]
        return parsed if isinstance(parsed, list) else [s]
    return []


def _collect_supporting_sources(existing, incoming):
    """聚合两条记录的来源链接（source_url + supporting_sources 展开，去重）。"""
    sources = []

    def _add(src):
        if not src:
            return
        if isinstance(src, str):
            s = src.strip()
            if not s:
                return
            try:
                items = json.loads(s)
            except (json.JSONDecodeError, ValueError):
                items = [s]
            if isinstance(items, list):
                for it in items:
                    if it and it not in sources:
                        sources.append(it)
                return
            if s not in sources:
                sources.append(s)
        elif isinstance(src, list):
            for it in src:
                if it and it not in sources:
                    sources.append(it)

    _add(existing.get("supporting_sources"))
    _add(existing.get("source_url"))
    _add(incoming.get("supporting_sources"))
    _add(incoming.get("source_url"))
    return sources


def _representativeness(t):
    """代表记录评分：身份字段完整度为主，热度/标题长度为辅。

    优先选「带显式 event_* 且摘要更完整」的记录作为代表，避免把无 event_* 的
    一方选为代表而丢失审计字段。
    """
    score = 0
    fp = extract_event_fingerprint(t)
    if fp.get("event_subject"):
        score += 4
    if fp.get("event_object"):
        score += 1
    if fp.get("event_action"):
        score += 1
    s = t.get("summary") or ""
    if 80 <= len(s) <= 200:
        score += 3
    elif 50 <= len(s) <= 300:
        score += 2
    elif len(s) > 0:
        score += 1
    score += min(len(t.get("title") or ""), 40) / 40.0
    score += (t.get("heat_score", 0) or 0) / 100.0
    return score


def _pick_representative(existing, incoming):
    """同事件合并时选择一条代表记录（身份字段统一来源）。"""
    return incoming if _representativeness(incoming) >= _representativeness(existing) else existing


def merge_topic_fields(existing: dict, incoming: dict,
                       match_method: str = None, confidence: float = 0.0) -> dict:
    """合并两条 topic 的字段（P1.1 代表记录模型）。

    策略:
      - 字段一致性防线：非同一事件（events_compatible=False）时，保留 existing
        身份，仅把 incoming 来源追加进 supporting_sources，绝不混合任何身份字段。
      - 同事件：选一条「代表记录」，title / summary / source / source_url /
        canonical_title / 原始 event_* 全部来自该代表；其他记录仅进入
        supporting_sources，关键词可聚合。绝不跨记录拼装身份字段、
        绝不写入规范化比较值（原始 event_* 只保留代表记录的原始值）。
    """
    # ── 字段一致性防线 ──
    if not events_compatible(existing, incoming, match_method, confidence):
        safe = dict(existing)
        safe["supporting_sources"] = json.dumps(
            _collect_supporting_sources(existing, incoming), ensure_ascii=False)
        return safe

    # ── 同事件：单一代表记录 ──
    rep = _pick_representative(existing, incoming)
    other = incoming if rep is existing else existing

    merged = dict(rep)  # 身份字段统一取自代表记录（原始值，非规范化比较值）

    # 热度/等级取更高（非身份字段，可独立择优）
    score_existing = existing.get("heat_score", 0) or 0
    score_incoming = incoming.get("heat_score", 0) or 0
    if score_incoming > score_existing:
        merged["heat_score"] = score_incoming
        merged["level"] = incoming.get("level", merged.get("level", ""))

    # 关键词可聚合（去重、限长）
    ke = set(_as_list(existing.get("keywords", [])))
    ki = set(_as_list(incoming.get("keywords", [])))
    merged["keywords"] = list(ke | ki)[:8]

    # 其他来源进入 supporting_sources（含两条记录的 source_url）
    merged["supporting_sources"] = json.dumps(
        _collect_supporting_sources(existing, incoming), ensure_ascii=False)

    # angles：代表为空时用另一条补充
    if not merged.get("angles") and other.get("angles"):
        merged["angles"] = other.get("angles")
    return merged


def ensure_hot_topics_table(conn: sqlite3.Connection):
    """幂等建表：确保 hot_topics 基表存在（与 init_db.py 结构一致）。

    运行时（含两阶段容量编排的 DB 预匹配、测试临时库）在查询/写入前需保证
    该表存在；CREATE TABLE IF NOT EXISTS 对已初始化的库无副作用。
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS hot_topics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            source TEXT,
            source_url TEXT,
            heat_score INTEGER,
            topic_score INTEGER,
            score_detail TEXT,
            topic_reason TEXT,
            angles TEXT,
            keywords TEXT,
            category TEXT,
            published_at TEXT,
            summary TEXT,
            level TEXT,
            pain_point TEXT,
            fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()


def ensure_dedup_schema(conn: sqlite3.Connection):
    """幂等迁移：确保 hot_topics 表包含去重相关字段。

    如果字段不存在则 ALTER TABLE ADD COLUMN。
    """
    # 先确保基表存在（首次运行时 init_db 可能未执行）
    ensure_hot_topics_table(conn)

    dedup_columns = {
        "event_key": "TEXT",
        "event_subject": "TEXT",
        "event_object": "TEXT",
        "event_action": "TEXT",
        "event_delta": "TEXT",
        "event_stage": "TEXT",
        "canonical_title": "TEXT",
        "supporting_sources": "TEXT",
        "duplicate_of": "INTEGER",
        "dedup_confidence": "REAL",
        "dedup_reason": "TEXT",
    }

    # Get existing columns
    cur = conn.execute("PRAGMA table_info(hot_topics)")
    existing_cols = {row[1] for row in cur.fetchall()}

    for col_name, col_type in dedup_columns.items():
        if col_name not in existing_cols:
            try:
                conn.execute(f"ALTER TABLE hot_topics ADD COLUMN {col_name} {col_type}")
                print(f"  [MIGRATE] Added column: hot_topics.{col_name} {col_type}")
            except sqlite3.OperationalError as e:
                print(f"  [MIGRATE-WARN] Failed to add {col_name}: {e}")

    conn.commit()


def backfill_event_fields(conn: sqlite3.Connection, limit: int = 500):
    """回填已有记录的 event_key 和事件指纹字段（仅处理空值记录）。

    这是过渡期迁移，不强制全量更新。
    """
    cur = conn.execute(
        "SELECT id, title, summary, topic_reason, source, keywords, "
        "published_at "
        "FROM hot_topics "
        "WHERE event_key IS NULL OR event_key = '' "
        "ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    rows = cur.fetchall()
    if not rows:
        print("  [BACKFILL] No rows need event_key backfill.")
        return

    updated = 0
    for row in rows:
        topic = _row_to_dict_from_fields(
            ["id", "title", "summary", "topic_reason", "source", "keywords",
             "published_at"],
            row,
        )
        fp = extract_event_fingerprint(topic)
        event_key = build_event_key(topic, date_window=3)
        try:
            conn.execute(
                """UPDATE hot_topics SET
                   event_key = ?, event_subject = ?, event_object = ?,
                   event_action = ?, event_delta = ?, event_stage = ?
                   WHERE id = ?""",
                (
                    event_key,
                    fp["event_subject"],
                    fp["event_object"],
                    fp["event_action"],
                    fp["event_delta"],
                    fp["event_stage"],
                    topic["id"],
                ),
            )
            updated += 1
        except sqlite3.OperationalError:
            pass

    conn.commit()
    print(f"  [BACKFILL] Updated {updated}/{len(rows)} rows with event_key fields.")


# ── 辅助函数 ──────────────────────────────────────────────

def _row_to_dict(cur, row) -> dict:
    """将查询结果行转为 dict。"""
    cols = [desc[0] for desc in cur.description]
    return dict(zip(cols, row))


def _row_to_dict_from_fields(fields: list, row: tuple) -> dict:
    """从指定字段名列表构造 dict。"""
    return dict(zip(fields, row))


def get_db_connection(db_path: str = None) -> sqlite3.Connection:
    """获取数据库连接。"""
    path = db_path or str(DB_PATH)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


# ── 自测 ──────────────────────────────────────────────────
if __name__ == "__main__":
    # 快速自测：跑迁移 + 回填
    conn = get_db_connection()
    ensure_dedup_schema(conn)
    backfill_event_fields(conn, limit=50)

    # 打印一些 event_key 样例
    cur = conn.execute(
        "SELECT id, title, event_key, event_subject, event_action, event_stage "
        "FROM hot_topics WHERE event_key != '' ORDER BY id DESC LIMIT 10"
    )
    print("\n样例 event_key:")
    for row in cur.fetchall():
        print(f"  [{row[0]}] {row[1][:50]}")
        print(f"    key={row[2]}")
        print(f"    subject={row[3]} action={row[4]} stage={row[5]}")
    conn.close()
    print("\n[DONE] topic_dedup.py self-test complete.")
