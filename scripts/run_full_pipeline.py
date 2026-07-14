#!/usr/bin/env python3
"""
GEO 热点选题完整管线 — 多源搜索 + DeepSeek 评分 + 热点选题汇总报告。

搜索源:
  DDGS       DuckDuckGo 通用搜索，中文+英文，免费
  Sogou      搜狗微信搜索，公众号文章，默认关闭；需要时用 --with-sogou 显式开启
  Brave      国际网页搜索，免费(需代理)
  Tavily     AI 优化搜索，英文最佳，免费额度 1000/月
  36kr       中文科技媒体 RSS，免费
  虎嗅        中文商业媒体 RSS，免费

用法:
  python scripts/run_full_pipeline.py                        # 早班，全源搜索+评分
  python scripts/run_full_pipeline.py --shift evening        # 晚班
  python scripts/run_full_pipeline.py --search-only          # 仅搜索，不评分
  python scripts/run_full_pipeline.py --eval-only            # 仅评分（用已有搜索结果）
  python scripts/run_full_pipeline.py -o outputs/my.md       # 指定输出文件
  python scripts/run_full_pipeline.py --no-brave             # 跳过 Brave（无需代理）
  python scripts/run_full_pipeline.py --no-tavily            # 跳过 Tavily
  python scripts/run_full_pipeline.py --with-sogou           # 启用 Sogou 微信
  python scripts/run_full_pipeline.py --max-candidates 50    # 送入 LLM 的候选数
  python scripts/run_full_pipeline.py --target-new 5          # 入库 N 条新选题后停止
  python scripts/run_full_pipeline.py --target-new 5 --strict-target  # 未达标则退出码 2
"""

import os
import re
import sys
import json
import time
import argparse
import hashlib
import random
import itertools
from datetime import datetime, date, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

import requests
import urllib.request
import urllib.parse

# ── path setup ─────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parents[1]
CONTENT_OPS = ROOT / "1content-ops-system"
DATA_DIR = CONTENT_OPS / "data"
OUTPUT_DIR = ROOT / "outputs"
DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# ── load .env ──────────────────────────────────────────────────
def _load_env():
    for env_file in [CONTENT_OPS / ".env", ROOT / ".env"]:
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip()
                    if k not in os.environ:
                        os.environ[k] = v

_load_env()


def _safe_json_dumps(obj, **kwargs) -> str:
    """JSON dump using ASCII-safe encoding to avoid surrogate issues."""
    return json.dumps(obj, ensure_ascii=True, **kwargs)


# ── config from env ────────────────────────────────────────────
DEEPSEEK_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
BRAVE_KEY = os.environ.get("BRAVE_SEARCH_API_KEY", "")
TAVILY_KEY = os.environ.get("TAVILY_API_KEY", "")
PROXY_URL = os.environ.get("PROXY_URL", "")

# ── user-agent pool ────────────────────────────────────────────
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
]
DEFAULT_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

# ── keyword plans ──────────────────────────────────────────────
# Each plan: (topic_label, source_type, queries, timelimit, max_age_days)
DDGS_PLAN_MORNING = [
    # ── 国内大厂 + AI公司动态 (新闻导向) ──
    ("国内大厂+AI公司", "ddgs", [
        # 传统大厂AI
        "腾讯 元宝 混元 AI 大模型 新产品 发布",
        "字节跳动 豆包 AI 新功能 商业化 营销",
        "阿里巴巴 千问 通义 大模型 最新动态",
        "百度 文心 AI搜索 大模型 新产品",
        "华为 盘古 AI 大模型 发布 合作",
        # 新兴AI公司
        "DeepSeek 深度求索 大模型 产品 更新 开源",
        "月之暗面 Moonshot Kimi 大模型 新功能",
        "MiniMax 稀宇 AI 大模型 产品",
        "智谱AI 清言 ChatGLM 大模型 融资",
        "百川智能 大模型 产品 发布",
        # 互联网公司AI布局
        "快手 可灵 AI 大模型 短视频 生成",
        "小米 小爱 AI 大模型 智能硬件",
        "美团 AI 大模型 业务 本地生活",
        "京东 AI 大模型 电商 供应链",
        "拼多多 小红书 抖音 AI 电商 推荐",
        # AI搜索与GEO
        "字节 豆包 AI搜索 GEO 品牌 优化",
        "百度 腾讯 AI搜索 品牌营销 GEO",
    ], "w", 3),
    # ── 国际大厂 + GEO/SEO头部公司 ──
    ("国际大厂+GEO/SEO", "ddgs", [
        # 大厂AI搜索
        "OpenAI ChatGPT search advertising brand marketing",
        "Google AI Overviews SEO GEO organic traffic impact",
        "Microsoft Copilot Bing AI search brand marketing",
        "Anthropic Claude search brand visibility enterprise",
        "Meta AI search advertising brand strategy",
        # GEO/SEO头部工具商
        "Semrush Ahrefs AI search optimization GEO brand monitoring",
        "Moz BrightEdge enterprise SEO GEO generative engine optimization",
        "Conductor HubSpot AI search optimization content marketing",
        # 行业媒体
        "Search Engine Land generative engine optimization GEO latest",
        "Search Engine Journal AI search brand visibility news",
        # AI搜索引擎
        "Perplexity AI advertising brand discovery platform",
        "You.com AI search engine brand recommendation visibility",
    ], "w", 3),
    # ── AI行业新闻 ──
    ("AI行业新闻", "ddgs", [
        "AI industry news today breaking",
        "artificial intelligence breaking news",
        "大模型 行业 最新新闻 动态",
        "生成式AI 行业动态 最新 发布",
    ], "w", 3),
    # ── 科技商业新闻 ──
    ("科技商业新闻", "ddgs", [
        "AI marketing advertising news",
        "tech company AI product launch announcement",
        "科技公司 AI 产品 发布 融资",
        "AI创业 融资 新产品",
    ], "w", 3),
    # ── GEO核心 ──
    ("行业选题+GEO核心", "ddgs", [
        "generative engine optimization GEO brand monitoring",
        "AI search optimization brand visibility case study",
        "AI答案引擎 品牌可见性 优化方法",
        "GEO service provider agency market",
        "GEO 生成式引擎优化 最新实践 案例 方法",
        "AI search engine GEO strategy enterprise guide",
    ], "w", 7),
    # ── 招标中标：GEO市场真金白银信号 ──
    # 2026 H1: 160+项目 100+企业 3.4亿+ 公开招标额
    # 阿里1500万/东风本田1207万/美团1000万/腾讯800万/央企1800万…
    # 这些不是方法论文章，是企业在批预算——GEO从"试试看"变成了"招标采购"
    ("招标中标+GEO市场信号", "ddgs", [
        # 招标公告原文（chinabidding.cn / dlzb.com / 企业官网）
        "GEO 生成式引擎优化 招标公告 中标公告",
        "AI搜索优化 GEO 招标 采购 项目公告",
        # 招标平台定向搜索 — 泛搜命中率低，site: 定向提高精度
        "site:chinabidding.cn GEO 招标",
        "site:chinabidding.cn 生成式引擎优化 AI搜索",
        # 行业分析：招标爆发趋势（网易/知乎/CSDN/36氪 报道）
        "GEO 招标 爆发 千万 大单 行业 企业入局",
        "GEO AI搜索 中标 项目 金额 服务商 市场",
        # 大厂招标动态（央企/互联网/汽车/医药/白酒）
        "央企 大厂 美团 阿里 京东 GEO AI搜索 招标 采购",
        "汽车 金融 医药 白酒 GEO AI搜索 招标 项目",
        # 市场规模
        "GEO 招标 市场规模 行业分析 趋势 2026",
        # 英文
        "GEO generative engine optimization enterprise procurement spending market growth",
    ], "w", 7),
    # ── 政策合规 ──
    ("国家政策+合规", "ddgs", [
        # 法规框架
        "生成式人工智能 监管 网信办 管理规定",
        "AI content regulation policy compliance",
        "国务院 人工智能 产业政策 算法备案",
        "AI合规 算法备案 最新要求",
        # 专项行动+执法（清朗/AI应用乱象/违规账号处置）
        "网信办 清朗 AI应用乱象 整治 违规账号",
        "AI 数据投毒 虚假内容 网信办 处罚 处置",
        "人工智能 拟人化互动 标识 管理办法 施行",
        # 政务网站定向搜索 — DDGS 泛搜难以命中 cac.gov.cn 等政务站
        "site:gov.cn 清朗 AI 违规 处置 网信办",
        "site:cac.gov.cn 清朗 人工智能 AI",
        "site:gov.cn 生成式人工智能 管理 备案 处罚",
    ], "m", 30),
    # ── 研报白皮书 ──
    ("研报+白皮书", "ddgs", [
        "GEO market report forecast",
        "AI搜索 品牌营销 行业报告 白皮书",
        "AI marketing industry report analysis",
        "generative AI advertising market size trend",
    ], "m", 30),
    # ── 英文科技媒体 ──
    ("英文科技媒体", "ddgs", [
        "site:techcrunch.com AI search brand",
        "site:searchengineland.com generative engine optimization",
        "AI search engine brand visibility news",
        "ChatGPT Google AI Overview latest news",
    ], "w", 3),
    # ── 内容平台 ──
    ("内容平台:头条知乎百家号", "ddgs", [
        "AI搜索 GEO 品牌 优化 实操 案例",
        "AI营销 品牌曝光 获客 方法论",
        "GEO 生成式引擎优化 最新实践",
        "AI搜索 品牌 排名 监测 工具 推荐",
    ], "w", 7),
    # ── 趋势发现 ──
    ("趋势发现(广域)", "ddgs", [
        "AI 重大 新闻 突破 发布",
        "人工智能 行业 重大变化 新趋势",
        "大模型 新模型 发布 开源 最新",
        "AI search engine news update breakthrough",
    ], "w", 3),
    # ── AI Agent / 超级App智能体 ──
    # 支付宝阿宝、微信元宝、抖音豆包等超级App内置AI Agent，
    # 本质是 LLM+工具调用，用户直接在Agent对话中获取品牌推荐——
    # 这是GEO的新战场：品牌在AI Agent中的可见性
    ("AI Agent+超级App智能体", "ddgs", [
        # 支付宝/蚂蚁
        "支付宝 阿宝 智能体 AI Agent 上线 发布",
        "蚂蚁集团 AI 智能体 大模型 产品",
        # 微信/腾讯
        "微信 元宝 AI 智能体 Agent 新功能",
        # 抖音/字节
        "抖音 豆包 AI Agent 智能体 新功能 上线",
        # 其他超级App
        "美团 AI 智能体 助手 Agent 新功能 发布",
        "京东 AI 智能体 购物助手 Agent",
        "百度 文心 智能体 Agent 产品 发布",
        "小红书 AI Agent 智能体 推荐",
        # 行业趋势（英文）
        "AI agent super app brand recommendation visibility",
        "conversational AI agent commerce brand discovery",
        "LLM agent tool calling brand visibility GEO",
    ], "w", 3),
]

# ── 国内信源补充搜索（金融/科技媒体，偶尔报道AI/GEO）──
# 这些不是主要搜索源，但 DDGS 广域搜索偶尔能抓到高质量文章
DOMESTIC_BROAD_PLAN = [
    ("国内综合媒体补充", "ddgs", [
        "新华网 人工智能 大模型 产业 政策",
        "新浪财经 AI 科技 大模型 发布",
        "凤凰网 腾讯新闻 AI 搜索 品牌",
        "21世纪经济报道 人工智能 产业",
        # 企业 GEO/AI搜索招标动态 — 市场刚需信号
        "GEO AI搜索 招标 采购 中标 企业 大厂",
    ], "w", 7),
]

# TODO: 微信爆款发现需要换方案
# 当前 Sogou 微信搜索只能拿到标题和摘要，无法获取阅读量数据
# 需要探索的方案:
#   1. 新榜/西瓜数据 API — 提供公众号阅读量估算（付费）
#   2. 搜狗微信搜索 + 自建阅读量预测模型
#   3. 直接对接公众号后台 (需客户授权)
# 在找到阅读量获取方案前，Sogou 微信搜索暂时保留用于关键词覆盖
SOGOU_PLAN = [
    ("微信爆款", "sogou_wechat", ["GEO 优化 AI搜索", "GEO 服务商 痛点", "AI搜索 品牌 优化", "GEO 生成式引擎优化"]),
    ("微信爆款补充", "sogou_wechat", ["GEO 获客 案例", "GEO 服务商 效果 成本 内卷", "AI搜索 品牌 监测 报告", "GEO 合规 投毒"]),
]

BRAVE_PLAN = [
    ("国际大厂+GEO", "brave", ["OpenAI ChatGPT search advertising brand", "Google AI Overviews SGE brand impact", "Microsoft Copilot Bing AI brand marketing", "Anthropic Claude search brand visibility"], 3),
    ("GEO核心", "brave", ["generative engine optimization GEO brand monitoring", "AI search optimization best practices enterprise", "brand visibility AI answer engines measurement", "GEO service provider ROI measurement"], 7),
    ("英文科技", "brave", ["AI answer engine Perplexity You.com brand discovery", "ChatGPT Google AI Overview brand monitoring impact", "AI search optimization brand visibility case study", "generative engine optimization market growth"], 3),
    ("行业报告", "brave", ["GEO market report forecast trend", "AI search optimization industry analysis", "brand AI visibility monitoring tools comparison", "generative AI search advertising revenue forecast"], 30),
    ("合规政策", "brave", ["AI search regulation content authenticity", "generative AI advertising disclosure requirements", "brand safety AI generated content guidelines", "AI search manipulation detection prevention"], 30),
    ("AI Agent生态", "brave", ["AI agent brand recommendation visibility super app", "LLM agent tool calling commerce brand discovery", "conversational AI brand visibility measurement", "AI assistant agent brand recommendation optimization"], 7),
]

TAVILY_PLAN = [
    ("国际大厂", "tavily", ["OpenAI ChatGPT advertising brand strategy", "Google AI Overviews impact organic traffic"], 3),
    ("GEO方法论", "tavily", ["generative engine optimization GEO best practices", "AI search optimization measurement attribution"], 7),
    ("品牌监测", "tavily", ["brand visibility AI search engines monitoring", "AI answer engine brand recommendation tracking"], 3),
    ("行业趋势", "tavily", ["AI search marketing trends predictions", "GEO service provider landscape analysis"], 7),
    ("AI Agent品牌可见性", "tavily", ["AI agent brand recommendation super app commerce", "LLM agent brand visibility optimization", "conversational AI brand discovery measurement"], 7),
]


# ═══════════════════════════════════════════════════════════════
# Search Engines
# ═══════════════════════════════════════════════════════════════

def _random_ua():
    return random.choice(USER_AGENTS)


def _make_result(title, url, snippet, source_type, topic, query, **extra):
    return {
        "title": title, "url": url, "snippet": snippet,
        "_source_type": source_type, "_topic": topic, "_query": query,
        "_id": hashlib.md5((url or title).encode()).hexdigest()[:12],
        **extra,
    }


# ── DDGS (DuckDuckGo) ─────────────────────────────────────────

def search_ddgs(query: str, max_results: int = 10, timelimit: str = None,
                proxy: str = None) -> list[dict]:
    """Free DuckDuckGo search via ddgs library. Optional proxy for China access."""
    try:
        from ddgs import DDGS
        ddgs_kwargs = {}
        if proxy:
            ddgs_kwargs["proxy"] = proxy
        search_kwargs = {"max_results": max_results}
        if timelimit:
            search_kwargs["timelimit"] = timelimit
        results = list(DDGS(**ddgs_kwargs).text(query, **search_kwargs))
        return [
            {
                "title": r.get("title", ""),
                "url": r.get("href", ""),
                "snippet": r.get("body", ""),
                "pub_time": r.get("date", ""),  # DDGS 返回相对时间: "2 hours ago" / "1 day ago"
            }
            for r in results
        ]
    except Exception as e:
        print(f"  [WARN] DDGS '{query[:40]}...': {e}")
        return []


# ── Sogou WeChat ───────────────────────────────────────────────

# 国内信源强制直连，不受系统代理影响
_DOMESTIC_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def search_sogou_wechat(query: str, max_results: int = 10) -> list[dict]:
    """Sogou WeChat article search with anti-scraping retry logic.

    搜狗微信搜索有反爬机制，触发时返回验证页（~200字节）而非结果页。
    策略：检测反爬页 → 递增间隔重试 → 最多3次，仍失败则返回空。
    """
    from bs4 import BeautifulSoup

    ANTI_SPIDER_SIGNALS = [
        "antispider", "请输入验证码", "验证码", "访问过于频繁",
        "系统检测到异常访问", "请输入以下验证码",
    ]
    last_html = ""  # 保留最后一次响应用于诊断

    for attempt in range(3):
        try:
            url = "https://weixin.sogou.com/weixin?" + urllib.parse.urlencode({
                "type": "2", "query": query, "ie": "utf8",
            })
            headers = {
                "User-Agent": _random_ua(),
                "Referer": "https://weixin.sogou.com/",
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Cache-Control": "no-cache",
            }
            resp = requests.get(url, headers=headers, timeout=20,
                               proxies={"http": None, "https": None})
            resp.raise_for_status()
            last_html = resp.text

            # ── 反爬检测：响应体过短或包含验证码信号 ──
            if len(resp.text) < 500:
                print(f"  [SOGOU-RETRY] '{query[:30]}...' attempt {attempt+1}/3: "
                      f"short response ({len(resp.text)} bytes), likely antispider")
                if attempt < 2:
                    wait = (attempt + 1) * 5  # 5s, 10s, then give up
                    print(f"  [SOGOU-WAIT] Waiting {wait}s for rate limit to clear...")
                    time.sleep(wait)
                    continue
                else:
                    print(f"  [SOGOU-FAIL] '{query[:30]}...': antispider after 3 attempts")
                    return []

            text_lower = resp.text[:2000].lower()
            if any(sig.lower() in text_lower for sig in ANTI_SPIDER_SIGNALS):
                print(f"  [SOGOU-RETRY] '{query[:30]}...' attempt {attempt+1}/3: "
                      f"captcha/antispider page detected")
                if attempt < 2:
                    wait = (attempt + 1) * 8  # 8s, 16s
                    print(f"  [SOGOU-WAIT] Waiting {wait}s for captcha to clear...")
                    time.sleep(wait)
                    continue
                else:
                    print(f"  [SOGOU-FAIL] '{query[:30]}...': captcha after 3 attempts")
                    return []

            # ── 正常解析 ──
            soup = BeautifulSoup(resp.text, "html.parser")
            results = []
            for item in soup.select(".news-list li"):
                if "no-result" in item.get("class", []):
                    continue
                title_el = item.select_one(".txt-box h3 a")
                account_el = item.select_one(".s-p")
                snippet_el = item.select_one(".txt-info")
                if title_el:
                    results.append({
                        "title": title_el.get_text(strip=True),
                        "url": title_el.get("href", ""),
                        "account": account_el.get_text(strip=True) if account_el else "",
                        "snippet": snippet_el.get_text(strip=True) if snippet_el else "",
                    })
                if len(results) >= max_results:
                    break
            return results

        except requests.exceptions.Timeout:
            print(f"  [SOGOU-RETRY] '{query[:30]}...' attempt {attempt+1}/3: timeout")
            if attempt < 2:
                time.sleep(5)
                continue
        except Exception as e:
            print(f"  [SOGOU-RETRY] '{query[:30]}...' attempt {attempt+1}/3: {e}")
            if attempt < 2:
                time.sleep(3)
                continue

    print(f"  [SOGOU-FAIL] '{query[:30]}...': all retries exhausted")
    return []


# ── Brave Search ───────────────────────────────────────────────

def search_brave(query: str, max_results: int = 10, proxy: str = None,
                freshness: str = None) -> list[dict]:
    """Brave Search API (needs proxy in China).
    freshness: 'pd' (past day), 'pw' (past week), 'pm' (past month), 'py' (past year)"""
    if not BRAVE_KEY:
        return []
    try:
        proxies = {"http": proxy, "https": proxy} if proxy else None
        params = {"q": query, "count": max_results}
        if freshness:
            params["freshness"] = freshness
        resp = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            params=params,
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
                "X-Subscription-Token": BRAVE_KEY,
            },
            proxies=proxies, timeout=20,
        )
        data = resp.json()
        results = data.get("web", {}).get("results", [])
        return [
            {
                "title": r.get("title", ""),
                "url": r.get("url", ""),
                "snippet": r.get("description", ""),
                "pub_time": r.get("page_age", ""),  # Brave returns page age
            }
            for r in results
        ]
    except Exception as e:
        print(f"  [WARN] Brave '{query[:40]}...': {e}")
        return []


# ── Tavily Search ──────────────────────────────────────────────

def search_tavily(query: str, max_results: int = 10, days: int = None) -> list[dict]:
    """Tavily Search API (AI-optimized, best for English).
    days: limit results to last N days (e.g. 3 for recent news)."""
    if not TAVILY_KEY:
        return []
    try:
        body = {
            "api_key": TAVILY_KEY,
            "query": query,
            "max_results": max_results,
            "search_depth": "basic",
        }
        if days:
            body["days"] = days
        resp = requests.post(
            "https://api.tavily.com/search",
            json=body,
            timeout=20,
        )
        data = resp.json()
        return [
            {
                "title": r.get("title", ""),
                "url": r.get("url", ""),
                "snippet": r.get("content", ""),
                "pub_time": r.get("published_date", ""),  # Tavily returns published_date
                "score": r.get("score", 0),
            }
            for r in data.get("results", [])
        ]
    except Exception as e:
        print(f"  [WARN] Tavily '{query[:40]}...': {e}")
        return []


# ── 36kr RSS ───────────────────────────────────────────────────

def _parse_rss_pubdate(pubdate_text: str) -> str:
    """Parse RSS <pubDate> (RFC 2822) to ISO date string YYYY-MM-DD.
    Example: 'Mon, 07 Jul 2026 10:30:00 +0800' -> '2026-07-07'"""
    if not pubdate_text:
        return ""
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(pubdate_text.strip())
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return ""


def fetch_36kr_rss(limit: int = 20) -> list[dict]:
    """36kr technology news RSS. Extracts <pubDate> for accurate dating."""
    try:
        import urllib.request
        req = urllib.request.Request("https://36kr.com/feed", headers={"User-Agent": _random_ua()})
        with _DOMESTIC_OPENER.open(req, timeout=15) as resp:
            xml_data = resp.read().decode("utf-8", errors="replace")
        root = ET.fromstring(xml_data)
        items = []
        for item_elem in itertools.islice(root.iter("item"), limit):
            title = (item_elem.findtext("title") or "").strip()
            link = (item_elem.findtext("link") or "").strip()
            desc = (item_elem.findtext("description") or "").strip()
            desc = re.sub(r'<[^>]+>', '', desc)[:200] if desc else ""
            pubdate_raw = (item_elem.findtext("pubDate") or "").strip()
            pub_time = _parse_rss_pubdate(pubdate_raw)
            if title:
                items.append({"title": title, "url": link, "snippet": desc, "pub_time": pub_time})
        return items
    except Exception as e:
        print(f"  [WARN] 36kr RSS: {e}")
        return []


# ── Huxiu RSS ──────────────────────────────────────────────────

def fetch_huxiu_rss(limit: int = 20) -> list[dict]:
    """Huxiu business/media RSS. Extracts <pubDate> for accurate dating."""
    import urllib.request
    for attempt in range(3):
        try:
            req = urllib.request.Request("https://www.huxiu.com/rss/0.xml", headers={"User-Agent": _random_ua()})
            with _DOMESTIC_OPENER.open(req, timeout=30) as resp:
                xml_data = resp.read().decode("utf-8", errors="replace")
            root = ET.fromstring(xml_data)
            items = []
            for item_elem in itertools.islice(root.iter("item"), limit):
                title = (item_elem.findtext("title") or "").strip()
                link = (item_elem.findtext("link") or "").strip()
                desc = (item_elem.findtext("description") or "").strip()
                desc = re.sub(r'<[^>]+>', '', desc)[:200] if desc else ""
                pubdate_raw = (item_elem.findtext("pubDate") or "").strip()
                pub_time = _parse_rss_pubdate(pubdate_raw)
                if title:
                    items.append({"title": title, "url": link, "snippet": desc, "pub_time": pub_time})
            return items
        except Exception as e:
            if attempt < 2:
                time.sleep(2)
            else:
                print(f"  [WARN] Huxiu RSS: {e}")
    return []


# ── 中文科技/财经媒体 RSS 补充 ──────────────────────────────────
# DDGS 对中文内容覆盖不足（政务公告、招标平台、深度报道），
# 用 RSS 直连国内媒体弥补中文内容盲区

def _fetch_generic_rss(url: str, limit: int = 15, timeout: int = 15, label: str = "RSS") -> list[dict]:
    """Generic RSS/XML fetcher with pubDate extraction."""
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _random_ua()})
        with _DOMESTIC_OPENER.open(req, timeout=timeout) as resp:
            xml_data = resp.read().decode("utf-8", errors="replace")
        root = ET.fromstring(xml_data)
        items = []
        for item_elem in itertools.islice(root.iter("item"), limit):
            title = (item_elem.findtext("title") or "").strip()
            link = (item_elem.findtext("link") or "").strip()
            desc = (item_elem.findtext("description") or "").strip()
            desc = re.sub(r'<[^>]+>', '', desc)[:200] if desc else ""
            pubdate_raw = (item_elem.findtext("pubDate") or "").strip()
            pub_time = _parse_rss_pubdate(pubdate_raw)
            if title:
                items.append({"title": title, "url": link, "snippet": desc, "pub_time": pub_time})
        return items
    except Exception as e:
        print(f"  [WARN] {label}: {e}")
        return []


def fetch_ithome_rss(limit: int = 20) -> list[dict]:
    """IT之家 RSS — 中文科技新闻，AI/GEO 报道活跃."""
    return _fetch_generic_rss("https://www.ithome.com/rss/", limit, label="IT之家 RSS")


# ── Baidu Hot Search ───────────────────────────────────────────

def fetch_baidu_hot(limit: int = 30) -> list[dict]:
    """Baidu realtime hot search."""
    try:
        import urllib.request
        req = urllib.request.Request(
            "https://top.baidu.com/api/board?tab=realtime",
            headers={"Referer": "https://top.baidu.com/", "Accept": "application/json"},
        )
        with _DOMESTIC_OPENER.open(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        cards = (data.get("data", {}) or {}).get("cards", [])
        items = []
        for card in cards:
            for c in (card.get("content") or [])[:limit]:
                word = c.get("word", "")
                url = c.get("url", "")
                desc = c.get("desc", "")
                if word:
                    items.append({"title": word, "url": url, "snippet": desc, "hot_score": c.get("hotScore", 0)})
                if len(items) >= limit:
                    break
        return items
    except Exception as e:
        print(f"  [WARN] Baidu hot: {e}")
        return []


# ═══════════════════════════════════════════════════════════════
# Multi-Source Search Orchestrator
# ═══════════════════════════════════════════════════════════════

def run_all_searches(shift: str = "morning", use_brave: bool = True,
                     use_tavily: bool = True, use_sogou: bool = False,
                     proxy: str = None) -> dict:
    """Run all search sources, return unified results dict.
    Applies date filtering (max 3 days for news), junk cleaning, and error isolation."""
    today_str = date.today().isoformat()
    all_results = []
    rounds_summary = []
    round_idx = [0]

    # Detect proxy
    if use_brave and not proxy:
        proxy = _detect_proxy()
        if proxy:
            print(f"[OK] Proxy detected: {proxy}")
        else:
            print("[WARN] No proxy found, skipping Brave Search")

    def _add_round(topic, stype, results, queries_count):
        round_idx[0] += 1
        deduped = _dedup_by_url(all_results + results)
        new_count = len(deduped) - len(all_results)
        rounds_summary.append({
            "round": round_idx[0], "topic": topic, "type": stype,
            "queries_count": queries_count, "results_found": len(results),
            "after_dedup": new_count,
        })

    # ── Phase 1: DDGS ──────────────────────────────────────────
    ddgs_plan = DDGS_PLAN_MORNING if shift == "morning" else DDGS_PLAN_MORNING[:6]
    print(f"\n{'='*60}")
    print(f"Phase 1: DDGS Search ({len(ddgs_plan)} rounds)")
    print(f"{'='*60}")
    try:
        for topic, stype, queries, timelimit, max_age in ddgs_plan:
            round_results = []
            for q in queries:
                results = search_ddgs(q, max_results=8, timelimit=timelimit, proxy=proxy)
                for r in results:
                    round_results.append(_make_result(
                        r["title"], r.get("url", ""), r.get("snippet", ""),
                        stype, topic, q,
                        pub_time=r.get("pub_time", ""),
                    ))
                print(f"  [{q[:50]}...] -> {len(results)} results")
            # Junk cleaning + date filter
            round_results = clean_junk_results(round_results, round_label=f"DDGS-{topic[:15]}")
            round_results = filter_by_recency(round_results, max_age, round_label=f"DDGS-{topic[:15]}")
            attach_event_dates(round_results)
            attach_content_metadata(round_results)
            _add_round(topic, stype, round_results, len(queries))
            all_results.extend(round_results)
            time.sleep(0.3)
    except Exception as e:
        print(f"[ERROR] Phase 1 (DDGS) failed: {e}")

    # ── Phase 1b: 国内综合媒体补充搜索 ──────────────────────────
    print(f"\n{'='*60}")
    print(f"Phase 1b: 国内综合媒体补充 ({len(DOMESTIC_BROAD_PLAN)} rounds)")
    print(f"{'='*60}")
    try:
        for topic, stype, queries, timelimit, max_age in DOMESTIC_BROAD_PLAN:
            round_results = []
            for q in queries:
                results = search_ddgs(q, max_results=8, timelimit=timelimit, proxy=proxy)
                for r in results:
                    round_results.append(_make_result(
                        r["title"], r.get("url", ""), r.get("snippet", ""),
                        stype, topic, q,
                        pub_time=r.get("pub_time", ""),
                    ))
                print(f"  [{q[:50]}...] -> {len(results)} results")
            round_results = clean_junk_results(round_results, round_label=f"综合媒体-{topic[:15]}")
            round_results = filter_by_recency(round_results, max_age, round_label=f"综合媒体-{topic[:15]}")
            attach_event_dates(round_results)
            attach_content_metadata(round_results)
            _add_round(topic, stype, round_results, len(queries))
            all_results.extend(round_results)
            time.sleep(0.3)
    except Exception as e:
        print(f"[ERROR] Phase 1b (综合媒体) failed: {e}")

    # ── Phase 2: Sogou WeChat ──────────────────────────────────
    if use_sogou:
        print(f"\n{'='*60}")
        print(f"Phase 2: Sogou WeChat ({len(SOGOU_PLAN)} rounds)")
        print(f"{'='*60}")
        SOGOU_MAX_AGE = 7  # WeChat articles: 7 days
        try:
            for topic, stype, queries in SOGOU_PLAN:
                round_results = []
                for q in queries:
                    results = search_sogou_wechat(q, max_results=10)
                    for r in results:
                        round_results.append(_make_result(
                            r["title"], r.get("url", ""), r.get("snippet", ""),
                            stype, topic, q, account=r.get("account", ""),
                        ))
                    print(f"  [{q[:50]}...] -> {len(results)} results")
                    time.sleep(3)  # 搜狗反爬严格，查询间隔至少3秒
                time.sleep(5)  # 轮次之间额外间隔
                round_results = clean_junk_results(round_results, round_label=f"Sogou-{topic[:15]}")
                round_results = filter_by_recency(round_results, SOGOU_MAX_AGE, round_label=f"Sogou-{topic[:15]}")
                attach_event_dates(round_results)
                # Tag WeChat encrypted URLs and content metadata
                for r in round_results:
                    tag_wechat_url(r)
                attach_content_metadata(round_results)
                _add_round(topic, stype, round_results, len(queries))
                all_results.extend(round_results)
        except Exception as e:
            print(f"[ERROR] Phase 2 (Sogou) failed: {e}")
    else:
        print("\n[SKIP] Sogou WeChat: disabled by default")

    # ── Phase 3: Brave Search (needs proxy) ────────────────────
    if use_brave and BRAVE_KEY and proxy:
        print(f"\n{'='*60}")
        print(f"Phase 3: Brave Search ({len(BRAVE_PLAN)} rounds, via proxy)")
        print(f"{'='*60}")
        try:
            for topic, stype, queries, max_age in BRAVE_PLAN:
                round_results = []
                for q in queries:
                    results = search_brave(q, max_results=10, proxy=proxy, freshness="pw")
                    for r in results:
                        round_results.append(_make_result(
                            r["title"], r.get("url", ""), r.get("snippet", ""),
                            stype, topic, q,
                            pub_time=r.get("pub_time", ""),
                        ))
                    print(f"  [{q[:50]}...] -> {len(results)} results")
                    time.sleep(0.5)
                round_results = clean_junk_results(round_results, round_label=f"Brave-{topic[:15]}")
                round_results = filter_by_recency(round_results, max_age, round_label=f"Brave-{topic[:15]}")
                attach_event_dates(round_results)
                attach_content_metadata(round_results)
                _add_round(topic, stype, round_results, len(queries))
                all_results.extend(round_results)
        except Exception as e:
            print(f"[ERROR] Phase 3 (Brave) failed: {e}")
    elif use_brave and not BRAVE_KEY:
        print("\n[SKIP] Brave Search: no API key")
    elif use_brave and not proxy:
        print("\n[SKIP] Brave Search: no proxy available")

    # ── Phase 4: Tavily Search ─────────────────────────────────
    if use_tavily and TAVILY_KEY:
        print(f"\n{'='*60}")
        print(f"Phase 4: Tavily Search ({len(TAVILY_PLAN)} rounds)")
        print(f"{'='*60}")
        try:
            for topic, stype, queries, max_age in TAVILY_PLAN:
                round_results = []
                for q in queries:
                    results = search_tavily(q, max_results=10, days=3)
                    for r in results:
                        round_results.append(_make_result(
                            r["title"], r.get("url", ""), r.get("snippet", ""),
                            stype, topic, q,
                            pub_time=r.get("pub_time", ""),
                            score=r.get("score", 0),
                        ))
                    print(f"  [{q[:50]}...] -> {len(results)} results")
                    time.sleep(0.3)
                round_results = clean_junk_results(round_results, round_label=f"Tavily-{topic[:15]}")
                round_results = filter_by_recency(round_results, max_age, round_label=f"Tavily-{topic[:15]}")
                attach_event_dates(round_results)
                attach_content_metadata(round_results)
                _add_round(topic, stype, round_results, len(queries))
                all_results.extend(round_results)
        except Exception as e:
            print(f"[ERROR] Phase 4 (Tavily) failed: {e}")
    elif use_tavily:
        print("\n[SKIP] Tavily Search: no API key")

    # ── Phase 5: Chinese RSS + Hot Search ──────────────────────
    print(f"\n{'='*60}")
    print("Phase 5: Chinese RSS + Hot Search")
    print(f"{'='*60}")
    RSS_MAX_AGE = 3  # RSS feeds: 3 days

    try:
        kr36 = fetch_36kr_rss(20)
        kr_results = [_make_result(r["title"], r.get("url", ""), r.get("snippet", ""),
                                   "36kr_rss", "36氪科技新闻", "36kr RSS",
                                   pub_time=r.get("pub_time", "")) for r in kr36]
        kr_results = clean_junk_results(kr_results, round_label="36kr")
        kr_results = filter_by_recency(kr_results, RSS_MAX_AGE, round_label="36kr")
        attach_event_dates(kr_results)
        attach_content_metadata(kr_results)
        _add_round("36氪 RSS", "36kr_rss", kr_results, 1)
        all_results.extend(kr_results)
        print(f"  36氪 RSS: {len(kr36)} raw -> {len(kr_results)} filtered")
    except Exception as e:
        print(f"  [ERROR] 36kr RSS: {e}")

    try:
        huxiu = fetch_huxiu_rss(20)
        hx_results = [_make_result(r["title"], r.get("url", ""), r.get("snippet", ""),
                                   "huxiu_rss", "虎嗅商业新闻", "Huxiu RSS",
                                   pub_time=r.get("pub_time", "")) for r in huxiu]
        hx_results = clean_junk_results(hx_results, round_label="虎嗅")
        hx_results = filter_by_recency(hx_results, RSS_MAX_AGE, round_label="虎嗅")
        attach_event_dates(hx_results)
        attach_content_metadata(hx_results)
        _add_round("虎嗅 RSS", "huxiu_rss", hx_results, 1)
        all_results.extend(hx_results)
        print(f"  虎嗅 RSS: {len(huxiu)} raw -> {len(hx_results)} filtered")
    except Exception as e:
        print(f"  [ERROR] Huxiu RSS: {e}")

    # IT之家 RSS — 中文科技热点，弥补 DDGS 中文内容盲区
    try:
        ithome = fetch_ithome_rss(20)
        it_results = [_make_result(r["title"], r.get("url", ""), r.get("snippet", ""),
                                   "ithome_rss", "IT之家科技新闻", "IT之家 RSS",
                                   pub_time=r.get("pub_time", "")) for r in ithome]
        it_results = clean_junk_results(it_results, round_label="IT之家")
        it_results = filter_by_recency(it_results, RSS_MAX_AGE, round_label="IT之家")
        attach_event_dates(it_results)
        attach_content_metadata(it_results)
        _add_round("IT之家 RSS", "ithome_rss", it_results, 1)
        all_results.extend(it_results)
        print(f"  IT之家 RSS: {len(ithome)} raw -> {len(it_results)} filtered")
    except Exception as e:
        print(f"  [ERROR] IT之家 RSS: {e}")

    # 百度热搜已移除：GEO 是垂直行业，热搜榜话题覆盖度极低，噪音大于信号
    # 保留 fetch_baidu_hot 函数供未来其他场景使用

    # ── Final dedup ────────────────────────────────────────────
    deduped = _dedup_by_url(all_results)
    print(f"\n{'='*60}")
    print(f"TOTAL: {len(all_results)} raw -> {len(deduped)} deduped")
    print(f"{'='*60}")

    return {
        "search_date": today_str,
        "shift": shift,
        "total_raw_results": len(all_results),
        "total_deduped": len(deduped),
        "rounds_summary": rounds_summary,
        "raw_results": deduped,
    }


def _detect_proxy() -> str:
    """Auto-detect local proxy port."""
    common_ports = [7897, 7890, 10809, 1080, 8118, 7891, 9090, 1087, 10808]
    for port in common_ports:
        try:
            resp = requests.get("https://www.google.com",
                                proxies={"http": f"http://127.0.0.1:{port}",
                                         "https": f"http://127.0.0.1:{port}"},
                                timeout=3)
            if resp.status_code < 500:
                return f"http://127.0.0.1:{port}"
        except Exception:
            continue
    return ""


def _dedup_by_url(results: list[dict]) -> list[dict]:
    """Deduplicate by URL + near-duplicate title."""
    seen_urls = set()
    seen = []
    for r in results:
        url = (r.get("url") or "").strip().rstrip("/")
        title = (r.get("title") or "").strip()

        # Exact URL dedup
        if url and url in seen_urls:
            continue

        # Near-duplicate title check
        is_dup = False
        for s in seen:
            stitle = (s.get("title") or "").strip()
            if _title_similarity(title, stitle) > 0.75:
                is_dup = True
                break
        if is_dup:
            continue

        if url:
            seen_urls.add(url)
        seen.append(r)
    return seen


def _title_similarity(a: str, b: str) -> float:
    """Jaccard similarity on 2-char shingles."""
    if not a or not b:
        return 0.0
    def shingles(s):
        return set(s[i:i+2] for i in range(len(s)-1))
    sa, sb = shingles(a), shingles(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


# ═══════════════════════════════════════════════════════════════
# Date extraction & content quality filtering
# ═══════════════════════════════════════════════════════════════

def extract_date_from_text(text):
    """从文本中提取日期，返回 date 对象或 None。
    支持: 2026-07-05 / 2026年7月5日 / July 5 2026 / 2 days ago /
          RFC 2822 (Mon, 07 Jul 2026 10:30:00 +0800) / 昨天 / 今天"""
    today_date = date.today()

    # "X days ago" / "X天前" / "昨天" / "今天"
    ago_patterns = [
        (re.compile(r'(\d+)\s*days?\s*ago', re.I), 'days'),
        (re.compile(r'(\d+)\s*天前'), 'days'),
        (re.compile(r'(\d+)\s*小时前'), 'hours'),
        (re.compile(r'昨天'), 'yesterday'),
        (re.compile(r'今天'), 'today'),
        (re.compile(r'yesterday', re.I), 'yesterday'),
        (re.compile(r'today', re.I), 'today'),
    ]
    for pattern, unit in ago_patterns:
        m = pattern.search(text)
        if m:
            if unit == 'days':
                return today_date - timedelta(days=int(m.group(1)))
            elif unit == 'hours':
                return today_date
            elif unit == 'yesterday':
                return today_date - timedelta(days=1)
            elif unit == 'today':
                return today_date

    # RFC 2822 日期: Mon, 07 Jul 2026 10:30:00 +0800 (RSS pubDate)
    # 使用 email.utils.parsedate_to_datetime
    rfc2822_pattern = re.compile(
        r'(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),\s*\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{4}'
    )
    if rfc2822_pattern.search(text):
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(text.strip())
            return dt.date()
        except Exception:
            pass

    # 中文日期: 2026年7月5日
    m = re.search(r'(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日', text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass

    # ISO日期: 2026-07-05 / 2026/07/05
    m = re.search(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', text)
    if m:
        try:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 2020 <= y <= 2030 and 1 <= mo <= 12 and 1 <= d <= 31:
                return date(y, mo, d)
        except ValueError:
            pass

    # 英文日期: July 5, 2026 / Jul 5 2026
    month_map = {
        'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
        'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12
    }
    m = re.search(
        r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})',
        text, re.I
    )
    if m:
        try:
            return date(int(m.group(3)), month_map[m.group(1).lower()[:3]], int(m.group(2)))
        except ValueError:
            pass

    return None


def extract_date_from_url(url):
    """从URL路径提取日期，例如 /2026/07/05/"""
    m = re.search(r'/(\d{4})/(\d{2})/(\d{2})/', url)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    return None


def get_result_date(result):
    """从搜索结果中提取最佳日期估计。

    日期来源契约（2026-07-13 修复）：
      - publisher_exact：RSS/API pub_time（非相对时间）→ 可信页面发布日期
      - text_hint：snippet/title 中抽取的日期 → 仅参考
      - url_hint：URL 中抽取的日期 → 仅参考

    优先级: pub_time(非相对) > snippet > title > URL

    关键修复：snippet 不再优先于 pub_time。RSS/API 返回的精确 pub_time
    是最可信的页面发布日期；snippet 中的日期可能是事件日期或旧闻引用，
    优先级必须在 pub_time 之后。
    """
    # 1) pub_time from RSS/API — publisher_exact (most reliable for page pub date)
    #    But skip relative times like "2 hours ago", "1 day ago"
    pub_time = result.get('pub_time', '')
    if pub_time and not _is_relative_time(pub_time):
        d = extract_date_from_text(pub_time)
        if d:
            return d

    # 2) snippet date — text_hint (may be event date, not page pub date)
    snippet = result.get('snippet', '')
    if snippet:
        d = extract_date_from_text(snippet)
        if d:
            return d

    # 3) title date — text_hint
    title = result.get('title', '')
    if title:
        d = extract_date_from_text(title)
        if d:
            return d

    # 4) URL date — url_hint
    url = result.get('url', '')
    if url:
        return extract_date_from_url(url)

    return None


# 垃圾清洗关键词（与 hot_topic_search.py 保持一致）
# 注意：不放太宽泛的单字/单词 (如 "ai", "search", "brand", "google")，
# 以免让 Google 首页、搜索落地页等垃圾结果通过过滤。
_JUNK_RELEVANCE_KEYWORDS = [
    # GEO/SEO 行业术语
    "geo优化", "geo", "生成式引擎", "generative engine", "generative ai",
    "answer engine optimization", "aeo",
    "ai搜索", "ai 搜索", "ai overview", "ai answer",
    "品牌可见", "品牌监测", "品牌排名", "品牌推荐", "品牌提及",
    "服务商", "获客", "效果归因", "零点击",
    # 大模型 / AI 产品
    "大模型", "deepseek", "豆包", "元宝", "kimi", "千问", "文心", "通义",
    "openai", "chatgpt", "gemini", "claude", "copilot", "perplexity",
    "混元", "百川", "minimax", "moonshot",
    # AI Agent / 智能体（超级App内的AI助手=GEO新战场）
    "智能体", "agent", "ai agent", "ai助手", "ai助理",
    "对话机器人", "聊天机器人", "chatbot",
    "支付宝", "蚂蚁", "alipay", "ant group",
    "超级app", "super app", "小程序",
    # 平台/大厂
    "腾讯", "阿里", "字节", "百度", "微软", "microsoft", "meta", "google",
    "美团", "京东", "小红书", "拼多多", "快手", "抖音",
    # 行业关键词
    "优化", "排名", "搜索", "营销", "合规", "投毒", "算法",
    "模型", "gpt", "llm", "seo",
    # 内容类型
    "报告", "白皮书", "案例", "趋势", "行业",
]
_JUNK_SUSPICIOUS = [
    # 已知垃圾域名
    "xx52688", "quickq", "damian+mercer", "ksaok+digital",
    "linkedin.com/jobs/", "tarleton.edu", "liverpool.ac.uk",
    "galaxy-s26", "ipitaka.com/search",
    # SEO 垃圾站
    "wogaosuni.cn", "tk163.com", "pandawm.com",
    # 论坛/非新闻
    "xueqiu.com", "zhihu.com/question", "douyin.com", "xiaohongshu.com",
    "bilibili.com/video", "youtube.com/watch",
    # 搜索落地页/门户首页 (非文章)
    "/search-landing", "/search?", "/Search?",
]
_JUNK_CHARS = ["▲", "△", "◆", "★", "◇", "■", "●", "▼", "▽"]
_JUNK_ERROR_TITLES = ["403", "404", "untitled", "无标题",
                      "operations too frequent", "access denied",
                      "forbidden", "error", "search landing", "not found",
                      "no results found", "no results were found"]

# ── 域名信誉分级 ──────────────────────────────────────────
# Tier 1: 权威新闻媒体 (真实新闻来源，非内容营销)
_NEWS_TIER1 = [
    # 国内科技/财经媒体
    "36kr.com", "huxiu.com", "tmtpost.com", "geekpark.net",
    "jiqizhixin.com", "leiphone.com", "pingwest.com",
    "tech.sina.com.cn", "tech.qq.com", "tech.163.com",
    "163.com",  # 网易主站（GEO招标行业分析等深度报道）
    "news.qq.com", "new.qq.com", "thepaper.cn", "cls.cn", "caixin.com",
    "gov.cn", "xinhuanet.com", "people.com.cn",
    "ithome.com", "sohu.com", "ifeng.com",
    "finet.hk", "eastmoney.com", "stcn.com",
    "wallstreetcn.com", "jianshu.com", "mp.weixin.qq.com",
    "chongdiantou.com", "kejilie.com",
    # 财经/金融媒体（偶尔报道AI/GEO）
    "finance.sina.com.cn", "21jingji.com", "eeo.com.cn",
    "nbd.com.cn", "yicai.com", "jiemian.com",
    "ftchinese.com", "business.sohu.com",
    # 党媒/官方
    "xinhuanet.com", "cctv.com", "chinanews.com.cn", "gmw.cn",
    "cnr.cn", " youth.cn", "ce.cn",
    # 国际科技/商业媒体
    "techcrunch.com", "theverge.com", "arstechnica.com", "wired.com",
    "searchengineland.com", "seroundtable.com", "searchenginejournal.com",
    "reuters.com", "bloomberg.com", "wsj.com", "ft.com",
    "theinformation.com", "businessinsider.com", "cnbc.com",
    "zdnet.com", "venturebeat.com", "protocol.com",
    "9to5google.com", "9to5mac.com", "the-decoder.com",
    "neowin.net", "theregister.com", "techradar.com",
    "engadget.com", "gizmodo.com", "mashable.com",
    # 开发者社区
    "news.ycombinator.com",
    # PR/行业新闻分发 (有编辑审核)
    "digitaljournal.com", "prnewswire.com", "businesswire.com",
    "einpresswire.com", "accesswire.com",
]
# Tier 2: 官方来源 (大厂官方博客、政府公告、开发者平台)
_NEWS_TIER2 = [
    "openai.com", "anthropic.com", "deepseek.com", "deepmind.google",
    "blog.google", "ai.googleblog.com", "ai.meta.com", "about.fb.com",
    "news.microsoft.com", "blogs.microsoft.com",
    "developer.volcengine.com", "bytedance.com",
    "tencent.com", "alibabagroup.com", "baidu.com",
    "github.com", "huggingface.co",
    "aliyun.com", "huawei.com", "xiaomi.com",
    "apple.com", "amazon.com", "nvidia.com", "intel.com", "amd.com",
]
# Tier 3: 行业博客/GEO工具商 (内容营销，非独立新闻 — LLM 应降权)
_NEWS_TIER3 = [
    "firstpagesage.com", "frase.io", "hubspot.com", "semrush.com",
    "ahrefs.com", "moz.com", "searchenginewatch.com",
    "shopos.ai", "topify.ai", "ogtool.com", "adtodo.com",
    "webimax.com", "firebrand.marketing", "madx.digital",
    "anymorph.ai", "joinhexagon.com",
    "nerova.ai", "appscribed.com", "zgeo.com.cn",
    "csdn.net", "juejin.cn", "segmentfault.com",
    "ofox.ai", "aitoollab.cn",
]
# 已知垃圾域名 (额外检查 — 与 _JUNK_SUSPICIOUS 互补)
_JUNK_DOMAINS = [
    "charteredaccountants.ie", "google.com", "youtube.com",
    "bilibili.com", "kimi.com", "platform.deepseek.com",
    "doubao.com", "yuanbao.tencent.com",
]

# GEO 软文/服务商自我推广域名 — 标题党排名/选型/榜单类文章
# 特征: 表面是行业分析，实为 SEO 软文引流
_SOFT_AD_DOMAINS = [
    "znt18.cn",        # GEO管家 — GEO服务商博客
    "togeo.cn",        # GEO服务商
    "llmpulse.ai",     # GEO工具对比站
    "aiyingli.com",    # 爱盈利 — 内容聚合/软文
    "geo-maxintel.com",# GEO服务商
    "szhzxw.cn",       # 低质中文科技聚合
    "newtimespace.com",# 低质内容站
    "zglg.work",       # 低质内容站
    "xinmangx.com",    # 低质内容站
    "adtodo.com",      # 跨境营销软文
    "ecomgrace.com",   # 跨境电商软文
    "wanxitech.cn",    # 万悉科技 — GEO平台自我推广
    "netzender.com",   # SEO聚合/转载
    "signalstomorrow.com",  # 低质SEO博客
    "pagecrawl.io",    # SEO工具推广
    "dustseo.com",     # SEO服务商
    "geoly.ai",        # GEO工具推广
]

# 软文标题模式 — 排名/榜单/选型/N强类标题
_SOFT_AD_TITLE_PATTERNS = [
    # "N强" / "Top N" 排名类
    re.compile(r'(五强|十强|百强|\d+强|TOP\s*\d+|Top\s*\d+).{0,10}(GEO|AI搜索|服务商|公司|企业|机构|平台|工具)'),
    # "排行榜" / "榜单" / "排名" 类
    re.compile(r'(排行榜|榜单|权威排名|实力排名).{0,6}(GEO|AI搜索|服务商|公司)'),
    re.compile(r'(GEO|AI搜索|生成式引擎优化).{0,6}(排行榜|榜单|排名|哪家好|怎么选|哪个好)'),
    # "N大" 类
    re.compile(r'(五大|十大|三大|七大).{0,4}(GEO|AI搜索|服务商|公司|工具|平台)'),
    # "选型指南" / "怎么选" 类（服务商自我推广常用标题）
    re.compile(r'(怎么选|哪个好|哪家好|选型|避坑).{0,6}(GEO|AI搜索|服务商|公司|工具)'),
]


def _get_domain(url: str) -> str:
    """Extract domain from URL for reputation lookup."""
    m = re.search(r'https?://([^/:]+)', url)
    return m.group(1).lower().replace("www.", "") if m else ""


def _get_source_tier(url: str) -> tuple[int, str]:
    """Return (tier, label) for a URL based on domain reputation.
    Tier 1: 权威新闻  Tier 2: 官方来源  Tier 3: 行业博客  Tier 0: 未知"""
    domain = _get_domain(url)
    for d in _NEWS_TIER1:
        if domain == d or domain.endswith("." + d):
            return (1, "权威新闻")
    for d in _NEWS_TIER2:
        if domain == d or domain.endswith("." + d):
            return (2, "官方来源")
    for d in _NEWS_TIER3:
        if domain == d or domain.endswith("." + d):
            return (3, "行业博客")
    return (0, "未知来源")


def _is_junk_url(url: str) -> bool:
    """Check if URL is from a known junk/non-news domain."""
    domain = _get_domain(url)
    # Direct junk domain match
    for jd in _JUNK_DOMAINS:
        if domain and jd in domain:
            return True
    # Relative/internal URLs (Sogou WeChat /link?url=...) — not junk
    if not domain:
        return False
    # Product homepage: domain with no meaningful path
    # e.g. https://www.google.com/ or https://platform.deepseek.com/
    path = url.split(domain, 1)[-1] if domain in url else ""
    if path in ("", "/", "/index.html", "/index.php"):
        if domain not in ("36kr.com", "huxiu.com", "tmtpost.com"):
            return True  # Homepage without article path = not news
    return False


def clean_junk_results(results, round_label=""):
    """清洗垃圾搜索结果: 无标题/诈骗/无关/过短等内容"""
    kept = []
    dropped = 0
    drop_reasons = {}

    for r in results:
        title = r.get("title", "").strip()
        snippet = r.get("snippet", "").strip()
        url = r.get("url", "").strip()
        text = (title + " " + snippet).lower()

        # Pre-compute source tier for trusted-source bypass
        tier, label = _get_source_tier(url)
        is_trusted = (tier in (1, 2))  # Tier1/2 = trusted news, skip keyword filter

        # ── 硬规则: 直接丢弃 (所有来源均适用) ──
        if not title or title.lower() in _JUNK_ERROR_TITLES:
            dropped += 1
            drop_reasons["无标题/错误页"] = drop_reasons.get("无标题/错误页", 0) + 1
            continue
        if len(title) < 5:
            dropped += 1
            drop_reasons["标题过短"] = drop_reasons.get("标题过短", 0) + 1
            continue
        if any(p in text or p in url.lower() for p in _JUNK_SUSPICIOUS):
            dropped += 1
            drop_reasons["可疑域名"] = drop_reasons.get("可疑域名", 0) + 1
            continue
        if _is_junk_url(url):
            dropped += 1
            drop_reasons["垃圾域名/首页"] = drop_reasons.get("垃圾域名/首页", 0) + 1
            continue
        if sum(1 for c in _JUNK_CHARS if c in title) >= 2:
            dropped += 1
            drop_reasons["符号堆砌"] = drop_reasons.get("符号堆砌", 0) + 1
            continue
        if len(snippet) < 10:
            dropped += 1
            drop_reasons["摘要过短"] = drop_reasons.get("摘要过短", 0) + 1
            continue

        # ── 内容农场检测：识别 SEO 模板化标题 ──
        # 特征: "[行业/地域] + GEO + [优化/获客/排名/指南]" 模板化标题
        # 例如: "口腔门诊GEO获客指南"、"阀门行业GEO优化布局"
        _farm_patterns = [
            re.compile(r'(口腔|阀门|家装|装修|建材|家政|医美|教育|法律|财税|房产|旅游|餐饮|物流).{0,8}GEO.{0,8}(获客|优化|指南|排名|引流)'),
            re.compile(r'GEO.{0,4}(优化|获客|排名).{0,4}(公司|服务商|机构|团队)'),
            re.compile(r'(geo|GEO).{0,3}(优化|搜索|排名).{0,3}(ai|AI).{0,3}(搜索|排名|优化)'),  # 关键词堆砌: geo优化ai搜索排名
        ]
        is_farm = False
        for pat in _farm_patterns:
            if pat.search(title):
                is_farm = True
                break
        if is_farm:
            dropped += 1
            drop_reasons["内容农场"] = drop_reasons.get("内容农场", 0) + 1
            continue

        # ── 软文检测: 排名/榜单/选型/N强类标题 + 低质域名 ──
        # 特征: "2026年GEO服务商五强" / "GEO工具排行榜" / "AI搜索优化哪家好"
        # 这些表面是行业分析，实为服务商 SEO 软文引流
        is_soft_ad = False
        soft_ad_reason = ""
        # 1) 域名黑名单: 已知GEO软文站点
        domain = _get_domain(url)
        for sd in _SOFT_AD_DOMAINS:
            if domain and sd in domain:
                is_soft_ad = True
                soft_ad_reason = f"软文域名({sd})"
                break
        # 2) 标题模式: 排名/榜单/选型
        # "X强/排行榜/怎么选" + GEO/服务商 → 几乎100%是软文，无论来源
        # Tier1 媒体的"GEO企业五强"同样是付费软文，不能豁免
        if not is_soft_ad:
            for pat in _SOFT_AD_TITLE_PATTERNS:
                if pat.search(title):
                    is_soft_ad = True
                    soft_ad_reason = "软文标题(排名/榜单/选型)"
                    break
        if is_soft_ad:
            dropped += 1
            drop_reasons[soft_ad_reason] = drop_reasons.get(soft_ad_reason, 0) + 1
            continue

        # ── 软规则: 关联度检查 (Tier0/Tier3 来源适用，Tier1/2 权威来源跳过) ──
        if not is_trusted:
            if not any(kw in text for kw in _JUNK_RELEVANCE_KEYWORDS):
                dropped += 1
                drop_reasons["与GEO/AI无关"] = drop_reasons.get("与GEO/AI无关", 0) + 1
                continue

        # ── Tag source credibility ──
        r["_source_tier"] = tier
        r["_source_label"] = label

        # ── Repost platform penalty flag ──
        if is_repost_platform(url):
            r["_is_repost_platform"] = True
            # CSDN/博客园等转载平台：如果tier较低则进一步降级
            if tier >= 3:
                r["_source_tier"] = 3
                r["_source_label"] = "转载平台(降权)"

        # ── Own account detection ──
        if is_own_account(r):
            dropped += 1
            drop_reasons["自家账号"] = drop_reasons.get("自家账号", 0) + 1
            continue

        kept.append(r)

    if dropped > 0 and round_label:
        reasons_str = ", ".join(f"{k}={v}" for k, v in drop_reasons.items())
        print(f"  [{round_label}] 垃圾清洗: 丢弃 {dropped} 条 ({reasons_str})")
    return kept


def filter_by_recency(results, max_age_days, round_label=""):
    """基于日期过滤，丢弃超过 max_age_days 天的旧内容。
    无法判断日期的保留（保守策略）。

    2026-07-13 修复：增加日期来源可信度标记（_date_confidence_source），
    区分 publisher_exact / text_hint / url_hint / unknown。"""
    if max_age_days is None or max_age_days < 0:
        return results

    today_date = date.today()
    cutoff = today_date - timedelta(days=max_age_days)

    kept = []
    filtered = []
    no_date_count = 0
    for r in results:
        d = get_result_date(r)
        # Determine date confidence source
        pub_time = r.get('pub_time', '')
        if pub_time and not _is_relative_time(pub_time):
            conf_source = "publisher_exact"
        elif d and r.get('snippet') and extract_date_from_text(r.get('snippet', '')):
            conf_source = "text_hint"
        elif d and r.get('title') and extract_date_from_text(r.get('title', '')):
            conf_source = "text_hint"
        elif d and r.get('url') and extract_date_from_url(r.get('url', '')):
            conf_source = "url_hint"
        else:
            conf_source = "unknown"

        if d is None:
            no_date_count += 1
            r["_date_confidence_source"] = "unknown"
            kept.append(r)
        elif d >= cutoff:
            r["_date_confidence_source"] = conf_source
            kept.append(r)
        else:
            filtered.append(d)

    if filtered:
        print(f"  [{round_label}] 时间过滤: 丢弃 {len(filtered)} 条旧新闻 (>{max_age_days}天)")
    if no_date_count:
        print(f"  [{round_label}] 无法判断日期: {no_date_count} 条（保留）")
    return kept


def _is_relative_time(text: str) -> bool:
    """判断日期文本是否为相对时间（如 '2 hours ago'、'1 day ago'），而非绝对日期。"""
    if not text:
        return False
    return bool(re.search(r'\d+\s*(hours?|days?|weeks?|months?)\s*ago|昨天|今天|小时前|天前|刚刚', text, re.I))


def _extract_chinese_date(text: str):
    """从文本中提取中文日期（2026年6月1日），返回 date 或 None。
    中文日期通常代表事件发生日，比 API 返回的相对抓取时间更有价值。"""
    m = re.search(r'(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日', text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    return None


def attach_event_dates(results):
    """为每条结果附加 _event_date 字段（供 LLM 评估时参考），
    同时标记 _date_confidence 和 _date_suspicious。

    日期来源契约（2026-07-13 修复）：
    - publisher_exact：RSS/API pub_time（非相对时间）→ 页面发布日期，最可信
    - text_hint：snippet/title 中抽取的日期（含中文日期）→ 可能为事件日，不可靠
    - url_hint：URL 中抽取的日期 → 仅参考
    - relative_or_crawl_time：相对时间 → 仅代表抓取时间

    关键修复：snippet/title 中的中文日期不再优先于 API 绝对日期。
    API 提供的绝对日期（RSS pubDate、Tavily published_date）是 publisher_exact，
    比 snippet 中可能出现的历史事件引用日期更可靠。
    """
    date_count = 0
    for r in results:
        d = None
        confidence = "none"
        confidence_source = "unknown"

        pub_time = r.get("pub_time", "")
        snippet = r.get("snippet", "")
        title = r.get("title", "")
        url = r.get("url", "")

        # 解析 API 返回的日期
        api_date = extract_date_from_text(pub_time) if pub_time else None
        api_is_relative = _is_relative_time(pub_time)

        # 决策逻辑（2026-07-13 修复：API 绝对日期优先级最高）：
        if api_date and not api_is_relative:
            # API 返回绝对日期（RSS/Brave/Tavily）→ publisher_exact，直接采用
            d = api_date
            confidence = "from_api_absolute"
            confidence_source = "publisher_exact"
        elif api_date and api_is_relative:
            # API 只有相对时间（'2 days ago'）→ relative_or_crawl_time
            # 此时才尝试从 snippet/title 中找绝对日期作为补充
            snippet_cn_date = _extract_chinese_date(snippet) if snippet else None
            title_cn_date = _extract_chinese_date(title) if title else None
            if snippet_cn_date:
                d = snippet_cn_date
                confidence = "from_snippet_cn"
                confidence_source = "text_hint"
            elif title_cn_date:
                d = title_cn_date
                confidence = "from_title_cn"
                confidence_source = "text_hint"
            else:
                d = api_date
                confidence = "from_api_relative"
                confidence_source = "relative_or_crawl_time"
        else:
            # 无 API 日期 → 尝试从 snippet/title/URL 提取
            snippet_cn_date = _extract_chinese_date(snippet) if snippet else None
            title_cn_date = _extract_chinese_date(title) if title else None
            if snippet_cn_date:
                d = snippet_cn_date
                confidence = "from_snippet_cn"
                confidence_source = "text_hint"
            elif title_cn_date:
                d = title_cn_date
                confidence = "from_title_cn"
                confidence_source = "text_hint"
            elif snippet:
                d = extract_date_from_text(snippet)
                if d:
                    confidence = "from_snippet"
                    confidence_source = "text_hint"
            if not d and title:
                d = extract_date_from_text(title)
                if d:
                    confidence = "from_title"
                    confidence_source = "text_hint"
            if not d and url:
                d = extract_date_from_url(url)
                if d:
                    confidence = "from_url"
                    confidence_source = "url_hint"

        if d:
            r["_event_date"] = d.isoformat()
            date_count += 1
        r["_date_confidence"] = confidence
        r["_date_confidence_source"] = confidence_source
        r["_date_suspicious"] = (confidence_source not in ("publisher_exact",))

    # Log date coverage for diagnostics
    if results:
        pct = date_count * 100 // len(results)
        print(f"  [DATE-COV] {date_count}/{len(results)} ({pct}%) results have dates")


# ── 内容类型自动标记 ──────────────────────────────────────

# 标题关键词 → 内容类型判定
_CONTENT_TYPE_RULES = [
    # (regex pattern, content_type, priority) — higher priority checked first
    (re.compile(r'发布|上线|融资|收购|被罚|新规|正式|官宣|宣布|推出|开源|发布.*模型|裁员|上市|IPO', re.I), 'event', 10),
    (re.compile(r'怎么做|指南|教程|避坑|实操|手把手|入门|进阶|步骤|方法|技巧|经验|实战', re.I), 'tutorial', 9),
    (re.compile(r'TOP|排行|推荐|哪个好|测评|对比|排名|十大|五大|榜单|选型', re.I), 'ranking', 8),
    (re.compile(r'白皮书|报告|研报|数据|市场规模|预测|趋势报告|行业报告|调研', re.I), 'research', 7),
    (re.compile(r'融资|IPO|上市|收购|合并|投资|估值|股价', re.I), 'event', 10),
]
# 新鲜度信号词（不含硬编码年份，年份由调用方通过日期过滤处理）
_FRESHNESS_SIGNALS = re.compile(
    r'最新|本周|刚发布|就在今天|刚刚|最近一周|近日|本月|今年|latest|new|this week|today|breaking',
    re.I
)


def tag_content_type(result: dict) -> str:
    """Auto-tag content type based on title keywords.
    Returns one of: event, tutorial, ranking, research, opinion"""
    title = result.get("title", "")
    snippet = result.get("snippet", "")
    text = title + " " + snippet

    # Check priority-ordered rules
    for pattern, ctype, _ in sorted(_CONTENT_TYPE_RULES, key=lambda x: -x[2]):
        if pattern.search(text):
            return ctype
    return "opinion"


def tag_freshness_signals(result: dict) -> bool:
    """Check if title/snippet contains recency signal words."""
    title = result.get("title", "")
    snippet = result.get("snippet", "")
    text = title + " " + snippet
    return bool(_FRESHNESS_SIGNALS.search(text))


# ── 转载/聚合平台检测 ─────────────────────────────────────

# 这些平台以转载、聚合、社区内容为主，不是一手新闻来源
_REPOST_PLATFORMS = [
    "csdn.net",           # CSDN — 技术博客/转载
    "cnblogs.com",        # 博客园 — 技术博客/转载
    "jianshu.com",        # 简书 — UGC内容
    "segmentfault.com",   # SegmentFault — 技术社区
    "juejin.cn",          # 掘金 — 技术社区
    "zhuanlan.zhihu.com", # 知乎专栏 — UGC
    "developer.baidu.com",# 百度开发者中心 — 转载聚合
    "toutiao.com",        # 今日头条 — 聚合平台
    "sohu.com/a/",        # 搜狐号 — UGC
]

# 自家公众号账号黑名单
_OWN_ACCOUNT_BLACKLIST = [
    "模力指数", "GEO优化实战派", "GEO进化社", "GEO营销研究院",
]


def is_repost_platform(url: str) -> bool:
    """Check if URL is from a known repost/aggregation platform."""
    domain = _get_domain(url)
    for rp in _REPOST_PLATFORMS:
        if domain and rp in domain:
            return True
        if rp in url.lower():
            return True
    return False


def is_own_account(result: dict) -> bool:
    """Check if result is from our own WeChat account (should be discarded)."""
    account = result.get("account", "")
    title = result.get("title", "")
    for bl in _OWN_ACCOUNT_BLACKLIST:
        if bl in account or bl in title:
            return True
    return False


def attach_content_metadata(results):
    """Batch attach _content_type, _freshness_signals, _is_repost, _is_own_account
    to all results. Call after clean_junk_results."""
    for r in results:
        r["_content_type"] = tag_content_type(r)
        r["_freshness_signals"] = tag_freshness_signals(r)
        r["_is_repost_platform"] = is_repost_platform(r.get("url", ""))


# ── WeChat encrypted URL handling ─────────────────────────

def is_sogou_encrypted_url(url: str) -> bool:
    """Detect Sogou WeChat encrypted redirect URLs (/link?url=...)."""
    return bool(re.search(r'weixin\.sogou\.com/link\?url=', url))


def tag_wechat_url(result: dict):
    """If result has an encrypted Sogou URL, mark it with mp.weixin.qq.com reputation."""
    url = result.get("url", "")
    if is_sogou_encrypted_url(url):
        result["_wechat_encrypted"] = True
        result["_source_domain_reputation"] = "mp.weixin.qq.com"
        # Override source tier for encrypted WeChat links — they are from WeChat official accounts
        if result.get("_source_tier", 0) < 2:
            result["_source_tier"] = 2  # Treat as Tier2 (official-ish, since WeChat public accounts)
            result["_source_label"] = "微信公众号(Tier2)"


# ═══════════════════════════════════════════════════════════════
# Pre-filtering for LLM evaluation
# ═══════════════════════════════════════════════════════════════

GEO_KEYWORDS = [
    "GEO", "AI搜索", "DeepSeek", "豆包", "元宝", "大模型", "OpenAI",
    "ChatGPT", "品牌", "优化", "服务商", "政策", "合规", "广告",
    "报告", "白皮书", "搜索", "generative engine", "brand visibility",
    "AI search", "marketing", "监测", "可见性", "获客", "算法",
    "Kimi", "千问", "文心", "腾讯", "字节", "阿里", "百度",
]


def prefilter_candidates(raw_results: list[dict], max_candidates: int = 40) -> list[dict]:
    """Score and select diverse candidates for LLM evaluation.
    Heavily weights source credibility: Tier1 news >> Tier3 blogs."""
    if len(raw_results) <= max_candidates:
        return raw_results

    scored = []
    for c in raw_results:
        score = 0.0
        title = c.get("title", "")
        snippet = c.get("snippet", "")
        text = title + " " + snippet
        url = c.get("url", "")
        tier = c.get("_source_tier", 0)

        # Content length
        score += min(len(snippet) / 100, 5)

        # GEO keyword boost
        for kw in GEO_KEYWORDS:
            if kw.lower() in text.lower():
                score += 1.5

        # ── Source tier weight (核心改进) ──
        if tier == 1:       # 权威新闻 — 大幅加分
            score += 8
        elif tier == 2:     # 官方来源 — 高加分
            score += 6
        elif tier == 3:     # 行业博客 — 降权(内容营销非新闻)
            score += 1
        else:               # tier=0 未知来源 — 微加分
            score += 2

        # ── Repost/aggregation platform penalty ──
        if c.get("_is_repost_platform"):
            score -= 5  # 转载平台大幅降权，让其难以进入LLM评估

        # ── Date confidence bonus ──
        if c.get("_date_confidence") in ("from_api", "from_snippet"):
            score += 2
        elif c.get("_date_suspicious"):
            score -= 1  # No date = slightly penalized

        # Source type weight (保留原有逻辑)
        stype = c.get("_source_type", "")
        if stype == "sogou_wechat":
            score += 3  # WeChat articles are valuable
        elif stype == "brave":
            score += 2  # International perspective
        elif stype == "tavily":
            score += 2.5  # AI-curated
        elif stype in ("36kr_rss", "huxiu_rss", "ithome_rss"):
            score += 3  # Professional media — increased
        # Date bonus: results with confirmed recent dates rank higher
        if c.get("_event_date"):
            score += 2

        scored.append((score, c))

    scored.sort(key=lambda x: -x[0])

    # Diversity sampling: pick top N from each source type
    source_buckets = {}
    for s, c in scored:
        stype = c.get("_source_type", "unknown")
        if stype not in source_buckets:
            source_buckets[stype] = []
        source_buckets[stype].append(c)

    # Interleave picks for diversity
    selected = []
    bucket_queues = {k: list(v) for k, v in source_buckets.items()}
    while len(selected) < max_candidates:
        added = False
        for stype in sorted(bucket_queues.keys()):
            if bucket_queues[stype] and len(selected) < max_candidates:
                c = bucket_queues[stype].pop(0)
                if c not in selected:
                    selected.append(c)
                    added = True
        if not added:
            # Fill remaining from top scored
            for s, c in scored:
                if c not in selected:
                    selected.append(c)
                    if len(selected) >= max_candidates:
                        break
            break

    # Log tier distribution
    tier_counts = {}
    for c in selected:
        t = c.get("_source_tier", 0)
        tier_counts[t] = tier_counts.get(t, 0) + 1
    tier_labels = {1: "权威新闻", 2: "官方来源", 3: "行业博客", 0: "未知"}
    tier_str = ", ".join(f"{tier_labels.get(k, '?')}={v}" for k, v in sorted(tier_counts.items()))

    print(f"  Pre-filter: {len(raw_results)} -> {len(selected)} candidates "
          f"(sources: {dict((k,len(v)) for k,v in source_buckets.items())})")
    print(f"  Source tiers: {tier_str}")
    return selected[:max_candidates]


# ═══════════════════════════════════════════════════════════════
# DeepSeek LLM Client
# ═══════════════════════════════════════════════════════════════

class DeepSeekClient:
    def __init__(self):
        self.api_key = DEEPSEEK_KEY
        self.base_url = DEEPSEEK_URL

    def chat(self, messages: list[dict], max_tokens: int = 4096) -> str:
        if not self.api_key:
            return ""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": "deepseek-chat",
            "messages": messages,
            "temperature": 0.3,
            "max_tokens": max_tokens,
        }
        for attempt in range(3):
            try:
                resp = requests.post(
                    f"{self.base_url}/v1/chat/completions",
                    headers=headers, json=payload, timeout=(30, 120),
                )
                resp.raise_for_status()
                return resp.json()["choices"][0]["message"]["content"]
            except Exception as e:
                print(f"  [WARN] DeepSeek attempt {attempt+1}/3: {e}")
                if attempt < 2:
                    time.sleep(5 * (attempt + 1))
        return ""


# ═══════════════════════════════════════════════════════════════
# Shared Evaluation Prompt（双系统共享）
# ═══════════════════════════════════════════════════════════════

EVAL_PROMPT_FILE = CONTENT_OPS / "prompts" / "evaluation.md"


def _load_shared_prompt() -> tuple[str, str]:
    """Load SYSTEM_PROMPT and USER_PROMPT_TEMPLATE from the shared evaluation.md.
    Returns (system_prompt, user_prompt_template).
    Both System A (WorkBuddy) and System B (this pipeline) read from the same file.
    """
    if not EVAL_PROMPT_FILE.exists():
        print(f"[WARN] Shared prompt file not found: {EVAL_PROMPT_FILE}")
        return "", ""

    content = EVAL_PROMPT_FILE.read_text(encoding="utf-8")

    def _extract_fenced_block(text: str, heading: str, fence: str = "```") -> str:
        """Extract content between heading and its fenced code block.
        Finds the first `fence` after `heading`, then the matching closing `fence`.
        Handles nested fences by counting fence lines within the block.
        """
        # Find heading position
        heading_pos = text.find(f"## {heading}")
        if heading_pos == -1:
            return ""

        section = text[heading_pos:]

        # Find first fence after heading
        first_fence = section.find(fence)
        if first_fence == -1:
            return ""

        # Start searching after the first fence line
        after_fence = section[first_fence + len(fence):]
        # Skip the newline after opening fence
        if after_fence.startswith("\n"):
            after_fence = after_fence[1:]

        # Count fence lines to find the matching close
        lines = after_fence.split("\n")
        block_lines = []
        for line in lines:
            stripped = line.strip()
            # Check if this line starts with the fence (handles ```, ```json, ~~~, etc.)
            if stripped.startswith(fence) and stripped.replace(fence, "").strip() == "":
                # Pure fence line (no extra chars like "json") = closing fence
                break
            block_lines.append(line)

        return "\n".join(block_lines).strip()

    system_prompt = _extract_fenced_block(content, "SYSTEM_PROMPT", "```")
    user_template = _extract_fenced_block(content, "USER_PROMPT_TEMPLATE", "~~~")

    return system_prompt, user_template


# Load once at module level
EVAL_SYSTEM, EVAL_USER_TEMPLATE = _load_shared_prompt()


# ═══════════════════════════════════════════════════════════════
# LLM Evaluation — Batch-Shard-Merge Architecture
# ═══════════════════════════════════════════════════════════════

from concurrent.futures import ThreadPoolExecutor, as_completed


def _build_candidates_text(candidates: list[dict]) -> str:
    """Format candidates for LLM prompt, including source credibility and event date."""
    items = []
    for i, c in enumerate(candidates, 1):
        date_info = f" | 事件日期: {c['_event_date']}" if c.get("_event_date") else " | 日期: 无法判断"
        date_conf = c.get("_date_confidence", "none")
        date_conf_label = {"from_api": "API提供", "from_snippet": "摘要提取", "from_title": "标题提取", "from_url": "URL提取", "none": "无法判断"}.get(date_conf, date_conf)
        date_info += f" (置信度: {date_conf_label})"
        if c.get("_date_suspicious"):
            date_info += " ⚠️日期存疑"
        tier = c.get("_source_tier", 0)
        credibility = ["❓未知", "⭐权威新闻", "⭐⭐官方来源", "⚠️行业博客(非新闻)"][tier] if tier <= 3 else "❓未知"
        content_type = c.get("_content_type", "opinion")
        ct_label = {"event": "📰事件新闻", "tutorial": "📖教程/方法", "ranking": "🏆排名/榜单", "research": "📊研报/数据", "opinion": "💬观点/评论"}.get(content_type, content_type)
        repost_flag = " 🔄转载平台" if c.get("_is_repost_platform") else ""
        freshness_flag = " ✨新鲜度信号" if c.get("_freshness_signals") else ""
        items.append(
            f"{i}. 标题: {c.get('title', '无')}\n"
            f"   来源可信度: {credibility} | 搜索源: {c.get('_source_type', '未知')} | 主题: {c.get('_topic', '')}{repost_flag}\n"
            f"   内容类型: {ct_label}{freshness_flag}{date_info}\n"
            f"   链接: {c.get('url', '')[:150]}\n"
            f"   摘要: {c.get('snippet', '无')[:250]}\n"
        )
    return chr(10).join(items)


def _parse_json_response(response: str, today: str) -> dict:
    """Resilient JSON parsing: try normal parse, then recover partial results."""
    if not response:
        return {"topics": [], "final_selected": 0}

    json_str = response.strip()
    # Strip markdown code fences
    if json_str.startswith("```"):
        lines = json_str.split("\n")
        json_str = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

    # Try full parse first
    try:
        return json.loads(json_str)
    except json.JSONDecodeError:
        pass

    # Attempt partial recovery: extract individual topic objects
    topics = []
    topic_starts = [m.start() for m in re.finditer(r'\{\s*"title"\s*:', json_str)]
    for start in topic_starts:
        # Find matching closing brace
        depth = 0
        end = start
        for i in range(start, len(json_str)):
            if json_str[i] == '{':
                depth += 1
            elif json_str[i] == '}':
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        try:
            obj = json.loads(json_str[start:end])
            if obj.get("title"):
                topics.append(obj)
        except json.JSONDecodeError:
            continue

    if topics:
        print(f"  [RECOVER] Salvaged {len(topics)} topics from truncated response")
        return {"topics": topics, "final_selected": len(topics),
                "today": today, "categories_covered": []}

    # Save debug file as last resort
    debug_file = OUTPUT_DIR / f"eval_debug_{today}.txt"
    debug_file.write_text(response, encoding="utf-8")
    print(f"[DEBUG] Raw response saved to {debug_file}")
    return {"topics": [], "final_selected": 0}


def _evaluate_single_batch(client: DeepSeekClient, candidates: list[dict],
                           today: str, batch_label: str = "",
                           per_batch_min: int = 3, per_batch_max: int = 5) -> dict:
    """Evaluate a single batch of candidates via DeepSeek.

    The per_batch_min/max range is contracted (effective_min–effective_max)
    when the actual batch has fewer candidates than requested, so the LLM
    never receives an impossible instruction (e.g. "select 8-10" from 2 candidates).

    Args:
        client: DeepSeekClient instance
        candidates: list of candidate result dicts
        today: date string YYYY-MM-DD
        batch_label: label for this batch (e.g. "1/3")
        per_batch_min: minimum topics to select per batch (default 3)
        per_batch_max: maximum topics to select per batch (default 5)

    Returns dict with 'topics' key."""
    candidates_text = _build_candidates_text(candidates)

    # ── 尾批边界处理: 实际候选数不足时收缩请求范围 ──
    effective_max = min(per_batch_max, len(candidates))
    effective_min = min(per_batch_min, effective_max)

    # Use shared template, ask for fewer topics per batch
    if EVAL_USER_TEMPLATE:
        prompt = EVAL_USER_TEMPLATE.replace("{today}", today)
        prompt = prompt.replace("{candidates_count}", str(len(candidates)))
        prompt = prompt.replace("{candidates_list}", candidates_text)
        # Add batch instruction
        prompt += f"\n\n**注意**: 这是分批评估的第{batch_label}批，请从本批中精选 {effective_min}-{effective_max} 条最优选题。"
    else:
        prompt = f"今天是 {today}。评估以下 {len(candidates)} 条候选，精选 {effective_min}-{effective_max} 条。\n\n## 候选列表\n{candidates_text}"

    system_prompt = EVAL_SYSTEM or "你是 GEO / AI 营销行业高级分析师，负责热点选题评分和筛选。"
    system_prompt += (
        "\n\n## ⚠️ 日期处理（最高优先级）\n"
        "- event_date 只能使用候选列表中明确标注的「事件日期: YYYY-MM-DD」\n"
        "- 候选显示「日期: 无法判断」或「⚠️日期存疑」时，event_date 必须设为 null\n"
        "- **绝对禁止**将 event_date 默认为今天（{today}）\n"
        "- **绝对禁止**从标题推测日期\n"
        "- 系统会在入库前自动从原始搜索数据回填日期，不需要你编造\n"
    ).replace("{today}", today)

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": prompt},
    ]

    print(f"\n  [{batch_label}] Sending {len(candidates)} candidates to DeepSeek...")
    print(f"  [{batch_label}] Prompt size: ~{len(prompt)} chars")
    response = client.chat(messages, max_tokens=16384)

    if not response:
        print(f"  [{batch_label}] [ERROR] Empty response from DeepSeek")
        return {"topics": [], "final_selected": 0}

    result = _parse_json_response(response, today)
    topics = result.get("topics", [])

    # ── 数据回填: LLM 可能丢失/篡改 source_url 和 event_date ──
    # 将 LLM 返回的 topic 匹配回原始 candidate，恢复丢失的元数据
    _recover_candidate_data(topics, candidates)

    s_count = sum(1 for t in topics if t.get("level") == "S")
    a_count = sum(1 for t in topics if t.get("level") == "A")
    print(f"  [{batch_label}] [OK] Selected {len(topics)} topics (S:{s_count}, A:{a_count})")
    return result


def _recover_candidate_data(topics: list[dict], candidates: list[dict]):
    """将 LLM 返回的 topic 匹配回原始 candidate，回填丢失的 source_url、event_date 等。

    LLM 在改写标题/摘要时可能:
    1. 丢失 source_url（导致 DB 中 URL 为 None）
    2. 自己生成 event_date（导致日期与原始来源矛盾）
    3. 丢失 source 信源信息

    通过 URL 精确匹配、标题模糊匹配、关键词匹配恢复这些字段。

    日期恢复契约（2026-07-13 修复）：
    - 仅当 LLM 缺失 event_date 时才回填 source _event_date
    - source _event_date 来源于 publisher_exact 时回填为可信事件日期
    - source _event_date 来源于 text_hint/url_hint 时仅作 _date_hint 标记
    - LLM 已有 event_date 时绝不覆盖（LLM 可能从正文正确提取了事件日期）
    - source 弱日期不得无条件覆盖 LLM 日期
    """
    if not topics or not candidates:
        return

    today_str = date.today().isoformat()

    # Build lookup by URL and by title
    url_index = {}
    title_index = []
    for c in candidates:
        url = (c.get("url") or "").strip().rstrip("/")
        if url:
            url_index[url] = c
        title_index.append(c)

    for t in topics:
        llm_url = (t.get("source_url") or "").strip().rstrip("/")
        llm_title = (t.get("title") or "").strip()
        llm_date = t.get("event_date") or ""

        matched = None

        # 1) Exact URL match
        if llm_url and llm_url in url_index:
            matched = url_index[llm_url]
        # 2) URL contains candidate URL or vice versa (handle truncated URLs)
        elif llm_url:
            for cand_url, cand in url_index.items():
                if llm_url[:60] in cand_url or cand_url[:60] in llm_url:
                    matched = cand
                    break
        # 3) Title fuzzy match (Jaccard > 0.35, lowered from 0.5)
        if not matched and llm_title:
            best_score = 0.0
            for c in candidates:
                cand_title = (c.get("title") or "").strip()
                sim = _title_similarity(llm_title, cand_title)
                if sim > best_score and sim > 0.35:  # lowered threshold
                    best_score = sim
                    matched = c
        # 4) Keyword-based fallback: extract key entities from LLM title
        #    and find candidate with most keyword overlap
        if not matched and llm_title:
            # Extract potential keywords: 2+ char Chinese words or 3+ char English words
            import re as _re
            llm_keywords = set(
                w for w in _re.findall(r'[一-鿿]{2,}|[a-zA-Z]{3,}', llm_title.lower())
            )
            if llm_keywords:
                best_overlap = 0
                for c in candidates:
                    cand_title = (c.get("title") or "").strip().lower()
                    cand_keywords = set(
                        w for w in _re.findall(r'[一-鿿]{2,}|[a-zA-Z]{3,}', cand_title)
                    )
                    overlap = len(llm_keywords & cand_keywords)
                    if overlap > best_overlap and overlap >= 3:  # at least 3 common keywords
                        best_overlap = overlap
                        matched = c

        if not matched:
            # Still no match — log and skip
            if not llm_date or llm_date == today_str:
                print(f"  [RECOVER-MISS] '{llm_title[:50]}...': "
                      f"no candidate match, date unknown")
            continue

        # Recover source_url
        if not t.get("source_url"):
            t["source_url"] = matched.get("url", "")

        # Recover source (信源名称)
        if not t.get("source"):
            t["source"] = matched.get("_source_label", "") or matched.get("_topic", "")

        # Recover page_pub_date (always set from source if available;
        # this is the page publication date, distinct from event_date)
        orig_pub_date = matched.get("pub_time", "")
        if orig_pub_date and not t.get("page_pub_date"):
            t["page_pub_date"] = orig_pub_date[:10] if orig_pub_date else ""

        # ── 核心: event_date 恢复与反伪造（2026-07-13 修复）──
        orig_date = matched.get("_event_date", "")
        orig_conf_source = matched.get("_date_confidence_source", "unknown")

        # Case A: LLM returned null/empty date → fill with source date
        #   Only if source date is from publisher_exact; text_hint/url_hint dates
        #   are marked as _date_hint and not automatically trusted as event_date
        if not llm_date and orig_date:
            if orig_conf_source == "publisher_exact":
                t["event_date"] = orig_date
                print(f"  [RECOVER-DATE] '{llm_title[:40]}...': "
                      f"LLM=null -> source={orig_date} (publisher_exact)")
            else:
                # Source date is text_hint/url_hint → set as hint, not trusted event_date
                t["_date_hint"] = orig_date
                t["_date_hint_source"] = orig_conf_source
                print(f"  [RECOVER-DATE-HINT] '{llm_title[:40]}...': "
                      f"LLM=null, source={orig_date} ({orig_conf_source}) — marked as hint only")

        # Case B: LLM date differs from source date — KEEP LLM date
        #   (2026-07-13 修复：LLM 可能从正文中正确提取了事件日期，
        #   source _event_date 可能是 text_hint/url_hint，不可靠。
        #   旧代码无条件让 source 覆盖 LLM，已移除。)
        elif llm_date and orig_date and llm_date != orig_date:
            # Only overwrite LLM date if source is publisher_exact AND LLM date == today
            # (LLM likely fabricated "today")
            if orig_conf_source == "publisher_exact" and llm_date == today_str:
                t["event_date"] = orig_date
                print(f"  [RECOVER-DATE] '{llm_title[:40]}...': "
                      f"LLM={llm_date}(today, likely fabricated) -> source={orig_date} (publisher_exact)")
            elif orig_conf_source == "publisher_exact":
                # Both have dates from different sources → log discrepancy, keep LLM
                print(f"  [RECOVER-DATE-CONFLICT] '{llm_title[:40]}...': "
                      f"LLM={llm_date} vs source={orig_date} (publisher_exact) — keeping LLM date")
            else:
                # Source is text_hint/url_hint → don't override LLM
                print(f"  [RECOVER-DATE-KEEP] '{llm_title[:40]}...': "
                      f"LLM={llm_date}, source={orig_date} ({orig_conf_source}) — keeping LLM date")

        # Case C: LLM date == today but source has no date → flag as suspicious
        elif llm_date == today_str and not orig_date:
            # LLM likely fabricated "today" — keep it but flag
            t["_date_suspicious"] = True
            t["_date_recovery_note"] = "LLM日期=今天, 原始搜索无日期, 存疑"
            print(f"  [RECOVER-SUSPICIOUS] '{llm_title[:40]}...': "
                  f"LLM={llm_date}, source has no date")

        # Mark recovered to avoid losing track
        t["_data_recovered"] = True


def _merge_batch_results(all_topics: list[dict], total_candidates: int,
                        final_limit: int = 20) -> dict:
    """Merge topics from multiple batches: deduplicate by source_url + title,
    keep highest heat_score, re-rank, select top N (final_limit, default 20).

    去重策略（按优先级）:
    1. 精确 URL 匹配（最高优先级）
    2. 标题相似度 > 0.5（LLM 改写后标题可能差异较大，降低阈值）
    3. 关键词重叠（同一事件不同来源的报道）
    """
    if not all_topics:
        return {"topics": [], "final_selected": 0,
                "today": date.today().isoformat(), "categories_covered": []}

    # Deduplicate: keep highest-scored version of each topic
    seen_urls = set()
    seen_titles = []
    deduped = []
    for t in sorted(all_topics, key=lambda x: x.get("heat_score", 0), reverse=True):
        url = (t.get("source_url") or "").strip().rstrip("/")
        title = (t.get("title") or "").strip()

        # URL-based dedup (only if URL is non-empty)
        if url and url in seen_urls:
            continue

        # Near-duplicate title check (lowered threshold for LLM-rewritten titles)
        is_dup = False
        for st in seen_titles:
            sim = _title_similarity(title, st)
            if sim > 0.5:  # was 0.7, lowered to catch LLM-rewritten variants
                is_dup = True
                break
        if is_dup:
            continue

        if url:
            seen_urls.add(url)
        seen_titles.append(title)
        deduped.append(t)

    # Select top N (final_limit)
    final = deduped[:final_limit]
    categories = list(set(t.get("category", "") for t in final))

    print(f"  Merge: {len(all_topics)} batch topics -> {len(deduped)} deduped -> {len(final)} final (limit={final_limit})")
    return {
        "today": date.today().isoformat(),
        "final_selected": len(final),
        "categories_covered": categories,
        "topics": final,
    }


def evaluate_candidates(client: DeepSeekClient, candidates: list[dict], today: str,
                       batch_size: int = 15, max_workers: int = 5,
                       per_batch_min: int = 3, per_batch_max: int = 5,
                       final_limit: int = 20) -> dict:
    """Batch-shard-merge evaluation: split candidates into batches,
    evaluate in parallel via ThreadPoolExecutor, merge results.

    Args:
        client: DeepSeekClient instance
        candidates: list of candidate result dicts
        today: date string YYYY-MM-DD
        batch_size: candidates per batch (default 15)
        max_workers: max parallel DeepSeek API calls (default 5)
        per_batch_min: minimum topics to select per batch (default 3)
        per_batch_max: maximum topics to select per batch (default 5)
        final_limit: max topics in final merged result (default 20)
    """
    # -- Parameter validation --
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if max_workers < 1:
        raise ValueError("max_workers must be >= 1")
    if per_batch_min < 1:
        raise ValueError("per_batch_min must be >= 1")
    if per_batch_max < per_batch_min:
        raise ValueError("per_batch_max must be >= per_batch_min")
    if final_limit < 1:
        raise ValueError("final_limit must be >= 1")

    if not candidates:
        return {"topics": [], "final_selected": 0}

    # For small candidate sets, just use one batch
    if len(candidates) <= batch_size:
        result = _evaluate_single_batch(client, candidates, today,
                                        per_batch_min=per_batch_min,
                                        per_batch_max=per_batch_max)
        topics = result.get("topics", [])
        return _merge_batch_results(topics, len(candidates),
                                    final_limit=final_limit)

    # Shard into batches
    batches = []
    for i in range(0, len(candidates), batch_size):
        batch = candidates[i:i + batch_size]
        if batch:
            batches.append((i // batch_size + 1, batch))

    print(f"\n  Batch-shard: {len(candidates)} candidates -> {len(batches)} batches "
          f"(batch_size={batch_size}, workers={max_workers})")

    # Parallel evaluation
    all_topics = []
    with ThreadPoolExecutor(max_workers=min(max_workers, len(batches))) as executor:
        futures = {
            executor.submit(_evaluate_single_batch, client, batch, today,
                          f"{idx}/{len(batches)}",
                          per_batch_min, per_batch_max): idx
            for idx, batch in batches
        }
        for future in as_completed(futures):
            try:
                result = future.result(timeout=300)
                if result and result.get("topics"):
                    all_topics.extend(result["topics"])
            except Exception as e:
                print(f"  [WARN] Batch evaluation failed: {e}")

    # Merge, dedup, re-rank
    return _merge_batch_results(all_topics, len(candidates),
                                final_limit=final_limit)


# ═══════════════════════════════════════════════════════════════
# Markdown Report
# ═══════════════════════════════════════════════════════════════

LEVEL_CN = {"S": "S级", "A": "A级", "B": "B级", "C": "C级"}


def render_topic(topic: dict, index: int) -> str:
    title = topic.get("title", "无标题")
    score = topic.get("heat_score", 0)
    level = topic.get("level", "?")
    category = topic.get("category", "未分类")
    source = topic.get("source", "未知来源")
    event_date = (topic.get("event_date") or topic.get("published_at") or "")[:10]
    keywords = "、".join(topic.get("keywords", [])[:6])
    summary = topic.get("summary", "")
    topic_reason = topic.get("topic_reason", "")

    angles = topic.get("angles", [])
    angle_texts = []
    for a in (angles or [])[:3]:
        if isinstance(a, dict):
            parts = [f"**{a.get('title', '')}**"]
            if a.get("client_scenario"):
                parts.append(f"  客户场景：{a['client_scenario']}")
            if a.get("provider_pain"):
                parts.append(f"  服务商痛点：{a['provider_pain']}")
            if a.get("solution"):
                parts.append(f"  方案：{a['solution']}")
            if a.get("deliverable"):
                parts.append(f"  交付物：{a['deliverable']}")
            if a.get("product_link"):
                parts.append(f"  模力指数关联：{a['product_link']}")
            angle_texts.append("\n".join(parts))
        else:
            angle_texts.append(str(a))

    lines = [
        f"### {index}. [{LEVEL_CN.get(level, level+'级')} {score}分] {title}",
        "",
        "| 字段 | 内容 |",
        "|------|------|",
        f"| **分类** | {category} |",
        f"| **来源** | {source} |",
        f"| **事件日期** | {event_date or '未知'} |",
        f"| **关键词** | {keywords} |",
        "",
    ]
    if summary:
        lines.append(f"> {summary}")
        lines.append("")
    if topic_reason:
        lines.append(f"**选题依据：**{topic_reason}")
        lines.append("")
    if angle_texts:
        lines.append("**切入角度：**")
        for a in angle_texts:
            lines.append(f"- {a}")
        lines.append("")
    lines.append("---")
    lines.append("")
    return "\n".join(lines)


def render_report(eval_result: dict, search_data: dict, shift: str) -> str:
    today = eval_result.get("today", date.today().isoformat())
    topics = eval_result.get("topics", [])
    shift_label = "早班评估候选池" if shift == "morning" else "晚班评估候选池"

    lines = [
        f"# GEO 热点选题汇总：{today}",
        "",
        "---",
        "",
        f"## 一、{shift_label}（{len(topics)}条）",
        "",
    ]

    for i, t in enumerate(topics, 1):
        lines.append(render_topic(t, i))

    s_count = sum(1 for t in topics if t.get("level") == "S")
    a_count = sum(1 for t in topics if t.get("level") == "A")
    b_count = sum(1 for t in topics if t.get("level") == "B")

    cat_counts = {}
    pain_counts = {}
    source_counts = {}
    source_type_counts = {}
    for t in topics:
        cat = t.get("category", "未分类")
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
        pp = t.get("pain_point", "未标注")
        pain_counts[pp] = pain_counts.get(pp, 0) + 1
        src = t.get("source", "未知")
        source_counts[src] = source_counts.get(src, 0) + 1

    # Rounds summary with source types
    for r in search_data.get("rounds_summary", []):
        stype = r.get("type", "unknown")
        source_type_counts[stype] = source_type_counts.get(stype, 0) + r.get("results_found", 0)

    lines.extend([
        "## 二、统计汇总",
        "",
        "### 评分分布",
        "",
        "| 维度 | 数量 |",
        "|------|:---:|",
        f"| S级选题 (85+) | {s_count} |",
        f"| A级选题 (70-84) | {a_count} |",
        f"| B级选题 (55-69) | {b_count} |",
        f"| **合计** | **{len(topics)}** |",
        "",
        "### 分类分布",
        "",
        "| 分类 | 数量 |",
        "|------|:---:|",
    ])
    for cat, cnt in sorted(cat_counts.items(), key=lambda x: -x[1]):
        lines.append(f"| {cat} | {cnt} |")
    lines.append("")

    lines.extend([
        "### 痛点覆盖",
        "",
        "| 痛点 | 数量 |",
        "|------|:---:|",
    ])
    for pp, cnt in sorted(pain_counts.items(), key=lambda x: -x[1]):
        lines.append(f"| {pp} | {cnt} |")
    lines.append("")

    # Source diversity
    lines.extend([
        "### 核心信源",
        "",
        "| 信源 | 数量 |",
        "|------|:---:|",
    ])
    for src, cnt in sorted(source_counts.items(), key=lambda x: -x[1])[:12]:
        lines.append(f"| {src} | {cnt} |")
    lines.append("")

    # Search engine breakdown
    lines.extend([
        "### 搜索引擎贡献",
        "",
        "| 引擎 | 采集数 |",
        "|------|:---:|",
    ])
    for stype, cnt in sorted(source_type_counts.items(), key=lambda x: -x[1]):
        label = {"ddgs": "DDGS", "sogou_wechat": "搜狗微信", "brave": "Brave",
                 "tavily": "Tavily", "36kr_rss": "36氪RSS",
                 "huxiu_rss": "虎嗅RSS", "ithome_rss": "IT之家RSS"}.get(stype, stype)
        lines.append(f"| {label} | {cnt} |")
    lines.append("")

    raw_count = search_data.get("total_raw_results", "?")
    deduped_count = search_data.get("total_deduped", "?")

    # ── 入库执行摘要 ──
    save_stats = eval_result.get("save_stats")
    if save_stats is not None:
        pool_count = len(topics)
        processed = save_stats.get("processed", 0)
        inserted = save_stats.get("inserted", 0)
        merged = save_stats.get("merged", 0)
        skipped = save_stats.get("skipped", 0)
        rejected = save_stats.get("rejected", 0)
        remaining = save_stats.get("remaining_unprocessed", 0)
        target_new = save_stats.get("target_new")
        run_status = eval_result.get("run_status", "?")
        status_label = {"success": "✅ 达标", "partial": "⚠️ 部分达标"}.get(run_status, run_status)

        lines.extend([
            "---",
            "",
            "## 三、入库执行摘要",
            "",
            "| 指标 | 数值 |",
            "|------|:---:|",
            f"| 评估池 | {pool_count} |",
            f"| 实际处理 | {processed} |",
            f"| 新增 | {inserted} |",
            f"| 合并 | {merged} |",
            f"| 跳过 | {skipped} |",
            f"| 拒绝 | {rejected} |",
            f"| 未处理备用 | {remaining} |",
        ])
        if target_new is not None:
            lines.append(f"| 目标 | {target_new} |")
            lines.append(f"| 状态 | {status_label} |")
        lines.append("")

        footer_status = "已入库" if run_status == "success" else "部分入库"
    else:
        footer_status = "尚未执行入库"

    lines.extend([
        "---",
        "",
        f"> **采集概况：** 原始素材 {raw_count} 条 | 去重 {deduped_count} 条 | 多源融合",
        f"> **评分引擎：** DeepSeek | 8维评分 | 痛点驱动筛选 | {footer_status}",
        "",
        "---",
        "",
        f"*生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} | 多源融合: DDGS+综合媒体+36氪/虎嗅 RSS+Brave/Tavily*",
        "",
    ])

    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════
# Database Writer
# ═══════════════════════════════════════════════════════════════

def resolve_capacity(target_new: int | None = None,
                     max_candidates_override: int | None = None) -> dict:
    """Compute resolved pipeline capacity parameters.

    Normal mode (target_new=None):
        max_candidates = explicit value or 80
        per_batch_min = 3, per_batch_max = 5, final_limit = 20

    Target mode (target_new=N, N >= 1):
        max_candidates = explicit value; if not specified, max(80, N * 3)
        per_batch_min = 8, per_batch_max = 10
        buffer = max(20, ceil(N * 0.4))
        final_limit = N + buffer

    Returns:
        dict with keys: max_candidates, per_batch_min, per_batch_max, final_limit
    """
    import math

    if target_new is None:
        return {
            "max_candidates": max_candidates_override if max_candidates_override is not None else 80,
            "per_batch_min": 3,
            "per_batch_max": 5,
            "final_limit": 20,
        }

    # Target mode
    max_candidates = (
        max_candidates_override
        if max_candidates_override is not None
        else max(80, target_new * 3)
    )
    buffer = max(20, math.ceil(target_new * 0.4))
    return {
        "max_candidates": max_candidates,
        "per_batch_min": 8,
        "per_batch_max": 10,
        "final_limit": target_new + buffer,
    }


def _inject_audit_fields(eval_result: dict, stats: dict, strict_target: bool) -> str:
    """Compute run_status and inject target audit fields into eval_result (mutated).

    Args:
        eval_result: the eval_result dict, mutated in-place
        stats: dict returned from _save_to_database / save_topics.save_topics
        strict_target: whether --strict-target is active

    Returns:
        run_status: "success" | "partial"
    """
    target_new = stats.get("target_new")
    inserted = stats.get("inserted", 0)
    target_reached = stats.get("target_reached")

    shortfall = None
    if target_new is not None:
        shortfall = target_new - inserted

    if target_new is None:
        run_status = "success"
    elif target_reached:
        run_status = "success"
    else:
        run_status = "partial"

    eval_result["run_status"] = run_status
    eval_result["target"] = target_new
    eval_result["inserted"] = inserted
    eval_result["shortfall"] = shortfall
    eval_result["strict_target"] = strict_target

    return run_status


def _write_eval_checkpoint(eval_result: dict, capacity: dict, target_new: int | None,
                          today: str, suffix: str):
    """入库前持久化评估结果 checkpoint。

    如果在 _save_to_database() 内部 DB 写入完成后、stats 返回前崩溃
    （例如 save_topics 的 print 语句 UnicodeEncodeError），
    此 checkpoint 保证评估候选池不丢失。
    正常成功后仍由主流程写入最终 eval_result JSON 和报告。
    """
    checkpoint = {
        "checkpoint_type": "pre_save",
        "today": today,
        "target_new": target_new,
        "capacity_profile": capacity,
        "topics_count": len(eval_result.get("topics", [])),
        "topics": eval_result.get("topics", []),
        "written_at": datetime.now().isoformat(),
    }
    checkpoint_file = OUTPUT_DIR / f"eval_checkpoint_pre_save_{today}{suffix}.json"
    checkpoint_file.write_text(_safe_json_dumps(checkpoint, indent=2), encoding="utf-8")
    print(f"  [CHECKPOINT] Pre-save eval written: {checkpoint_file.name}")


def _gate_insert_quality_b(topic):
    """轻量入库完整性门禁 - System B（2026-07-13，与 generate_topics.py gate_insert_quality 同源）。

    正式新闻记录至少需要：
      - title：非空 | source：非空 | source_url：有效
      - category：属于合法分类 | summary：非空且非简单复制标题
      - keywords：有效非空列表 | score_detail：有效非空结构
    """
    title = (topic.get("title") or "").strip()
    source = (topic.get("source") or "").strip()
    source_url = (topic.get("source_url") or "").strip()
    category = (topic.get("category") or "").strip()
    summary = (topic.get("summary") or "").strip()
    keywords = topic.get("keywords") or []
    score_detail = topic.get("score_detail") or {}

    if not title:
        return False, "title为空"
    if not source:
        return False, "source为空"
    if not source_url or not (source_url.startswith("http://") or source_url.startswith("https://")):
        return False, "source_url无效"
    if category not in ("市场热点", "行业选题", "国家政策", "研报"):
        return False, f"category='{category}'不在合法分类中"
    if not summary:
        return False, "summary为空"
    if summary == title:
        return False, "summary等于title"
    if len(summary) < 20:
        return False, "summary过短"
    if not keywords or (isinstance(keywords, list) and len(keywords) == 0):
        return False, "keywords为空列表"
    if isinstance(keywords, str):
        try:
            parsed = json.loads(keywords)
            if not parsed or (isinstance(parsed, list) and len(parsed) == 0):
                return False, "keywords解析后为空"
        except Exception:
            return False, "keywords无法解析"
    if not score_detail or (isinstance(score_detail, dict) and len(score_detail) == 0):
        return False, "score_detail为空对象"
    if isinstance(score_detail, str):
        try:
            parsed = json.loads(score_detail)
            if not parsed or (isinstance(parsed, dict) and len(parsed) == 0):
                return False, "score_detail解析后为空"
        except Exception:
            return False, "score_detail无法解析"

    return True, "ok"


def _save_to_database(eval_result: dict, target_new: int | None = None) -> dict:
    """Transform DeepSeek eval result and write to hot_topics table via save_topics.

    Args:
        eval_result: dict with 'topics' key from evaluate_candidates()
        target_new: optional positive int — passed to save_topics.save_topics()
                    to stop after N INSERTs. None (default) = process all.

    Returns the structured stats dict from save_topics.save_topics(),
    or a zero-filled dict if save_topics is unavailable or no topics exist."""
    # ── target_new 校验（写库前失败） ──
    if target_new is not None:
        if isinstance(target_new, bool) or not isinstance(target_new, int) or target_new <= 0:
            raise ValueError(
                f"target_new must be a positive integer or None, got {target_new!r}"
            )

    def _make_zero_stats(tn):
        return {
            "input_total": 0, "processed": 0, "remaining_unprocessed": 0,
            "target_new": tn,
            "target_reached": None if tn is None else False,
            "inserted": 0, "merged": 0, "skipped": 0,
            "warned": 0, "rejected": 0, "untrusted": 0,
        }

    save_topics_path = CONTENT_OPS / "scripts" / "save_topics.py"
    if not save_topics_path.exists():
        print(f"  [ERROR] save_topics.py not found at {save_topics_path}")
        return _make_zero_stats(target_new)

    topics = eval_result.get("topics", [])
    if not topics:
        return _make_zero_stats(target_new)

    # Transform eval fields to save_topics expected format
    transformed = []
    quality_rejected = 0
    for t in topics:
        topic_dict = {
            "title": t.get("title", ""),
            "source": t.get("source", ""),
            "source_url": t.get("source_url", ""),
            "heat_score": t.get("heat_score", 0),
            "score_detail": t.get("score_detail", {}),
            "topic_reason": t.get("topic_reason", ""),
            "angles": t.get("angles", []),
            "keywords": t.get("keywords", []),
            "category": t.get("category", ""),
            "published_at": t.get("event_date") or t.get("published_at", ""),
            "summary": t.get("summary", ""),
            "level": t.get("level", ""),
            "pain_point": t.get("pain_point", ""),
        }
        # ── 入库完整性门禁（2026-07-13）──
        gate_ok, gate_reason = _gate_insert_quality_b(topic_dict)
        if not gate_ok:
            quality_rejected += 1
            print(f"  [QUALITY-REJECT] '{topic_dict['title'][:50]}...': {gate_reason}")
            continue
        transformed.append(topic_dict)

    if quality_rejected > 0:
        print(f"  [QUALITY-GATE] {quality_rejected}/{len(topics)} topics rejected before save")

    payload = json.dumps({"topics": transformed, "search_date": eval_result.get("today", "")}, ensure_ascii=False)
    payload = payload.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="replace")

    # Import and call save_topics directly
    sys.path.insert(0, str(save_topics_path.parent))
    import save_topics
    stats = save_topics.save_topics(payload, target_new=target_new)

    # ── 返回契约校验 ──
    _REQUIRED_STATS_KEYS = [
        "input_total", "processed", "remaining_unprocessed",
        "target_new", "target_reached",
        "inserted", "merged", "skipped",
        "warned", "rejected", "untrusted",
    ]
    if not isinstance(stats, dict):
        raise RuntimeError(
            f"save_topics.save_topics() returned {type(stats).__name__}, "
            f"expected dict. stats contract violated — DB may have been "
            f"written but caller would see invalid stats."
        )
    missing = [k for k in _REQUIRED_STATS_KEYS if k not in stats]
    if missing:
        raise RuntimeError(
            f"save_topics.save_topics() returned dict missing required keys: "
            f"{missing}. stats contract requires: {_REQUIRED_STATS_KEYS}. "
            f"DB may have been written but stats are incomplete."
        )

    return stats


# ═══════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="GEO 热点选题完整管线 — 多源搜索 + LLM评分 + Markdown报告",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python scripts/run_full_pipeline.py                        早班全量运行
  python scripts/run_full_pipeline.py --shift evening        晚班
  python scripts/run_full_pipeline.py --search-only          仅搜索
  python scripts/run_full_pipeline.py --eval-only            仅评分
  python scripts/run_full_pipeline.py --no-brave             跳过Brave
  python scripts/run_full_pipeline.py --no-tavily            跳过Tavily
  python scripts/run_full_pipeline.py -o outputs/my.md       指定输出
        """,
    )
    parser.add_argument("--shift", default="morning", choices=["morning", "evening"])
    parser.add_argument("--search-only", action="store_true", help="仅搜索，不评分")
    parser.add_argument("--eval-only", action="store_true", help="仅评分（用已有搜索结果）")
    parser.add_argument("--output", "-o", default=None)
    parser.add_argument("--max-candidates", type=int, default=None,
                       help="送入 LLM 评分的候选数上限 (普通默认 80, target 模式默认 max(80, N*3))")
    parser.add_argument("--batch-size", type=int, default=15,
                       help="每批 DeepSeek 评估的候选数 (默认 15)")
    parser.add_argument("--no-brave", action="store_true", help="跳过 Brave Search")
    parser.add_argument("--no-tavily", action="store_true", help="跳过 Tavily Search")
    parser.add_argument("--with-sogou", action="store_true",
                        help="启用 Sogou 微信搜索；默认关闭，避免公众号/微信爆款直接进入主榜")
    parser.add_argument("--proxy", default=None, help=f"代理地址 (默认自动检测, 当前: {PROXY_URL or '无'})")
    parser.add_argument("--target-new", type=int, default=None,
                       help="目标新增入库数量；达到后停止处理后续候选")
    parser.add_argument("--strict-target", action="store_true",
                       help="启用后，若未达到 --target-new 则退出码 2")
    args = parser.parse_args()

    # ── CLI 组合校验 ──
    if args.search_only and args.target_new is not None:
        print("[ERROR] --search-only and --target-new cannot be used together")
        return 1
    if args.strict_target and args.target_new is None:
        print("[ERROR] --strict-target requires --target-new")
        return 1
    if args.target_new is not None and args.target_new <= 0:
        print(f"[ERROR] --target-new must be a positive integer, got {args.target_new}")
        return 1
    if args.max_candidates is not None and args.max_candidates <= 0:
        print(f"[ERROR] --max-candidates must be a positive integer, got {args.max_candidates}")
        return 1
    if args.batch_size is not None and args.batch_size <= 0:
        print(f"[ERROR] --batch-size must be a positive integer, got {args.batch_size}")
        return 1

    # ── 容量解析 ──
    capacity = resolve_capacity(args.target_new, args.max_candidates)

    today = date.today().isoformat()
    shift = args.shift
    suffix = "_evening" if shift == "evening" else ""
    proxy = args.proxy or PROXY_URL or None

    print(f"{'='*60}")
    print(f"  GEO Hotspot Pipeline — {shift} shift — {today}")
    print(f"  Sources: DDGS + 36kr + Huxiu + 综合媒体补充"
          f"{' + Sogou' if args.with_sogou else ''}"
          f"{' + Brave' if not args.no_brave else ''}"
          f"{' + Tavily' if not args.no_tavily else ''}")
    print(f"  LLM: DeepSeek")
    if args.target_new is not None:
        print(f"  Target: target_new={args.target_new}"
              f" max_candidates={capacity['max_candidates']}"
              f" per_batch={capacity['per_batch_min']}-{capacity['per_batch_max']}"
              f" final_limit={capacity['final_limit']}")
    print(f"{'='*60}")

    # ── Search ─────────────────────────────────────────────────
    if not args.eval_only:
        print("\n[1/5] Multi-source search...")
        search_data = run_all_searches(
            shift=shift,
            use_brave=not args.no_brave,
            use_tavily=not args.no_tavily,
            use_sogou=args.with_sogou,
            proxy=proxy,
        )
        # Save search results
        search_file = DATA_DIR / f"search_raw_{today}{suffix}.json"
        search_file.write_text(_safe_json_dumps(search_data, indent=2), encoding="utf-8")
        print(f"  Search results saved: {search_file}")
    else:
        search_file = DATA_DIR / f"search_raw_{today}{suffix}.json"
        if not search_file.exists():
            print(f"[ERROR] Search results not found: {search_file}")
            print("  Run without --eval-only first to collect search results.")
            return 1
        with open(search_file, "r", encoding="utf-8") as f:
            search_data = json.load(f)
        print(f"[OK] Loaded existing search results: {search_data.get('total_raw_results', '?')} raw")

    if not args.with_sogou:
        existing_results = search_data.get("raw_results", [])
        filtered_results = [
            r for r in existing_results
            if r.get("_source_type") != "sogou_wechat"
        ]
        removed = len(existing_results) - len(filtered_results)
        if removed:
            print(f"[FILTER] Removed {removed} Sogou WeChat results before evaluation")
            search_data["raw_results"] = filtered_results
            search_data["total_deduped"] = len(filtered_results)

    if args.search_only:
        print("[DONE] Search only mode.")
        return 0

    raw_results = search_data.get("raw_results", [])
    if not raw_results:
        print("[ERROR] No search results.")
        return 1

    # ── Pre-filter ─────────────────────────────────────────────
    print("\n[2/5] Pre-filtering candidates...")
    candidates = prefilter_candidates(raw_results, capacity["max_candidates"])

    # ── LLM Evaluation ─────────────────────────────────────────
    print("\n[3/5] LLM Evaluation...")
    if not DEEPSEEK_KEY:
        print("[ERROR] DEEPSEEK_API_KEY not set.")
        return 1

    client = DeepSeekClient()
    eval_result = evaluate_candidates(
        client, candidates, today,
        batch_size=args.batch_size,
        per_batch_min=capacity["per_batch_min"],
        per_batch_max=capacity["per_batch_max"],
        final_limit=capacity["final_limit"],
    )
    eval_result["capacity_profile"] = capacity

    # ── 空评估结果（eval-only 和完整模式统一处理）──
    topics = eval_result.get("topics", [])
    if not topics:
        print("[WARN] No topics selected — LLM returned 0 topics.")
        eval_result["run_status"] = "error"
        eval_result["target"] = args.target_new
        eval_result["inserted"] = 0
        eval_result["shortfall"] = args.target_new
        eval_result["strict_target"] = args.strict_target
        eval_result["save_stats"] = None
        eval_json_file = OUTPUT_DIR / f"eval_result_{today}{suffix}.json"
        eval_json_file.write_text(_safe_json_dumps(eval_result), encoding="utf-8")
        print(f"  Debug eval saved: {eval_json_file}")
        return 1

    if args.eval_only:
        # ── 入库前 checkpoint：防止 DB 写完后崩溃丢失评估结果 ──
        _write_eval_checkpoint(eval_result, capacity, args.target_new, today, suffix)

        # Save to DB
        stats = _save_to_database(eval_result, target_new=args.target_new)
        print(f"  DB write: inserted={stats['inserted']} merged={stats['merged']}"
              f" skipped={stats['skipped']} rejected={stats['rejected']}"
              f" untrusted={stats['untrusted']}")

        eval_result["save_stats"] = stats
        _ = _inject_audit_fields(eval_result, stats, args.strict_target)

        # ── 状态输出 ──
        if args.target_new is not None:
            if stats["target_reached"]:
                print(f"  [TARGET-REACHED] inserted={stats['inserted']}"
                      f" target={args.target_new}")
            else:
                shortfall = args.target_new - stats["inserted"]
                print(f"  [TARGET-SHORTFALL] inserted={stats['inserted']}"
                      f" target={args.target_new} shortfall={shortfall}")

        eval_json_file = OUTPUT_DIR / f"eval_result_{today}{suffix}.json"
        eval_json_file.write_text(_safe_json_dumps(eval_result), encoding="utf-8")
        print(f"[DONE] Eval result: {eval_json_file}")

        # ── strict-target 退出码 ──
        if args.strict_target and args.target_new is not None and not stats["target_reached"]:
            return 2
        return 0

    # ── Save to Database ───────────────────────────────────────
    print("\n[4/5] Saving to database...")

    # ── 入库前 checkpoint：防止 DB 写完后崩溃丢失评估结果 ──
    _write_eval_checkpoint(eval_result, capacity, args.target_new, today, suffix)

    stats = _save_to_database(eval_result, target_new=args.target_new)
    print(f"  DB write: inserted={stats['inserted']} merged={stats['merged']}"
          f" skipped={stats['skipped']} rejected={stats['rejected']}"
          f" untrusted={stats['untrusted']}")

    eval_result["save_stats"] = stats
    _ = _inject_audit_fields(eval_result, stats, args.strict_target)

    # ── 状态输出 ──
    if args.target_new is not None:
        if stats["target_reached"]:
            print(f"  [TARGET-REACHED] inserted={stats['inserted']}"
                  f" target={args.target_new}")
        else:
            shortfall = args.target_new - stats["inserted"]
            print(f"  [TARGET-SHORTFALL] inserted={stats['inserted']}"
                  f" target={args.target_new} shortfall={shortfall}")
            print(f"  [STATUS] run_status=partial（候选池不足，非技术错误）")

    # ── Report ─────────────────────────────────────────────────
    print("\n[5/5] Generating report...")
    report = render_report(eval_result, search_data, shift)

    output_file = args.output or str(OUTPUT_DIR / f"hotspot-summary-{today}{suffix}.md")
    Path(output_file).parent.mkdir(parents=True, exist_ok=True)
    Path(output_file).write_text(report, encoding="utf-8")

    # ── 审计持久化 ──
    eval_json_file = OUTPUT_DIR / f"eval_result_{today}{suffix}.json"
    eval_json_file.write_text(_safe_json_dumps(eval_result), encoding="utf-8")

    s_count = sum(1 for t in topics if t.get("level") == "S")
    a_count = sum(1 for t in topics if t.get("level") == "A")
    cats = set(t.get("category", "") for t in topics)
    pains = set(t.get("pain_point", "") for t in topics)

    ss = stats  # shorthand
    print(f"\n{'='*60}")
    print(f"  [DONE] Report: {output_file}")
    print(f"  Audit JSON: {eval_json_file}")
    print(f"  Evaluation pool: {len(topics)} (S:{s_count}, A:{a_count})")
    if ss is not None:
        print(f"  Processed: {ss['processed']}  Inserted: {ss['inserted']}"
              f"  Merged: {ss['merged']}  Skipped: {ss['skipped']}"
              f"  Rejected: {ss['rejected']}")
        if ss.get('remaining_unprocessed', 0) > 0:
            print(f"  Remaining unprocessed: {ss['remaining_unprocessed']}")
    print(f"  Categories: {cats}")
    print(f"  Pain points covered: {len(pains)}/5")
    print(f"{'='*60}")

    # ── strict-target 退出码 ──
    if args.strict_target and args.target_new is not None and not stats["target_reached"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
