#!/usr/bin/env python3
"""
热点选题搜索脚本 - 替代 LLM 驱动的搜索
用 Python 直接做 HTTP 搜索，保证每轮都执行，不会偷懒。

使用方式:
  # 早班（12轮：10轮 WebSearch + 2轮 Sogou微信搜索）
  python scripts/hot_topic_search.py --shift morning

  # 晚班（10轮：8轮 WebSearch + 2轮 Sogou微信搜索）
  python scripts/hot_topic_search.py --shift evening

  # 元宝WSA 扩召回实验（默认 standard 不变；expanded 追加 WSA 扩召回轮）
  python scripts/hot_topic_search.py --shift morning --wsa-profile expanded

输出:
  data/search_raw_YYYYMMDD[_evening].json  - 原始搜索结果
  data/search_log_YYYYMMDD[_evening].json  - 搜索日志
"""

import sys
import os
import re
import json
import time
import random
import argparse
import requests
from datetime import datetime, date, timedelta
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor, as_completed
import subprocess
import shutil

# 加载 .env（含 TENCENTCLOUD_SECRET_ID/KEY 等），让搜索脚本能读到环境变量
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# 关闭输出缓冲，确保实时看到进展
sys.stdout.reconfigure(line_buffering=True) if hasattr(sys.stdout, 'reconfigure') else None

# 项目根目录
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")

# 微信增强搜索（node + cheerio）所用的 node 可执行文件路径
# 部署时通过环境变量 NODE_BIN 指定；本地默认 "node"（需在 PATH 或显式指定）
NODE_BIN = os.environ.get("NODE_BIN", "node")
NODE_BIN = os.environ.get("NODE_BIN", "node")

# ─── 搜索工具 ───────────────────────────────────────────

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
]

REQUESTS_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
}


def _random_ua():
    return random.choice(USER_AGENTS)


def search_web_ddgs(query, max_results=10, timelimit=None):
    """使用 DuckDuckGo 进行网页搜索 (ddgs 库)"""
    try:
        from ddgs import DDGS
        kwargs = {"max_results": max_results}
        if timelimit:
            kwargs["timelimit"] = timelimit  # d, w, m, y
        results = list(DDGS().text(query, **kwargs))
        return [
            {
                "title": r.get("title", ""),
                "url": r.get("href", ""),
                "snippet": r.get("body", "")
            }
            for r in results
        ]
    except Exception as e:
        print(f"  [WARN] DDGS search failed for '{query[:50]}...': {e}")
        return []


# ─── 日期提取与过滤 ──────────────────────────────────────

def _resolve_base_datetime(base_datetime=None):
    if isinstance(base_datetime, datetime):
        return base_datetime
    if isinstance(base_datetime, date):
        return datetime.combine(base_datetime, datetime.now().time())
    return datetime.now()


def extract_date_from_text(text, base_datetime=None):
    """从文本中提取日期，返回 datetime 对象或 None。
    支持格式: 2026-07-05, 2026年7月5日, July 5 2026, 2 days ago 等"""
    import re
    if not text:
        return None

    base_dt = _resolve_base_datetime(base_datetime)
    today = base_dt.date()

    # "X days ago" / "X hours ago" / "X小时前" / "昨天" / "今天"
    ago_patterns = [
        (re.compile(r'(\d+)\s*(?:minutes?|mins?)\s*ago', re.I), 'minutes'),
        (re.compile(r'(\d+)\s*(?:hours?|hrs?)\s*ago', re.I), 'hours'),
        (re.compile(r'(\d+)\s*days?\s*ago', re.I), 'days'),
        (re.compile(r'(\d+)\s*weeks?\s*ago', re.I), 'weeks'),
        (re.compile(r'(\d+)\s*months?\s*ago', re.I), 'months'),
        (re.compile(r'(\d+)\s*分钟前'), 'minutes'),
        (re.compile(r'(\d+)\s*小时(?:前)?'), 'hours'),
        (re.compile(r'(\d+)\s*天前'), 'days'),
        (re.compile(r'(\d+)\s*周前'), 'weeks'),
        (re.compile(r'昨天'), 'yesterday'),
        (re.compile(r'今天'), 'today'),
        (re.compile(r'yesterday', re.I), 'yesterday'),
        (re.compile(r'today', re.I), 'today'),
    ]
    for pattern, unit in ago_patterns:
        m = pattern.search(text)
        if m:
            if unit == 'minutes':
                return (base_dt - timedelta(minutes=int(m.group(1)))).date()
            elif unit == 'hours':
                return (base_dt - timedelta(hours=int(m.group(1)))).date()
            elif unit == 'days':
                return (base_dt - timedelta(days=int(m.group(1)))).date()
            elif unit == 'weeks':
                return (base_dt - timedelta(weeks=int(m.group(1)))).date()
            elif unit == 'months':
                return (base_dt - timedelta(days=30 * int(m.group(1)))).date()
            elif unit == 'yesterday':
                return today - timedelta(days=1)
            elif unit == 'today':
                return today

    # 中文日期: 2026年7月5日 / 2026年07月05日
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

    # RFC 2822 日期: Mon, 07 Jul 2026 10:30:00 +0800 (RSS pubDate)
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
    import re
    m = re.search(r'/(\d{4})/(\d{2})/(\d{2})/', url)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    return None


def get_result_date(result, base_datetime=None):
    """从一条搜索结果中提取最佳日期估计。

    日期来源契约（2026-07-13 修复）：
      - publisher_exact：RSS/API/网页元数据明确提供的 pub_time → 可信页面发布日期
      - text_hint：从 snippet/title 抽取的日期 → 仅作参考，不升级为可信 pub_time
      - url_hint：从 URL 抽取的日期 → 仅作参考
      - relative_or_crawl_time：搜索平台相对时间 / 抓取时间 → 不当作事件日期

    优先级: pub_time(仅当非相对时间且非空) > snippet > title > URL

    关键修复：snippet/title/URL 中抽取的日期不再回写为 pub_time，
    仅作为 _date_hint 供下游参考，不得自动成为可信页面发布日期或事件日期。
    """
    # 1) pub_time from RSS/API (publisher-exact) — most reliable for page publication date
    pub_time = result.get('pub_time', '')
    if pub_time and not _is_relative_datetime(pub_time):
        d = extract_date_from_text(pub_time, base_datetime=base_datetime)
        if d:
            return d

    # 2) snippet date — text_hint only, returned as date but NOT promoted to pub_time
    snippet = result.get('snippet', '')
    if snippet:
        d = extract_date_from_text(snippet, base_datetime=base_datetime)
        if d:
            return d

    # 3) title date — text_hint only
    title = result.get('title', '')
    if title:
        d = extract_date_from_text(title, base_datetime=base_datetime)
        if d:
            return d

    # 4) URL date — url_hint only
    url = result.get('url', '')
    if url:
        return extract_date_from_url(url)

    return None


def _is_relative_datetime(text):
    """判断 pub_time 文本是否为相对时间（如 '2 hours ago', '1 day ago'），而非绝对日期。
    相对时间代表抓取时间，不能当作页面发布日期或事件日期。"""
    if not text:
        return False
    relative_patterns = [
        r'\d+\s*(?:minutes?|mins?|hours?|hrs?|days?|weeks?|months?)\s*ago',
        r'\d+\s*分钟前', r'\d+\s*小时前', r'\d+\s*天前', r'\d+\s*周前',
        r'昨天', r'今天', r'yesterday', r'today',
        r'刚刚',
    ]
    import re as _re
    for pat in relative_patterns:
        if _re.search(pat, text, _re.I):
            return True
    return False


def clean_junk_results(results, round_label=""):
    """清洗垃圾搜索结果，从源头丢弃无价值内容。

    清洗规则：
    1. 无标题/Untitled → 丢弃
    2. 标题过短(<5字符) → 丢弃
    3. 标题或URL含可疑域名/诈骗链接 → 丢弃
    4. 摘要为空或过短(<10字符) → 丢弃
    5. 标题含大量特殊符号堆砌 → 丢弃
    6. 与GEO/AI/搜索/营销完全无关 → 丢弃
    7. 纯导航页/错误页(403/404等) → 丢弃
    """
    # 与GEO/AI相关的关键词（任一命中即保留）
    RELEVANCE_KEYWORDS = [
        # 中文
        "geo", "ai", "搜索", "优化", "模型", "大模型", "gpt", "搜索引",
        "营销", "获客", "服务商", "内容", "排名", "可见", "投毒", "合规",
        "315", "算法", "百度", "google", "openai", "腾讯", "阿里", "字节",
        "微软", "microsoft", "gemini", "deepseek", "豆包", "kimi", "文心",
        "通义", "数字化", "智能", "seo", "llm", "品牌", "visibility",
        "generative", "engine", "answer", "搜索引", "问答", "推荐",
        "白皮书", "报告", "行业", "趋势", "案例", "方法",
        # 英文
        "brand", "search", "optimization", "ai", "geo", "llm", "gpt",
        "generative engine", "visibility", "marketing", "content",
    ]

    # 可疑域名/诈骗模式
    SUSPICIOUS_PATTERNS = [
        "xx52688", "quickq", "damian+mercer", "ksaok+digital",
        "linkedin.com/jobs/", "tarleton.edu", "liverpool.ac.uk",
        "galaxy-s26", "ipitaka.com/search",
    ]

    # 特殊符号堆砌
    JUNK_CHARS = ["▲", "△", "◆", "★", "◇", "■", "●", "▼", "▽", "▲"]

    # 错误页/导航页标题
    ERROR_TITLES = ["403", "404", "untitled", "无标题", "operations too frequent",
                    "access denied", "forbidden", "error"]

    # 自家公众号账号黑名单（搜索结果中出现 → 直接丢弃）
    OWN_ACCOUNT_BLACKLIST = [
        "模力指数", "GEO优化实战派", "GEO进化社", "GEO营销研究院",
    ]

    # 转载/聚合平台（非一手新闻来源，降权标记）
    REPOST_PLATFORMS = [
        "csdn.net", "cnblogs.com", "jianshu.com", "segmentfault.com",
        "juejin.cn", "zhuanlan.zhihu.com", "developer.baidu.com",
    ]

    kept = []
    dropped = 0
    drop_reasons = {}

    for r in results:
        title = r.get("title", "").strip()
        snippet = r.get("snippet", "").strip()
        url = r.get("url", "").strip()
        text = (title + " " + snippet).lower()

        # 1. 无标题/Untitled/错误页
        if not title or title.lower() in ERROR_TITLES:
            dropped += 1
            drop_reasons["无标题/错误页"] = drop_reasons.get("无标题/错误页", 0) + 1
            continue

        # 2. 标题过短
        if len(title) < 5:
            dropped += 1
            drop_reasons["标题过短"] = drop_reasons.get("标题过短", 0) + 1
            continue

        # 3. 可疑域名/诈骗链接
        is_suspicious = False
        for pattern in SUSPICIOUS_PATTERNS:
            if pattern in text or pattern in url.lower():
                is_suspicious = True
                break
        if is_suspicious:
            dropped += 1
            drop_reasons["可疑域名/诈骗"] = drop_reasons.get("可疑域名/诈骗", 0) + 1
            continue

        # 4. 特殊符号堆砌
        junk_char_count = sum(1 for c in JUNK_CHARS if c in title)
        if junk_char_count >= 2:
            dropped += 1
            drop_reasons["符号堆砌"] = drop_reasons.get("符号堆砌", 0) + 1
            continue

        # 5. 摘要为空或过短
        if len(snippet) < 10:
            dropped += 1
            drop_reasons["摘要过短"] = drop_reasons.get("摘要过短", 0) + 1
            continue

        # 6. 与GEO/AI完全无关
        has_relevance = any(kw in text for kw in RELEVANCE_KEYWORDS)
        if not has_relevance:
            dropped += 1
            drop_reasons["与GEO/AI无关"] = drop_reasons.get("与GEO/AI无关", 0) + 1
            continue

        # 7. 自家账号黑名单检查
        account = r.get("account", "")
        is_own = False
        for bl in OWN_ACCOUNT_BLACKLIST:
            if bl in account or bl in title:
                is_own = True
                break
        if is_own:
            dropped += 1
            drop_reasons["自家账号"] = drop_reasons.get("自家账号", 0) + 1
            continue

        # 8. 转载平台标记（不丢弃，但标记降权供后续使用）
        is_repost = False
        for rp in REPOST_PLATFORMS:
            if rp in url.lower():
                is_repost = True
                break
        if is_repost:
            r["_is_repost_platform"] = True

        kept.append(r)

    if dropped > 0 and round_label:
        reasons_str = ", ".join(f"{k}={v}" for k, v in drop_reasons.items())
        print(f"  [{round_label}] 垃圾清洗: 丢弃 {dropped} 条 ({reasons_str})")

    return kept


# ─── 域名黑名单 / 可信媒体 / 负向词（2026-07-08 人工复盘升级）─────────────
# 垃圾内容域名/路径黑名单（前置过滤，命中直接丢弃；对完整 URL 做子串匹配）
DOMAIN_BLACKLIST = [
    "toutiao.com",            # 今日头条
    "zhihu.com",              # 知乎
    "baijiahao.baidu.com",    # 百家号
    "baidu.com/s?",           # 百度搜索结果页（非内容，实际多不出现，保留意图）
    "weixin.qq.com",          # 企微/微信营销页
    "work.weixin.qq.com",
    "sohu.com/a/",            # 搜狐号内容农场
    "163.com/dy/",            # 网易号内容农场
    "qq.com/page/",           # QQ 看点软文
]

# 高可信媒体 / 官方域名（负向词命中时豁免，不硬删）
TRUST_DOMAINS = [
    "36kr.com", "caixin.com", "yicai.com", "thepaper.cn",
    "gov.cn", "cac.gov.cn", "miit.gov.cn", "people.com.cn",
    "xinhuanet.com", "cntv.cn", "chinanews.com.cn",
    "alibabagroup.com", "alipay.com", "tencent.com", "baidu.com",
    "bytedance.com", "meituan.com", "jd.com", "suning.com",
    "huawei.com", "xiaomi.com", "kuaishou.com",
    "techcrunch.com", "wired.com", "theverge.com", "venturebeat.com",
    "forbes.com", "reuters.com", "bloomberg.com",
]

# 负向词（命中且非可信媒体/非招投标池 → 硬删）。注意避免裸词误杀（如裸“服务商”）
NEGATIVE_PATTERNS = [
    "十大", "排行榜", "排名榜", "哪家好", "服务商排名", "服务商测评",
    "白皮书下载", "研报下载", "测评排名", "获客", "代运营",
    "报价", "价格表", "公司推荐", "geo优化公司", "GEO优化公司",
    "AI搜索优化服务", "生成式搜索优化服务", "品牌曝光套餐",
    "top 10 aeo", "top aeo", "best aeo", "best geo", "geo companies",
    "geo agency", "geo agencies", "agency ranking", "vendor ranking",
    "software comparison", "tool comparison", "geo pricing", "aeo pricing",
    "pricing guide",
]

BIDDING_SIGNAL_PATTERNS = [
    "招标公告", "采购公告", "中标公告", "成交公告", "竞争性磋商",
    "比选公告", "招标项目", "采购项目", "采购需求", "供应商征集",
    "投标", "开标", "结果公告", "采购意向", "招标", "中标", "采购",
    "tender", "procurement", "rfp", "request for proposal", "bid",
]

BIDDING_GEO_PATTERNS = [
    "geo", "aeo", "生成式搜索", "生成式引擎", "ai搜索", "ai 搜索",
    "大模型搜索", "搜索优化", "搜索可见性", "品牌可见性",
    "answer engine", "generative engine", "ai visibility",
]

RESEARCH_SIGNAL_PATTERNS = [
    "白皮书", "报告", "研报", "研究", "调研", "数据", "指数",
    "市场规模", "趋势", "survey", "report", "white paper", "study",
    "benchmark", "research",
]

RESEARCH_LOW_VALUE_PATTERNS = [
    "下载", "领取", "免费获取", "资料包", "十大", "排行榜", "排名",
    "哪家好", "服务商推荐", "tool comparison", "software comparison",
    "top 10", "best tools", "best agencies",
]


def is_real_bidding_result(result):
    title = result.get("title", "")
    snippet = result.get("snippet", "")
    url = result.get("url", "")
    text = f"{title} {snippet} {url}".lower()
    has_bidding = any(p.lower() in text for p in BIDDING_SIGNAL_PATTERNS)
    has_geo_need = any(p.lower() in text for p in BIDDING_GEO_PATTERNS)
    return has_bidding and has_geo_need


def is_research_result(result):
    title = result.get("title", "")
    snippet = result.get("snippet", "")
    url = result.get("url", "")
    text = f"{title} {snippet} {url}".lower()
    has_research = any(p.lower() in text for p in RESEARCH_SIGNAL_PATTERNS)
    is_low_value = any(p.lower() in text for p in RESEARCH_LOW_VALUE_PATTERNS)
    return has_research and not is_low_value


def get_domain(url):
    try:
        from urllib.parse import urlparse
        netloc = urlparse(url).netloc.lower()
        return netloc[4:] if netloc.startswith("www.") else netloc
    except Exception:
        return ""


def _domain_matches(host, domain):
    """精确域名匹配：host 等于 domain 或为其子域（杜绝 URL 参数 / 路径误杀）。

    例：
      host='blog.csdn.net', domain='csdn.net' -> True（子域命中）
      host='example.com',   domain='csdn.net' -> False（URL 参数 ?x=csdn.net 不命中）
      host='csdn.example.com', domain='csdn.net' -> False（不同域名，不误杀）
    """
    if not host or not domain:
        return False
    domain = domain.lower().strip()
    return host == domain or host.endswith("." + domain)


def apply_negative_filter(results, round_cfg, round_label=""):
    """负向硬过滤：域名黑名单 + 软广/测评/排名/获客类内容硬删。

    豁免：招投标池（pool=='bidding'）、高可信媒体域名。
    单轮 domain_blacklist（可选，round_cfg 内）：仅对当前轮生效，使用 urllib.parse
    提取 host 做精确域名/子域匹配，与全局安全黑名单叠加；绝不改动全局黑名单。
    """
    pool = round_cfg.get("pool", "news")
    # 单轮域名黑名单（仅当前轮生效），精确 host 匹配，杜绝 contains 误杀
    per_round_bl = [d for d in (round_cfg.get("domain_blacklist") or []) if d]
    kept, dropped = [], 0
    drop_reasons = {}
    trust_hits = 0

    for r in results:
        url = r.get("url", "")
        url_l = url.lower()
        title = r.get("title", "")
        snippet = r.get("snippet", "")
        text = (title + " " + snippet).lower()

        # 1) 全局域名/路径黑名单（前置，全池生效，含路径模式，子串匹配）
        if any(d in url_l for d in DOMAIN_BLACKLIST):
            dropped += 1
            drop_reasons["域名黑名单"] = drop_reasons.get("域名黑名单", 0) + 1
            continue

        # 1b) 单轮 domain_blacklist（精确域名/子域匹配，避免 URL 参数误杀）
        if per_round_bl:
            host = get_domain(url)
            if any(_domain_matches(host, d) for d in per_round_bl):
                dropped += 1
                drop_reasons["单轮域名黑名单"] = drop_reasons.get("单轮域名黑名单", 0) + 1
                continue

        if pool == "research":
            if not is_research_result(r):
                dropped += 1
                drop_reasons["非研究数据/白皮书"] = drop_reasons.get("非研究数据/白皮书", 0) + 1
                continue

        # 2) 招投标池豁免（真实采购/招标公告不被软文过滤误杀）
        if pool == "bidding":
            if not is_real_bidding_result(r):
                dropped += 1
                drop_reasons["非GEO招采信号"] = drop_reasons.get("非GEO招采信号", 0) + 1
                continue
            kept.append(r)
            continue

        # 3) 高可信媒体豁免
        if any(d in get_domain(url) for d in TRUST_DOMAINS):
            trust_hits += 1
            kept.append(r)
            continue

        # 4) 负向词硬删
        hit = next((p for p in NEGATIVE_PATTERNS if p.lower() in text), None)
        if hit:
            dropped += 1
            drop_reasons[hit] = drop_reasons.get(hit, 0) + 1
            continue

        kept.append(r)

    if dropped or trust_hits:
        reasons = ", ".join(f"{k}={v}" for k, v in drop_reasons.items())
        extra = f" (高可信豁免 {trust_hits})" if trust_hits else ""
        print(f"  [{round_label}] 负向过滤: 丢弃 {dropped} 条{(' ('+reasons+')') if reasons else ''}{extra}")
    return kept


def filter_by_recency(results, max_age_days, round_label="", base_datetime=None):
    """基于日期过滤结果，丢弃超过 max_age_days 天的旧内容。
    无法判断日期的加标记但不丢弃（保守策略），供LLM甄别。

    日期来源契约（2026-07-13 修复）：
      - pub_time 来自 RSS/API 的精确时间戳 → publisher_exact，可以成为页面发布日期
      - snippet/title 中的日期 → text_hint，不得回写为 pub_time
      - URL 中的日期 → url_hint，不得回写为 pub_time
      - 相对时间 → relative_or_crawl_time

    关键修复：snippet/title/URL 中抽取的日期只设 _date_hint 和 _event_date 参考，
    绝不回写 pub_time（旧代码 "if not r.get('pub_time'): r['pub_time'] = d.isoformat()" 已移除）。
    """
    if max_age_days is None or max_age_days < 0:
        return results

    today = _resolve_base_datetime(base_datetime).date()
    cutoff = today - timedelta(days=max_age_days)

    kept = []
    filtered = []
    no_date = []

    for r in results:
        d = get_result_date(r, base_datetime=base_datetime)
        # Determine date confidence AND source type
        confidence = "none"
        confidence_source = "unknown"
        if r.get('pub_time') and not _is_relative_datetime(r.get('pub_time', '')):
            confidence = "from_pub_time"
            confidence_source = "publisher_exact"
        elif r.get('pub_time') and _is_relative_datetime(r.get('pub_time', '')):
            # pub_time exists but is relative → not publisher_exact
            if d:
                # The date came from snippet/title/URL fallback
                if r.get('snippet') and extract_date_from_text(r.get('snippet', ''), base_datetime=base_datetime):
                    confidence = "from_snippet"
                    confidence_source = "text_hint"
                elif r.get('title') and extract_date_from_text(r.get('title', ''), base_datetime=base_datetime):
                    confidence = "from_title"
                    confidence_source = "text_hint"
                elif r.get('url'):
                    confidence = "from_url"
                    confidence_source = "url_hint"
        elif d:
            # No pub_time at all, date came from snippet/title/URL
            if r.get('snippet') and extract_date_from_text(r.get('snippet', ''), base_datetime=base_datetime):
                confidence = "from_snippet"
                confidence_source = "text_hint"
            elif r.get('title') and extract_date_from_text(r.get('title', ''), base_datetime=base_datetime):
                confidence = "from_title"
                confidence_source = "text_hint"
            elif r.get('url'):
                confidence = "from_url"
                confidence_source = "url_hint"

        if d is None:
            r["_date_confidence"] = "none"
            r["_date_confidence_source"] = "unknown"
            r["_date_suspicious"] = True
            no_date.append(r)
            kept.append(r)  # 保守：无法判断日期就保留
        elif d >= cutoff:
            r["_date_confidence"] = confidence
            r["_date_confidence_source"] = confidence_source
            r["_date_suspicious"] = (confidence_source != "publisher_exact")
            r["_event_date"] = d.isoformat()
            # CRITICAL FIX: Only write pub_time when source is publisher_exact (RSS/API precise timestamp)
            # Text hints and URL hints must NOT be promoted to pub_time
            # Old bug: "if not r.get('pub_time'): r['pub_time'] = d.isoformat()" — REMOVED
            if confidence_source == "publisher_exact" and not r.get("pub_time"):
                r["pub_time"] = d.isoformat()
            kept.append(r)
        else:
            filtered.append((d, r))

    if filtered:
        print(f"  [{round_label}] 时间过滤: 丢弃 {len(filtered)} 条旧新闻 (>{max_age_days}天)")

    if no_date:
        print(f"  [{round_label}] 无法判断日期: {len(no_date)} 条（保留但标记_date_suspicious）")

    return kept


# ─── 内容类型标记与新鲜度信号 ──────────────────────────────

_CONTENT_TYPE_RULES = [
    (re.compile(r'发布|上线|融资|收购|被罚|新规|正式|官宣|宣布|推出|开源|裁员|上市|IPO', re.I), 'event', 10),
    (re.compile(r'怎么做|指南|教程|避坑|实操|手把手|入门|进阶|步骤|方法|技巧|经验|实战', re.I), 'tutorial', 9),
    (re.compile(r'TOP|排行|推荐|哪个好|测评|对比|排名|十大|五大|榜单|选型', re.I), 'ranking', 8),
    (re.compile(r'白皮书|报告|研报|数据|市场规模|预测|趋势报告|行业报告|调研', re.I), 'research', 7),
]

_FRESHNESS_SIGNALS = re.compile(
    r'2026年[7-9]月|2026年[0-9]+月|最新|本周|刚发布|就在今天|刚刚|最近一周|近日|本月|今年|latest|new|this week|today|breaking',
    re.I
)


def tag_content_type(result):
    """根据标题/摘要关键词自动标记内容类型。
    返回: event / tutorial / ranking / research / opinion"""
    import re as re_mod
    title = result.get("title", "")
    snippet = result.get("snippet", "")
    text = title + " " + snippet
    for pattern, ctype, _ in sorted(_CONTENT_TYPE_RULES, key=lambda x: -x[2]):
        if pattern.search(text):
            return ctype
    return "opinion"


def tag_freshness_signals(result):
    """检查是否有新鲜度信号词。"""
    title = result.get("title", "")
    snippet = result.get("snippet", "")
    text = title + " " + snippet
    return bool(_FRESHNESS_SIGNALS.search(text))


def attach_content_metadata(results):
    """批量为结果附加 _content_type 和 _freshness_signals 字段。"""
    for r in results:
        r["_content_type"] = tag_content_type(r)
        r["_freshness_signals"] = tag_freshness_signals(r)


def search_sogou_wechat(query):
    """使用搜狗微信搜索公众号文章（旧版 bs4，作为 node 版不可用时的回退）"""
    import requests
    from bs4 import BeautifulSoup

    url = f"https://weixin.sogou.com/weixin?type=2&query={quote(query)}&ie=utf8"
    headers = {**REQUESTS_HEADERS, "User-Agent": _random_ua()}

    try:
        resp = requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        results = []

        for item in soup.select(".news-list li"):
            # 跳过非文章项（如"没有找到相关结果"）
            if "no-result" in item.get("class", []):
                continue

            title_el = item.select_one(".txt-box h3 a")
            account_el = item.select_one(".s-p")
            snippet_el = item.select_one(".txt-info")

            if title_el:
                snippet_text = snippet_el.get_text(strip=True) if snippet_el else ""
                # 搜狗微信搜索结果页面没有独立的日期元素
                # 日期通常出现在摘要文本中（如"2026年7月5日"）或标题中
                title_text = title_el.get_text(strip=True)
                pub_time = ""
                # 从摘要中提取日期
                d = extract_date_from_text(snippet_text) or extract_date_from_text(title_text)
                if d:
                    pub_time = d.strftime("%Y-%m-%d")

                results.append({
                    "title": title_text,
                    "url": title_el.get("href", ""),
                    "account": account_el.get_text(strip=True) if account_el else "",
                    "pub_time": pub_time,
                    "snippet": snippet_text,
                })

        return results
    except Exception as e:
        print(f"  [WARN] Sogou WeChat search failed for '{query[:50]}...': {e}")
        return []

def search_tencent_wsa(query, max_age_days=None, site=None, max_results=8):
    """腾讯云 WSA 联网搜索（TC3 签名，CAM SecretId/SecretKey）。

    返回统一格式: {"title","url","snippet","pub_time","source",...}
    需环境变量 TENCENTCLOUD_SECRET_ID / TENCENTCLOUD_SECRET_KEY。
    原生返回发布时间(date)，直接解决 DDGS/搜狗 日期不可靠的痛点。
    无 key 或失败时返回 []（不阻断整体流程）。"""
    try:
        from tencent_wsa import search_wsa
    except Exception as e:
        print(f"  [WARN] 导入 tencent_wsa 失败: {e}")
        return []
    try:
        if site:
            docs = search_wsa(query, max_age_days=max_age_days, site=site)
        else:
            docs = search_wsa(query, max_age_days=max_age_days)
        results = []
        for d in docs[:max_results]:
            date_str = d.get("date", "")
            pub_time = date_str[:10] if date_str else ""
            results.append({
                "title": d.get("title", ""),
                "url": d.get("url", ""),
                "snippet": d.get("snippet", ""),
                "pub_time": pub_time,
                "source": d.get("site", "腾讯WSA"),
                "_source_type": "tencent_wsa",
            })
        return results
    except Exception as e:
        print(f"  [WARN] 元宝WSA搜索失败 '{query[:40]}...': {e}")
        return []

def search_wechat_node(query, max_age_days=None, max_results=10):
    """微信公众号搜索 - node + cheerio 增强版（精确时间戳 + 真实 mp.weixin URL）。

    调用 scripts/wechat_search.js（从微信技能复制，自带 cheerio）。
    需 node + cheerio（已装入 scripts/node_modules）。
    -r 参数解析真实文章 URL；输出纯 JSON 到 stdout，由本函数解析。"""
    script = os.path.join(ROOT, "scripts", "wechat_search.js")
    if not os.path.exists(script):
        print(f"  [WARN] 微信脚本缺失: {script}")
        return []
    try:
        proc = subprocess.run(
            [NODE_BIN, script, query, "-n", str(max_results), "-r"],
            capture_output=True, text=True, timeout=90,
            cwd=os.path.dirname(script),
        )
        if proc.returncode != 0:
            print(f"  [WARN] 微信node搜索非零退出: {proc.stderr.strip()[:200]}")
            return []
        out = proc.stdout.strip()
        if not out:
            return []
        data = json.loads(out)
        results = []
        for a in data.get("articles", []):
            dt = (a.get("datetime") or "")[:10]
            results.append({
                "title": a.get("title", ""),
                "url": a.get("url", ""),
                "snippet": a.get("summary", ""),
                "pub_time": dt,
                "source": a.get("source", "微信公众号"),
                "account": a.get("source", ""),
                "_source_type": "wechat_node",
            })
        return results
    except Exception as e:
        print(f"  [WARN] 微信node搜索异常: {e}")
        return []


# ─── 免费RSS/API信源（覆盖全球大厂，带精确时间戳）─────────────

def _parse_rss_items(xml_content):
    """通用RSS/Atom解析，返回 [(title, link, pubDate, description, source_name, source_url), ...]。

    source_name / source_url：来自 RSS <item> 的 <source url="...">出版方</source> 元素，
    用于把聚合器（news.google.com）的真实出版方解包到选题来源（而非统一判 weak）。
    """
    import xml.etree.ElementTree as ET
    items = []
    try:
        root = ET.fromstring(xml_content)
    except Exception:
        return items
    # RSS: <item> 在 <channel> 下
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        desc = (item.findtext("description") or "").strip()
        src_el = item.find("source")
        src_name = (src_el.text or "").strip() if src_el is not None else ""
        src_url = (src_el.get("url") or "").strip() if src_el is not None else ""
        if title:
            items.append((title, link, pub, desc, src_name, src_url))
    # Atom 兜底
    if not items:
        ns = "{http://www.w3.org/2005/Atom}"
        for entry in root.iter(f"{ns}entry"):
            title = (entry.findtext(f"{ns}title") or "").strip()
            link_el = entry.find(f"{ns}link")
            link = link_el.get("href", "") if link_el is not None else ""
            pub = (entry.findtext(f"{ns}updated") or "").strip()
            desc = (entry.findtext(f"{ns}summary") or "").strip()
            if title:
                items.append((title, link, pub, desc, "", ""))
    return items


def _clean_html(text):
    """去除HTML标签，保留纯文本"""
    return re.sub(r"<[^>]+>", "", text or "").strip()


def search_google_news_rss(query, lang="zh-CN", country="CN", max_results=10):
    """Google News RSS 搜索（免费，带精确pubDate，覆盖全球中英文大厂）。

    出版方解包：每条 <item> 的 <source> 元素含真实出版方（如「财新」「36氪」「CNBC」），
    写入 source/publisher/account 字段；聚合器 URL(news.google.com) 由 classify_source_tier
    靠 source 标签解包评级（credible/official/weak），不再统一判 weak。
    """
    ceid = f"{country}:{lang.split('-')[0]}"
    url = (f"https://news.google.com/rss/search?q={quote(query)}"
           f"&hl={lang}&gl={country}&ceid={ceid}")
    headers = {**REQUESTS_HEADERS, "User-Agent": _random_ua()}
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()
        items = _parse_rss_items(resp.content)
        results = []
        for title, link, pub, desc, src_name, src_url in items:
            # Google News 标题形如 "头条 - 来源"，提取核心标题
            title_core = title.rsplit(" - ", 1)[0] if " - " in title else title
            snippet = _clean_html(desc) or title_core
            # 真实出版方：优先 <source> 元素，其次标题后缀 " - 出版方"
            publisher = src_name.strip()
            if not publisher and " - " in title:
                publisher = title.rsplit(" - ", 1)[1].strip()
            results.append({
                "title": title_core,
                "url": link,
                "snippet": snippet,
                "pub_time": pub,
                # 聚合器 URL 仍保留；真实出版方写入 source/publisher/account，
                # 供 classify_source_tier 经 news.google.com 聚合器解包正确评级。
                "source": publisher or "google_news",
                "publisher": publisher or "",
                "publisher_url": src_url or "",
                "account": publisher or "",
            })
            if len(results) >= max_results:
                break
        return results
    except Exception as e:
        print(f"  [WARN] Google News RSS failed for '{query[:50]}...': {e}")
        return []


def search_hn_api(query, max_results=10, days=3):
    """Hacker News Algolia API（免费，带精确ISO时间戳，海外技术一手信源）"""
    import time as _time
    cutoff = int(_time.time()) - days * 86400
    url = (f"https://hn.algolia.com/api/v1/search_by_date?query={quote(query)}"
           f"&tags=story&numericFilters=created_at_i>{cutoff}")
    headers = {**REQUESTS_HEADERS, "User-Agent": _random_ua()}
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        results = []
        for h in data.get("hits", [])[:max_results]:
            title = (h.get("title") or "").strip()
            if not title:
                continue
            url_h = h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID', '')}"
            created = h.get("created_at", "")
            results.append({
                "title": title,
                "url": url_h,
                "snippet": (_clean_html(h.get("story_text") or ""))[:400] or title,
                "pub_time": created,
                "source": "hacker_news",
                "account": h.get("author", ""),
            })
        return results
    except Exception as e:
        print(f"  [WARN] HN API failed for '{query[:50]}...': {e}")
        return []


def search_tech_rss(feed_url, keywords=None, max_results=20, max_age_days=3):
    """通用科技RSS抓取（如36氪），按关键词过滤。keywords为过滤词列表。"""
    headers = {**REQUESTS_HEADERS, "User-Agent": _random_ua()}
    try:
        resp = requests.get(feed_url, headers=headers, timeout=15)
        resp.raise_for_status()
        items = _parse_rss_items(resp.content)
        candidates = []
        # _parse_rss_items 统一返回 6 元组 (title, link, pub, desc, source_name, source_url)；
        # 此处按 6 元组解包，避免 ValueError 被外层 try 吞掉而静默返回空列表。
        # 非 Google News 的通用科技 RSS 仍按现有契约：source=feed_url，不消费 source_name/source_url（不扩展额外行为）。
        for title, link, pub, desc, src_name, src_url in items:
            snippet = _clean_html(desc) or title
            title_l = title.lower()
            text = (title + " " + snippet).lower()
            # 关键词过滤（无关键词则全保留）
            score = 1.0
            if keywords:
                score = 0.0
                for kw in keywords:
                    kw_l = kw.lower().strip()
                    if not kw_l:
                        continue
                    weight = 0.4 if kw_l in ("ai", "app") else min(3.0, max(1.0, len(kw_l) / 2))
                    if kw_l in title_l:
                        score += 3 * weight
                    elif kw_l in text:
                        score += weight
                if score <= 0:
                    continue
            candidates.append((score, {
                "title": title,
                "url": link,
                "snippet": snippet,
                "pub_time": pub,
                "source": feed_url,
            }))
        candidates.sort(key=lambda x: x[0], reverse=True)
        return [r for _, r in candidates[:max_results]]
    except Exception as e:
        print(f"  [WARN] RSS fetch failed for {feed_url}: {e}")
        return []


# ─── 搜索配置 ───────────────────────────────────────────

# 早班：10轮 WebSearch + 2轮 Sogou微信搜索（共12轮）
# 注意：第3轮和第4轮是 Sogou 微信搜索，其余为 DDGS 网页搜索
MORNING_ROUNDS = [
    # ─ 第1轮：国内大厂（近3天）─
    {
        "topic": "国内大厂",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 3,
        "queries": [
            "百度 AI搜索 广告 品牌 发布",
            "字节 豆包 DeepSeek 营销 AI搜索",
            "腾讯元宝 阿里 千问 AI 商业化",
            "Kimi 月之暗面 大模型 产品",
        ]
    },
    # ─ 第2轮：国际大厂（近3天）─
    {
        "topic": "国际大厂",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 3,
        "queries": [
            "OpenAI ChatGPT search advertising brand 2026",
            "Google AI Overviews SGE advertising impact",
            "Microsoft Copilot Bing AI search brand marketing",
            "Anthropic Claude search brand visibility",
        ]
    },
    # ─ 第3轮：微信爆款 — Sogou微信搜索（近7天）─
    {
        "topic": "微信爆款(Sogou)",
        "enabled": False,
        "disabled_reason": "2026-07-08复盘：微信爆款先停搜",
        "type": "wechat_node",
        "max_age_days": 7,
        "queries": [
            "GEO 优化 AI搜索",
            "GEO 服务商 获客",
            "AI搜索 品牌 优化",
            "GEO 生成式引擎优化 品牌",
        ]
    },
    # ─ 第4轮：微信爆款补充 — Sogou微信搜索 ─
    {
        "topic": "微信爆款补充(Sogou)",
        "enabled": False,
        "disabled_reason": "2026-07-08复盘：微信爆款补充先停搜",
        "type": "wechat_node",
        "max_age_days": 7,
        "queries": [
            "GEO 爆文 标题",
            "GEO 服务商 效果 成本 算力",
            "AI搜索 品牌 监测 排名",
            "GEO 合规 投毒 315",
        ]
    },
    # ─ 第5轮：行业选题 + GEO核心 + 痛点关键词（近7天）─
    {
        "topic": "行业选题+GEO核心",
        "enabled": False,
        "disabled_reason": "2026-07-08复盘：广告投毒重灾区，先停搜",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 7,
        "queries": [
            "GEO优化 AI搜索引擎 品牌影响力 2026年7月",
            "GEO服务商 效果归因 零点击 监测工具 最新",
            "公众号 AI搜索 GEO 运营 获客 案例 最近一周",
            "GEO服务商 亏损 成本 算力 定价 内卷 今年",
        ]
    },
    # ─ 第6轮：国家政策 + 315合规 + 清朗专项（近30天）─
    {
        "topic": "国家政策+315合规",
        "type": "ddgs",
        "timelimit": "m",
        "max_age_days": 30,
        "pool": "policy",
        "queries": [
            "国务院 人工智能 管理规定 算法备案 网信办",
            "315 曝光 AI投毒 GEO操纵 虚假宣传 处罚",
            "信通院 GEO 评测 可信认证 合规 白帽",
            "AI数据安全 隐私保护 新规 处罚 监管",
            "清朗 整治AI应用乱象 网信办",
            "AI应用乱象 专项整治 人工智能",
            "生成式人工智能 管理 合规整治 2026",
            "AI内容标识 办法 深度合成 监管 算法备案",
        ]
    },
    # ─ 第7轮：原宽泛研报+白皮书轮已移除（软广/测评排名重灾区）─
    # ─ 第7.5轮：研报+白皮书（权威/研究数据收窄版，近30天）─
    {
        "topic": "研报+白皮书",
        "type": "ddgs",
        "timelimit": "m",
        "max_age_days": 30,
        "pool": "research",
        "queries": [
            "信通院 人工智能 白皮书 2026 生成式AI",
            "艾瑞 AI搜索 营销 白皮书 2026",
            "IDC 生成式AI 企业应用 报告 2026",
            "Gartner AI search generative AI report 2026",
            "AI search zero click report 2026",
            "generative engine optimization benchmark report 2026",
        ],
    },
    # ─ 第8轮：英文科技媒体深度（近3天）─
    {
        "topic": "英文科技媒体",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 3,
        "queries": [
            "AI search optimization brand visibility TechCrunch Wired",
            "generative engine optimization GEO enterprise Forbes VentureBeat",
            "ChatGPT Google AI Overview brand monitoring impact",
            "AI answer engine Perplexity You.com brand discovery",
        ]
    },
    # ─ 第9轮：已移除（今日头条/知乎/百家号/企微：垃圾内容轮，按复盘停用；另加域名黑名单兜底）─
    # ─ 第10轮：行业热议 + 情绪化话题 + 痛点讨论 ─
    {
        "topic": "行业热议+痛点讨论",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 7,
        "queries": [
            "GEO 割韭菜 培训骗局 虚假承诺 避坑 最新",
            "GEO 投毒 操纵 污染 AI搜索 品牌抹黑 315 2026",
            "GEO服务商 排行榜 测评 亏损 成本 算力 内卷 最新讨论",
            "白帽GEO 合规优化 黑帽 风险 信通院 曝光 今年",
        ]
    },
    # ─ 第11轮：趋势发现 — 本周AI/GEO大事件（广域雷达）─
    {
        "topic": "趋势发现(广域)",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 3,
        "queries": [
            "本周 AI 大事件 突发 重磅 热门",
            "AI行业 本周 重大新闻 突破 发布",
            "大模型 本周 最新 动态 发布 开源",
            "GEO AI搜索 本周 突发 热议 新消息",
        ]
    },
    # ─ 第12轮：热搜热榜聚合（广域雷达）─
    {
        "topic": "热搜热榜聚合(广域)",
        "enabled": False,
        "disabled_reason": "2026-07-08复盘：内容平台/热榜聚合先停搜",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 3,
        "queries": [
            "微博热搜 AI 人工智能 热门话题",
            "知乎热榜 AI搜索 大模型 热门讨论",
            "今日头条 热榜 AI 科技 热门",
            "36氪 虎嗅 热门 AI 营销 搜索 热议",
        ]
    },
    # ─ 第13轮：Google News RSS 中文大厂（近3天）─
    {
        "topic": "GoogleNews中文大厂",
        "type": "google_news",
        "lang": "zh-CN",
        "country": "CN",
        "max_age_days": 3,
        "queries": [
            "华为 人工智能 发布 盘古大模型",
            "字节跳动 豆包 AI 大模型",
            "腾讯 元宝 混元 AI 大模型",
            "阿里巴巴 通义 千问 AI 发布",
            "支付宝 阿宝 AI 开放平台",
            "支付宝 AI助手 大模型",
            "百度 文心 大模型 AI 发布",
            "美团 大模型 AI 发布 美团AI助手",
            "蚂蚁 大模型 AI 发布",
            "小米 大模型 AI 发布",
            "京东 大模型 言犀 AI 助手",
            "苏宁 GEO 招标 AI 搜索优化",
            "快手 可灵 AI 大模型",
            "商汤 大模型 AI 发布",
            "智谱 AI 大模型 发布",
            "月之暗面 Kimi 大模型",
            "阶跃星辰 大模型 AI",
            "MiniMax 大模型 AI",
            "百川智能 大模型 AI",
            "科大讯飞 星火 AI 大模型",
        ]
    },
    # ─ 第14轮：Google News RSS 英文大厂（近3天）─
    {
        "topic": "GoogleNews英文大厂",
        "type": "google_news",
        "lang": "en-US",
        "country": "US",
        "max_age_days": 3,
        "queries": [
            "OpenAI ChatGPT",
            "Google Gemini DeepMind",
            "Meta AI Llama",
            "Microsoft Copilot AI",
            "Anthropic Claude",
            "NVIDIA AI chip",
            "xAI Grok",
            "Apple intelligence",
        ]
    },
    # ─ 第14.5轮：Google News RSS 英文 GEO / AI Search（近3天，扩但不泛化成普通AI新闻）─
    {
        "topic": "GoogleNews英文GEO",
        "type": "google_news",
        "lang": "en-US",
        "country": "US",
        "max_age_days": 3,
        "queries": [
            "AI search optimization",
            "generative engine optimization",
            "answer engine optimization",
            "LLM search brand visibility",
            "ChatGPT search Perplexity AI Overviews",
            "Google AI Overviews publishers traffic",
            "AI search rankings referrals zero-click",
            "brand visibility in AI search",
            "AI Overviews impact on publishers",
            "search traffic decline AI search",
        ]
    },
    # ─ 第15轮：Hacker News 技术一手信源（近3天）─
    {
        "topic": "HackerNews技术",
        "type": "hn_api",
        "max_age_days": 3,
        "queries": [
            "AI model",
            "LLM",
            "GEO search",
            "generative engine",
        ],
    },
    # ─ 第16轮：36氪 RSS 国内创投/AI动态（近3天）─
    {
        "topic": "36氪RSS",
        "type": "kr_rss",
        "feed_url": "https://36kr.com/feed",
        "max_age_days": 3,
        "max_results": 12,
        "queries": [
            "AI", "人工智能", "大模型", "Agent", "智能体", "多模态",
            "AI搜索", "云计算", "算力", "模型厂商", "开源模型",
            "企业AI", "AI产品", "AI监管", "大厂AI", "App AI化",
        ]
    },
    # ─ 第17轮：元宝WSA - 国内大厂/行业动态（近3天）─
    {
        "topic": "元宝WSA-国内大厂行业",
        "type": "tencent_wsa",
        "max_age_days": 3,
        "pool": "news",
        "queries": [
            "支付宝 阿宝 AI 开放平台 发布",
            "支付宝 AI助手 上线 公测",
            "阿里 大模型 应用 开放平台 发布",
            "淘宝 AI 上线 公测",
            "天猫 AI 助手 发布",
            "京东 AI助手 言犀 大模型 发布",
            "京东 大模型 合作 招标",
            "苏宁 GEO AI 招标 采购",
            "苏宁 大模型 AI 应用 上线",
            "拼多多 AI 助手 上线",
            "美团 AI助手 大模型 发布 公测",
            "抖音 AI助手 字节 AI应用 上线",
            "快手 可灵 AI 大模型 发布",
            "小米 AI助手 大模型 发布",
            "华为 盘古大模型 发布 升级",
            "百度 文心 大模型 升级 发布",
            "腾讯 混元 大模型 发布 合作",
        ]
    },
    # ─ 第18轮：元宝WSA - 国家政策（近30天，限定政府站点）─
    {
        "topic": "元宝WSA-国家政策",
        "type": "tencent_wsa",
        "max_age_days": 30,
        "site": "gov.cn",
        "pool": "policy",
        "queries": [
            "人工智能 管理规定 算法备案 网信办 2026",
            "工信部 人工智能 数据安全 标准 政策 2026",
            "生成式人工智能 服务管理 办法 2026 监管",
            "清朗 整治AI应用乱象 网信办 2026",
            "生成式人工智能 管理 合规整治 算法备案",
            "AI内容标识 办法 深度合成 监管 大模型备案",
        ]
    },
    # ─ 第19轮：元宝WSA - 研报白皮书（近30天）─
    # ─ 第19轮：已移除（元宝WSA-研报白皮书：测评排名/软广，按复盘停用）─
    # ─ 第19.5轮：GEO 招投标 / AI搜索优化采购 垂直轮（近30天，召回补洞，豁免负向过滤）─
    {
        "topic": "GEO招投标",
        "enabled": False,
        "disabled_reason": "2026-07-08复盘：招投标召回鸡肋，先停搜",
        "type": "ddgs",
        "timelimit": "m",
        "max_age_days": 30,
        "pool": "bidding",
        "queries": [
            "GEO 招标 采购 项目",
            "GEO 服务 招标",
            "AI搜索优化 招标 采购",
            "生成式搜索优化 招标",
            "大模型搜索优化 招标",
            "品牌AI搜索优化 招标",
            "苏宁 GEO 招标",
            "苏宁 AI搜索优化 采购",
            "企业 GEO 采购 服务商",
            "AI 搜索可见性 采购",
            "AEO 招标 Answer Engine Optimization",
            "采招网 GEO 服务商 项目",
            "耀采网 GEO 招标",
            "政府采购 AI搜索优化",
        ]
    },
]

# 晚班：8轮 WebSearch + 2轮 Sogou微信搜索 + 2轮 RSS（共12轮）
EVENING_ROUNDS = [
    # ─ 第1轮：下午市场热点（国内）─
    {
        "topic": "下午市场热点(国内)",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 3,
        "queries": [
            "百度 豆包 DeepSeek AI 发布 更新",
            "字节跳动 腾讯 阿里 AI产品 上线",
            "AI营销 GEO 搜索 最新 动态",
            "大模型 应用 更新 今日 最新",
        ]
    },
    # ─ 第2轮：国际大厂不同角度 ─
    {
        "topic": "国际大厂(产品/合作)",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 3,
        "queries": [
            "AI search engine product update partnership launch 2026",
            "ChatGPT Claude Gemini new feature release today",
            "AI advertising brand monitoring tool launch 2026",
            "generative AI enterprise deployment partnership",
        ]
    },
    # ─ 第3轮：微信爆款 — Sogou微信搜索（晚班不同搜索词）─
    {
        "topic": "微信爆款(Sogou晚班)",
        "enabled": False,
        "disabled_reason": "2026-07-08复盘：微信爆款先停搜",
        "type": "wechat_node",
        "max_age_days": 7,
        "queries": [
            "GEO 优化 品牌 AI",
            "GEO 服务商 效果 成本",
            "AI搜索 优化 获客",
            "GEO 合规 投毒 315",
        ]
    },
    # ─ 第4轮：微信爆款补充 — Sogou微信搜索 ─
    {
        "topic": "微信爆款补充(Sogou晚班)",
        "enabled": False,
        "disabled_reason": "2026-07-08复盘：微信爆款补充先停搜",
        "type": "wechat_node",
        "max_age_days": 7,
        "queries": [
            "GEO 爆文 标题 最新",
            "AI搜索 品牌 公众号 爆款",
            "GEO 服务商 获客 案例 转化",
            "微信搜一搜 GEO AI搜索 趋势",
        ]
    },
    # ─ 第5轮：行业选题不同切入点 ─
    {
        "topic": "行业实操+痛点",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 7,
        "queries": [
            "GEO优化 效果归因 零点击 监测工具 实操案例 最新",
            "AI搜索 品牌排名 监测 方法 教程 数据证明 2026",
            "GEO服务商 亏损 成本 算力 定价 破局 今年",
            "SEO转GEO 实战 经验 痛点 解决 最近",
        ]
    },
    # ─ 第6轮：深度选题 ─
    {
        "topic": "深度选题",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 7,
        "queries": [
            "AI创业者 访谈 融资 GEO 营销 2026",
            "AI营销 跨界 品牌案例 餐饮 教育 金融",
            "GEO服务商 融资 投资 合作 最新",
            "AI搜索 医疗 金融 教育 垂直应用",
        ]
    },
    # ─ 第7轮：英文科技媒体补充 ─
    {
        "topic": "英文科技媒体(下午)",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 3,
        "queries": [
            "AI search brand visibility TechCrunch Wired 2026",
            "generative engine optimization GEO Forbes VentureBeat",
            "AI answer engine Perplexity brand monitoring update",
            "ChatGPT Google AI Overview brand impact new report",
        ]
    },
    # ─ 第8轮：内容平台 ─
    # ─ 第8轮：已移除（今日头条/知乎/百家号/企微：垃圾内容轮，按复盘停用）─
    # ─ 第9轮：行业热议+痛点讨论 ─
    {
        "topic": "行业热议+痛点讨论(晚间)",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 7,
        "queries": [
            "GEO 割韭菜 避坑 315 反应 最新 2026",
            "GEO 投毒 操纵 AI搜索 品牌 合规 信通院 今年",
            "GEO服务商 排行榜 测评 亏损 成本 算力 内卷 最新讨论",
            "白帽GEO 合规 信通院 评测 效果归因 最新",
        ]
    },
    # ─ 第10轮：趋势发现+热榜聚合（广域雷达）─
    {
        "topic": "趋势发现+热榜聚合(晚间)",
        "enabled": False,
        "disabled_reason": "2026-07-08复盘：内容平台/热榜聚合先停搜",
        "type": "ddgs",
        "timelimit": "w",
        "max_age_days": 3,
        "queries": [
            "今天 AI 大事件 突发 重磅 热门 最新",
            "微博热搜 AI 人工智能 热门话题 今天",
            "知乎热榜 AI搜索 大模型 热门讨论 最新",
            "36氪 虎嗅 热门 AI 营销 搜索 今天",
        ]
    },
    # ─ 第11轮：Google News RSS 大厂补充（近3天）─
    {
        "topic": "GoogleNews大厂(晚班)",
        "type": "google_news",
        "lang": "zh-CN",
        "country": "CN",
        "max_age_days": 3,
        "queries": [
            "小米 AI 大模型 发布",
            "京东 人工智能 大模型 言犀",
            "科大讯飞 星火 AI 大模型",
            "智谱 AI 大模型 发布",
            "MiniMax AI 发布",
            "DeepSeek 最新 发布",
            "支付宝 阿宝 AI 开放平台",
            "蚂蚁 大模型 AI 发布",
            "百度 文心 大模型 发布",
            "腾讯 混元 大模型 发布",
            "华为 盘古 大模型 发布",
            "美团 AI 大模型 发布",
            "快手 可灵 AI 发布",
            "商汤 大模型 AI 发布",
            "百川智能 大模型 发布",
            "月之暗面 Kimi 发布",
        ]
    },
    # ─ 第12轮：36氪 RSS 补充（近3天）─
    {
        "topic": "36氪RSS(晚班)",
        "type": "kr_rss",
        "feed_url": "https://36kr.com/feed",
        "max_age_days": 3,
        "max_results": 12,
        "queries": [
            "AI", "人工智能", "大模型", "Agent", "智能体", "多模态",
            "AI搜索", "云计算", "算力", "模型厂商", "开源模型",
            "企业AI", "AI产品", "AI监管", "大厂AI", "App AI化",
        ]
    },
    # ─ 第13轮：元宝WSA - 下午大厂/行业动态（近3天）─
    {
        "topic": "元宝WSA-下午大厂行业",
        "type": "tencent_wsa",
        "max_age_days": 3,
        "pool": "news",
        "queries": [
            "支付宝 阿宝 AI 开放平台 发布",
            "支付宝 AI助手 上线 公测",
            "阿里 大模型 应用 开放平台",
            "京东 AI助手 言犀 大模型 发布",
            "苏宁 GEO AI 招标 采购",
            "美团 AI助手 大模型 发布",
            "抖音 AI助手 字节 AI应用 上线",
            "快手 可灵 AI 大模型 发布",
            "小米 AI助手 大模型 发布",
            "华为 盘古大模型 升级 发布",
            "百度 文心 大模型 升级 发布",
            "腾讯 混元 大模型 合作 发布",
        ]
    },
    # ─ 第14轮：元宝WSA - 国家政策补充（近30天，政府站点）─
    {
        "topic": "元宝WSA-国家政策补充",
        "type": "tencent_wsa",
        "max_age_days": 30,
        "site": "gov.cn",
        "pool": "policy",
        "queries": [
            "人工智能 数据安全 隐私保护 新规 处罚 2026",
            "国家 人工智能 标准 团体标准 2026 发布",
            "AI 内容标识 办法 2026 实施 监管",
            "清朗 整治AI应用乱象 网信办 2026",
            "生成式人工智能 管理 合规整治 算法备案",
            "深度合成 监管 大模型备案 2026",
        ]
    },
    # ─ 第15轮：元宝WSA - 研报白皮书补充（近30天）─
    # ─ 第15轮：已移除（元宝WSA-研报补充：测评排名/软广，按复盘停用）─
]


# ─── 元宝WSA 扩召回轮次（实验性，仅 --wsa-profile expanded 时追加）──────────────
# 设计原则（2026-07-09）：
#   - 只在既有 WSA 轮次「基础上追加」，绝不删除 / 修改旧轮次。
#   - 不恢复被停用的「研报白皮书」「招投标」轮次（软广/测评排名/召回质量差）。
#   - 只扩：新闻、产品动态、GEO 商业化、政策合规四类。
#   - 每轮显式设置 max_results（10/12），但不超过阈值，避免无意义放大。
#   - 政策合规轮(C) 不设 site，做「补充召回」以与 standard 的 gov.cn 政策轮区分、
#     扩宽来源面（由负向过滤 + 域名黑名单兜垃圾）。如后续需收紧可改回 site="gov.cn"。
WSA_EXPANDED_ROUNDS = [
    # ─ A. 元宝WSA-GEO/AI搜索商业化（近7天，news 池）─【2026-07-10 起停用】
    {
        "topic": "元宝WSA-GEO/AI搜索商业化(扩召回)",
        "enabled": False,
        "disabled_reason": "2026-07-10真实实验：GEO厂商官网/排名/CSDN/软广污染严重，42条仅约2-4条有效新闻",
        "type": "tencent_wsa",
        "max_age_days": 7,
        "pool": "news",
        "max_results": 10,
        "queries": [
            "AI搜索优化 GEO 品牌可见度 最新",
            "生成式搜索优化 GEO AEO LLMO 最新",
            "ChatGPT Ads 品牌 广告 AI搜索",
            "Google AI Overviews 品牌 流量 下降",
            "Perplexity 广告 品牌 AI搜索",
            "百度 AI搜索 品牌 曝光",
            "夸克 AI搜索 品牌 搜索",
            "秘塔 AI搜索 品牌 可见度",
            "豆包 AI搜索 品牌 推荐",
            "腾讯元宝 AI搜索 品牌 可见度",
        ],
    },
    # ─ B. 元宝WSA-国内AI产品/大厂动态扩展（近3天，news 池）─
    {
        "topic": "元宝WSA-国内AI产品/大厂动态扩展(扩召回)",
        "type": "tencent_wsa",
        "max_age_days": 3,
        "pool": "news",
        "max_results": 10,
        "domain_blacklist": [
            "csdn.net",
            "ddooo.com",
            "downkuai.com",
            "yuanbao.xiake.pro",
            "intl-heibaisportstv.com",
            "ai-doubao.com.cn",
        ],
        "queries": [
            "豆包 大模型 AI助手 新功能 发布",
            "Kimi AI 助手 新功能 发布",
            "通义千问 大模型 新功能 发布",
            "文心一言 大模型 新功能 发布",
            "腾讯元宝 大模型 新功能 发布",
            "秘塔 AI搜索 新功能 发布",
            "夸克 AI 搜索 新功能 发布",
            "360 AI搜索 大模型 新功能",
            "字节 AI 应用 新产品 发布",
            "阿里 AI 应用 新产品 发布",
            "百度 AI 应用 新产品 发布",
            "腾讯 AI 应用 新产品 发布",
        ],
    },
    # ─ C. 元宝WSA-AI监管/合规/内容标识扩展（近30天，policy 池，不设 site 做补充）─
    {
        "topic": "元宝WSA-AI监管/合规/内容标识扩展(扩召回)",
        "type": "tencent_wsa",
        "max_age_days": 30,
        "pool": "policy",
        "max_results": 12,
        "domain_blacklist": ["csdn.net"],
        "queries": [
            "AI内容标识 生成式人工智能 监管 最新",
            "大模型备案 算法备案 生成式人工智能 最新",
            "人工智能 安全治理 标准 发布",
            "深度合成 服务 管理 规定 最新",
            "AI生成内容 标识 平台 合规",
            "大模型 合规 数据安全 监管",
        ],
    },
]


def build_rounds_config(shift, wsa_profile="standard"):
    """根据班次与 WSA 召回档位构建搜索轮次配置。

    - standard（默认）：沿用既有 MORNING_ROUNDS / EVENING_ROUNDS，行为完全不变。
    - expanded：在既有轮次「末尾」追加 WSA_EXPANDED_ROUNDS（不删除、不修改旧轮次）。
    """
    base = MORNING_ROUNDS if shift == "morning" else EVENING_ROUNDS
    config = list(base)
    if wsa_profile == "expanded":
        config = config + list(WSA_EXPANDED_ROUNDS)
    return config


# ─── 主逻辑 ────────────────────────────────────────────

def run_search(rounds_config, search_date, shift="morning"):
    """执行所有搜索轮次，返回原始结果和日志摘要"""
    all_raw_results = []
    rounds_summary = []
    total_ddgs_queries = 0
    total_sogou_queries = 0
    total_google_queries = 0
    total_hn_queries = 0
    total_rss = 0
    total_wsa = 0
    try:
        search_base_dt = datetime.combine(date.fromisoformat(search_date), datetime.now().time())
    except ValueError:
        search_base_dt = datetime.now()

    for round_idx, round_cfg in enumerate(rounds_config, 1):
        if not round_cfg.get("enabled", True):
            reason = round_cfg.get("disabled_reason", "disabled")
            print(f"\n[跳过] {round_cfg.get('topic', '未命名轮次')} — {reason}")
            continue

        topic = round_cfg["topic"]
        search_type = round_cfg["type"]
        queries = round_cfg["queries"]
        timelimit = round_cfg.get("timelimit")
        max_age_days = round_cfg.get("max_age_days")

        print(f"\n{'='*60}")
        limit_info = f" (时效: timelimit={timelimit}, max_age_days={max_age_days})" if timelimit or max_age_days else ""
        print(f"[第{round_idx}轮] {topic} ({search_type}){limit_info}")
        print(f"{'='*60}")

        round_results = []

        if search_type == "ddgs":
            # DDGS 查询：线程池并发，4个查询一起跑
            total_ddgs_queries += len(queries)
            with ThreadPoolExecutor(max_workers=4) as executor:
                future_to_query = {
                    executor.submit(search_web_ddgs, q, 5, timelimit): q
                    for q in queries
                }
                for i, future in enumerate(as_completed(future_to_query), 1):
                    query = future_to_query[future]
                    try:
                        results = future.result(timeout=20)
                    except Exception as e:
                        print(f"  [{i}/{len(queries)}] 搜索失败: {query[:50]}... ({e})")
                        results = []

                    for r in results:
                        r["_round"] = round_idx
                        r["_topic"] = topic
                        r["_query"] = query
                        r["_source_type"] = search_type

                    round_results.extend(results)
                    print(f"  [{i}/{len(queries)}] 搜索完成: {query[:50]}... -> {len(results)} 条")

        elif search_type == "wechat_node":
            # 微信公众号搜索 - node + cheerio 增强版：顺序执行，避免触发反爬
            total_sogou_queries += len(queries)
            for qi, query in enumerate(queries, 1):
                print(f"  [{qi}/{len(queries)}] 微信(node+cheerio)搜索: {query[:50]}...")
                results = search_wechat_node(query, max_age_days=max_age_days)
                for r in results:
                    r["_round"] = round_idx
                    r["_topic"] = topic
                    r["_query"] = query
                    r["_source_type"] = search_type
                round_results.extend(results)
                print(f"      -> {len(results)} 条结果")
                if qi < len(queries):
                    time.sleep(1.5)

        elif search_type == "google_news":
            # Google News RSS：线程池并发
            total_google_queries += len(queries)
            lang = round_cfg.get("lang", "zh-CN")
            country = round_cfg.get("country", "CN")
            with ThreadPoolExecutor(max_workers=4) as executor:
                future_to_query = {
                    executor.submit(search_google_news_rss, q, lang, country): q
                    for q in queries
                }
                for i, future in enumerate(as_completed(future_to_query), 1):
                    query = future_to_query[future]
                    try:
                        results = future.result(timeout=20)
                    except Exception as e:
                        print(f"  [{i}/{len(queries)}] 搜索失败: {query[:50]}... ({e})")
                        results = []
                    for r in results:
                        r["_round"] = round_idx
                        r["_topic"] = topic
                        r["_query"] = query
                        r["_source_type"] = search_type
                    round_results.extend(results)
                    print(f"  [{i}/{len(queries)}] GoogleNews搜索完成: {query[:50]}... -> {len(results)} 条")

        elif search_type == "hn_api":
            # Hacker News API：线程池并发
            total_hn_queries += len(queries)
            with ThreadPoolExecutor(max_workers=4) as executor:
                future_to_query = {
                    executor.submit(search_hn_api, q): q
                    for q in queries
                }
                for i, future in enumerate(as_completed(future_to_query), 1):
                    query = future_to_query[future]
                    try:
                        results = future.result(timeout=20)
                    except Exception as e:
                        print(f"  [{i}/{len(queries)}] 搜索失败: {query[:50]}... ({e})")
                        results = []
                    for r in results:
                        r["_round"] = round_idx
                        r["_topic"] = topic
                        r["_query"] = query
                        r["_source_type"] = search_type
                    round_results.extend(results)
                    print(f"  [{i}/{len(queries)}] HN搜索完成: {query[:50]}... -> {len(results)} 条")

        elif search_type == "kr_rss":
            # 通用科技RSS抓取（如36氪），单次抓取按关键词过滤
            total_rss += 1
            feed_url = round_cfg.get("feed_url", "https://36kr.com/feed")
            results = search_tech_rss(
                feed_url,
                keywords=queries,
                max_results=round_cfg.get("max_results", 20),
                max_age_days=max_age_days,
            )
            for r in results:
                r["_round"] = round_idx
                r["_topic"] = topic
                r["_query"] = ",".join(queries[:3])
                r["_source_type"] = search_type
            round_results.extend(results)
            print(f"  RSS抓取完成: {feed_url} -> {len(results)} 条")

        elif search_type == "tencent_wsa":
            # 腾讯云 WSA 联网搜索（TC3）：顺序执行，避免触发限频
            total_wsa += len(queries)
            wsa_max_results = round_cfg.get("max_results", 8)
            for qi, query in enumerate(queries, 1):
                print(f"  [{qi}/{len(queries)}] 元宝WSA搜索: {query[:50]}...")
                results = search_tencent_wsa(
                    query,
                    max_age_days=max_age_days,
                    site=round_cfg.get("site"),
                    max_results=wsa_max_results,
                )
                for r in results:
                    r["_round"] = round_idx
                    r["_topic"] = topic
                    r["_query"] = query
                    r["_source_type"] = search_type
                round_results.extend(results)
                print(f"      -> {len(results)} 条结果")
                if qi < len(queries):
                    time.sleep(0.6)

        else:
            results = []

        # 简单去重（同轮内按URL）
        seen_urls = set()
        deduped = []
        for r in round_results:
            url = r.get("url", "")
            if url and url not in seen_urls:
                seen_urls.add(url)
                deduped.append(r)
            elif not url:
                deduped.append(r)

        before_filter = len(deduped)

        # 垃圾清洗（丢弃无标题/诈骗/无关内容）
        deduped = clean_junk_results(deduped, round_label=f"R{round_idx}")

        # 负向过滤（域名黑名单 + 软广/测评/排名硬删；招投标池与高可信媒体豁免）
        deduped = apply_negative_filter(deduped, round_cfg, round_label=f"R{round_idx}")

        # 时间过滤（关键：丢弃超出时效范围的旧新闻）
        if max_age_days:
            deduped = filter_by_recency(
                deduped,
                max_age_days,
                round_label=f"R{round_idx}",
                base_datetime=search_base_dt,
            )

        # 内容类型标记 + 新鲜度信号（供后续LLM评估使用）
        attach_content_metadata(deduped)

        print(f"  本轮合计: {len(round_results)} 条原始, {before_filter} 条去重后, {len(deduped)} 条清洗+时效过滤后")

        # WSA 轮次记录实际透传的 max_results；其余类型保留各自 max_results（无则 None）
        _mr = round_cfg.get("max_results")
        if search_type == "tencent_wsa" and _mr is None:
            _mr = 8  # standard WSA 默认 8，与 search_tencent_wsa 默认一致

        filtered_out = before_filter - len(deduped)
        rounds_summary.append({
            "round": round_idx,
            "topic": topic,
            "type": search_type,
            "queries_count": len(queries),
            "results_found": len(round_results),
            "after_dedup": before_filter,
            "results_after_filter": len(deduped),
            "filtered_out": filtered_out,
            "max_results": _mr,
            "pool": round_cfg.get("pool", "news"),
        })

        all_raw_results.extend(deduped)

        # 轮次间短暂休息
        if round_idx < len(rounds_config):
            time.sleep(1.5)

    # 全局URL去重
    global_seen = set()
    final_results = []
    for r in all_raw_results:
        url = r.get("url", "")
        if url and url not in global_seen:
            global_seen.add(url)
            final_results.append(r)
        elif not url:
            final_results.append(r)

    print(f"\n{'='*60}")
    print(f"搜索完成: {len(all_raw_results)} 条原始结果, {len(final_results)} 条全局去重后")
    print(f"DDGS查询: {total_ddgs_queries} 次 | Sogou微信: {total_sogou_queries} 次 | GoogleNews: {total_google_queries} 次 | HN: {total_hn_queries} 次 | RSS: {total_rss} 次 | WSA: {total_wsa} 次")
    print(f"{'='*60}")

    return final_results, rounds_summary


def save_results(raw_results, rounds_summary, search_date, shift, extra=None):
    """保存原始结果和搜索日志。

    extra: 可选 dict（如 target 模式的 search_meta），合并进原始结果文件顶层，
    供下游 generate_topics 读取（budget_limit / budget_used / waves 审计）。
    """
    raw_obj = {
        "search_date": search_date,
        "shift": shift,
        "total_raw_results": len(raw_results),
        "rounds_summary": rounds_summary,
        "raw_results": raw_results,
    }
    if isinstance(extra, dict):
        raw_obj.update(extra)
    # 原始搜索结果
    raw_path = os.path.join(DATA_DIR, f"search_raw_{search_date}{'_evening' if shift == 'evening' else ''}.json")
    with open(raw_path, "w", encoding="utf-8") as f:
        json.dump(raw_obj, f, ensure_ascii=False, indent=2)
    print(f"\n原始结果已保存: {raw_path}")

    # 搜索日志
    log_path = os.path.join(DATA_DIR, f"search_log_{search_date}{'_evening' if shift == 'evening' else ''}.json")
    # total_searches：兼容普通 round 与 target wave 两种 rounds_summary 结构；
    # 用 .get 兜底（缺失 queries_count 时计 0），绝不因结构差异伪造查询数或抛异常。
    total_searches = sum(r.get("queries_count", 0) if isinstance(r, dict) else 0
                         for r in rounds_summary)
    with open(log_path, "w", encoding="utf-8") as f:
        json.dump({
            "search_date": search_date,
            "shift": shift,
            "search_time": datetime.now().isoformat(),
            "total_searches": total_searches,
            "rounds_summary": rounds_summary,
            "total_raw": len(raw_results),
        }, f, ensure_ascii=False, indent=2)
    print(f"搜索日志已保存: {log_path}")

    return raw_path, log_path


# ════════════════════════════════════════════════════════════════
# P3 · target-aware 分波次搜索容量
# 仅 target_new 模式使用；默认（run_search 单次）行为完全不变。
# 不恢复已停用的 WSA A 轮；不扩大 csdn/下载站/GEO 厂商软文查询。
# 时效窗口保持：市场热点3天 / 行业选题7天 / 政策·研报30天。
# ════════════════════════════════════════════════════════════════

# Wave 2：可信媒体 / 官方发布 / 监管 / 研究报告 定向补充轮
WAVE2_ROUNDS = [
    {
        "topic": "监管政策·新规", "type": "ddgs", "pool": "policy",
        "queries": ["AI 监管 新规 发布", "生成式人工智能 管理办法 施行",
                    "数据安全 合规 政策 出台", "大模型 备案 新规"],
        "timelimit": "m", "max_age_days": 30, "max_results": 10,
        "enabled": True,
    },
    {
        "topic": "行业研报·券商", "type": "ddgs", "pool": "research",
        "queries": ["AI 行业 研究报告 发布", "算力 产业链 研报 深度",
                    "大模型 商业化 研报", "Agent 行业 研究报告"],
        "timelimit": "m", "max_age_days": 30, "max_results": 10,
        "enabled": True,
    },
    {
        "topic": "官方发布·企业官宣", "type": "ddgs", "pool": "news",
        "queries": ["企业 官宣 发布 新产品 AI", "官网 发布 大模型 升级",
                    "厂商 正式发布 开源 模型"],
        "timelimit": "w", "max_age_days": 7, "max_results": 10,
        "enabled": True,
    },
    {
        "topic": "权威媒体·重大发布", "type": "google_news", "pool": "news",
        "queries": ["AI 大模型 发布 突破", "人工智能 重大 进展 发布"],
        "timelimit": "w", "max_age_days": 3, "max_results": 10,
        "enabled": True,
    },
]

# Wave 3：英文科技媒体 / 企业官方博客 / 券商研报 / 行业权威 补充轮
WAVE3_ROUNDS = [
    {
        "topic": "英文科技媒体·发布", "type": "google_news", "pool": "news",
        "queries": ["AI model launch release", "large language model breakthrough",
                    "TechCrunch AI funding", "enterprise AI agent launch"],
        "timelimit": "w", "max_age_days": 7, "max_results": 10,
        "enabled": True,
    },
    {
        "topic": "企业官方博客", "type": "ddgs", "pool": "news",
        "queries": ["OpenAI blog release", "Anthropic research blog",
                    "Google DeepMind blog", "Meta AI research update"],
        "timelimit": "w", "max_age_days": 7, "max_results": 10,
        "enabled": True,
    },
    {
        "topic": "券商研报·英文", "type": "ddgs", "pool": "research",
        "queries": ["brokerage research AI infrastructure", "equity research generative AI",
                    "semiconductor AI demand report"],
        "timelimit": "m", "max_age_days": 30, "max_results": 8,
        "enabled": True,
    },
    {
        "topic": "HackerNews·技术前沿", "type": "hn_api", "pool": "news",
        "queries": ["AI agent", "large language model", "open source model"],
        "timelimit": None, "max_age_days": 3, "max_results": 10,
        "enabled": True,
    },
]


def compute_search_budget(target_new):
    """target-aware 搜索容量预算（与 generate_topics.py 同公式，避免跨模块重依赖）。

    - target_new=50  → 约 450 候选（A 真实目标上限）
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


def build_wave_configs(target_new, shift, wsa_profile="standard"):
    """构建 target-aware 三波搜索配置（每波 = 轮次配置列表）。

    - Wave 1：现有 standard + expanded(B/C)（行为不变）。
    - Wave 2：可信媒体 / 官方发布 / 监管 / 研究报告 定向轮。
    - Wave 3：英文科技媒体 / 企业官方博客 / 券商研报 / 行业权威 补充轮。
    不恢复已停用 WSA A 轮；不扩大 csdn/下载站/GEO 厂商软文查询。
    """
    wave1 = build_rounds_config(shift, wsa_profile)   # standard(+expanded)
    wave2 = list(WAVE2_ROUNDS)
    wave3 = list(WAVE3_ROUNDS)
    return [wave1, wave2, wave3]


def run_search_waves(wave_configs, search_date, shift="morning", budget=None):
    """分波次执行搜索，波间全局 URL 去重，达到 budget 即提前停止。

    返回 (final_results, waves_summary)；waves_summary 含每波 consumed/produced/stop_reason。
    每波复用现有 run_search（不重复实现轮次逻辑）；blocked 来源仍作为发现线索保留在结果中，
    由下游 Pass 1 triage / P2 决定是否进入完整生成。
    """
    global_seen = set()
    all_results = []
    waves_summary = []
    for wi, wave in enumerate(wave_configs, 1):
        if budget is not None and len(all_results) >= budget:
            waves_summary.append({"wave": wi, "consumed": 0, "produced": 0,
                                  "stop_reason": "budget_reached"})
            continue
        wave_results, _rounds = run_search(wave, search_date, shift)
        new_items = []
        for r in wave_results:
            url = r.get("url", "")
            if url and url not in global_seen:
                global_seen.add(url)
                new_items.append(r)
            elif not url:
                new_items.append(r)
        # 硬上限：每波加入前截断到 remaining_budget，budget_used 绝不超过 budget
        if budget is not None:
            remaining = budget - len(all_results)
            if remaining <= 0:
                waves_summary.append({"wave": wi, "consumed": len(wave_results),
                                      "produced": 0, "stop_reason": "budget_reached"})
                break
            if len(new_items) > remaining:
                new_items = new_items[:remaining]
        all_results.extend(new_items)
        stop = "ok" if new_items else "empty"
        if budget is not None and len(all_results) >= budget:
            stop = "budget_reached"
        # 聚合本波各轮的 rounds_summary，得到真实查询数/过滤统计（绝不伪造查询数）。
        # 普通 round 自带 queries_count 等字段；target wave 由 run_search 内部轮次聚合而来，
        # 此处直接求和得到本波真实值，供 save_results 落 search_log（total_searches）使用。
        agg = {"wave": wi, "consumed": len(wave_results),
               "produced": len(new_items), "stop_reason": stop}
        if _rounds:
            agg["queries_count"] = sum(r.get("queries_count", 0) for r in _rounds)
            agg["results_found"] = sum(r.get("results_found", 0) for r in _rounds)
            agg["after_dedup"] = sum(r.get("after_dedup", 0) for r in _rounds)
            agg["results_after_filter"] = sum(r.get("results_after_filter", 0) for r in _rounds)
            agg["filtered_out"] = sum(r.get("filtered_out", 0) for r in _rounds)
        else:
            # 兜底：无法聚合时置 0，绝不伪造查询数
            agg["queries_count"] = 0
            agg["results_found"] = len(wave_results)
            agg["after_dedup"] = len(wave_results)
            agg["results_after_filter"] = len(wave_results)
            agg["filtered_out"] = 0
        waves_summary.append(agg)
        if stop == "budget_reached":
            break
    return all_results, waves_summary


def main():
    parser = argparse.ArgumentParser(description="热点选题搜索脚本")
    parser.add_argument("--shift", choices=["morning", "evening"], default="morning",
                        help="班次: morning(早班) 或 evening(晚班)")
    parser.add_argument("--date", default=None,
                        help="搜索日期 YYYY-MM-DD（默认今天）")
    parser.add_argument("--wsa-profile", choices=["standard", "expanded"], default="standard",
                        help="元宝WSA召回档位: standard=保持现状(默认,自动化行为不变); "
                             "expanded=在既有WSA轮次末尾追加实验性扩召回轮")
    parser.add_argument("--target-new", type=int, default=None, metavar="N",
                        help="定向新增目标条数：开启 target 分波次搜索（build_wave_configs + "
                             "run_search_waves，按 compute_search_budget 限流）；不传则沿用默认单次搜索")
    args = parser.parse_args()

    search_date = args.date or date.today().strftime("%Y-%m-%d")
    shift = args.shift
    wsa_profile = args.wsa_profile
    target_new = args.target_new

    print(f"热点选题搜索 - {shift}班 - {search_date} - WSA档位: {wsa_profile}")
    print(f"开始时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"数据目录: {DATA_DIR}")

    # 确保数据目录存在
    os.makedirs(DATA_DIR, exist_ok=True)

    if target_new is not None:
        # ── target 模式：分波次搜索 + budget 限流（默认单次搜索行为完全不变）──
        if isinstance(target_new, bool) or target_new < 1:
            print("[ERROR] --target-new 必须为正整数")
            sys.exit(1)
        budget = compute_search_budget(target_new)
        wave_configs = build_wave_configs(target_new, shift, wsa_profile)
        print(f"定向新增模式: target_new={target_new}, 搜索预算={budget}, "
              f"波次={len(wave_configs)}（不恢复 WSA A 轮；不扩大 csdn/下载站/GEO 软文）")
        raw_results, waves_summary = run_search_waves(
            wave_configs, search_date, shift, budget=budget)
        # 直接保留 run_search_waves 返回的完整 waves_summary（含 queries_count /
        # results_found / after_dedup / results_after_filter / filtered_out 等聚合字段），
        # 不再二次裁剪：main 之前只重建 wave/consumed/produced/stop_reason，
        # 导致本应存在的生产统计字段被裁掉、search_log.total_searches 被写成 0。
        # 此处让 search_meta.search_budget.waves 与 save_results 落盘的 rounds_summary
        # 同源同一真实统计（同一对象），严禁用 get(...,0) 掩盖被裁掉的生产字段。
        rounds_summary = waves_summary
        print(f"搜索波次汇总: {rounds_summary}")
        # 写入 search_meta 供下游 generate_topics 审计
        search_meta = {
            "target_new": target_new,
            "search_budget": {
                "budget_limit": budget,
                "budget_used": len(raw_results),
                "waves": rounds_summary,
            },
        }
        raw_path, log_path = save_results(
            raw_results, rounds_summary, search_date, shift, extra={"search_meta": search_meta})
    else:
        # ── 默认模式：单次 run_search（行为完全不变）──
        rounds_config = build_rounds_config(shift, wsa_profile)
        enabled_count = sum(1 for r in rounds_config if r.get("enabled", True))
        wsa_note = f" (含 {len(WSA_EXPANDED_ROUNDS)} 个WSA扩召回轮)" if wsa_profile == "expanded" else ""
        print(f"搜索轮次: {enabled_count} 启用 / {len(rounds_config)} 配置{wsa_note}")
        raw_results, rounds_summary = run_search(rounds_config, search_date, shift)
        raw_path, log_path = save_results(raw_results, rounds_summary, search_date, shift)

    print(f"\n完成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"原始结果文件: {raw_path}")
    print(f"搜索日志文件: {log_path}")


if __name__ == "__main__":
    main()
