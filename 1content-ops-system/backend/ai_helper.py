"""
AI 运营建议模块 — 账号维度的智能化分析
======================================
职责：
  1. 聚合账号上下文（定位/受众/风格 + 近30天数据 + TOP5/BOTTOM5）
  2. 组装 prompt，调用大模型生成运营建议
  3. 解析 JSON 输出，存入 account_reports 表

数据源：与 Phase 6 的 RPA/CSV 导入完全解耦——
  AI 建议函数只读 articles + article_metrics + accounts，不知道数据从哪来。
  这正是「数据源可替换」架构的红利。
"""

import os
import json
import re
from datetime import datetime, timedelta
from collections import defaultdict

# 复用 ai_writer 的 LLM 调用能力（DeepSeek/OpenAI/混元 统一走 OpenAI 兼容协议）
import ai_writer
import db_manager


# ============================================================
# 配置
# ============================================================

# 频率限制：同一账号两次建议的最小间隔（秒）
SUGGEST_COOLDOWN_SEC = int(os.environ.get("AI_SUGGEST_COOLDOWN_SEC", "3600"))  # 默认 1 小时

# 调用超时：调用 LLM 的最大等待时间（秒）
SUGGEST_TIMEOUT_SEC = int(os.environ.get("AI_SUGGEST_TIMEOUT_SEC", "60"))

# 数据回溯窗口（天）
ANALYSIS_WINDOW_DAYS = int(os.environ.get("AI_SUGGEST_WINDOW_DAYS", "30"))


# ============================================================
# 数据聚合层
# ============================================================

def get_account_with_stats(account_id):
    """
    获取账号完整画像：账号表 + 文章数 + 累计阅读/点赞/分享等。
    返回 dict（None 表示账号不存在）。
    """
    account = db_manager.get_account_by_id(account_id)
    if not account:
        return None
    account = dict(account)

    conn = db_manager.get_db()
    try:
        # 文章数
        article_count = conn.execute(
            "SELECT COUNT(*) AS c FROM articles WHERE account_id = ?",
            (account_id,),
        ).fetchone()["c"]

        # 累计指标（按文章聚合）
        summary = conn.execute(
            """
            SELECT COUNT(DISTINCT a.id) AS articles_with_data,
                   COALESCE(SUM(m.reads), 0) AS total_reads,
                   COALESCE(SUM(m.likes), 0) AS total_likes,
                   COALESCE(SUM(m.shares), 0) AS total_shares,
                   COALESCE(SUM(m.comments), 0) AS total_comments,
                   COALESCE(SUM(m.favorites), 0) AS total_favorites,
                   COALESCE(SUM(m.follow_subs), 0) AS total_follows
            FROM articles a
            LEFT JOIN article_metrics m ON a.id = m.article_id
            WHERE a.account_id = ?
            """,
            (account_id,),
        ).fetchone()
        account.update(dict(summary))
        account["article_count"] = article_count
    finally:
        conn.close()

    return account


def get_recent_metrics(account_id, days=ANALYSIS_WINDOW_DAYS):
    """
    返回账号下近 N 天有数据的文章 + 指标明细。
    列表元素：{article_id, title, published_at, total_reads, total_likes, total_shares, ...}
    """
    cutoff = (datetime.now() - timedelta(days=days)).isoformat()
    conn = db_manager.get_db()
    try:
        rows = conn.execute(
            """
            SELECT a.id AS article_id, a.title, a.published_at,
                   COALESCE(SUM(m.reads), 0) AS total_reads,
                   COALESCE(SUM(m.likes), 0) AS total_likes,
                   COALESCE(SUM(m.shares), 0) AS total_shares,
                   COALESCE(SUM(m.comments), 0) AS total_comments,
                   COALESCE(SUM(m.favorites), 0) AS total_favorites,
                   COALESCE(SUM(m.follow_subs), 0) AS total_follows
            FROM articles a
            LEFT JOIN article_metrics m ON a.id = m.article_id
            WHERE a.account_id = ? AND a.published_at >= ?
            GROUP BY a.id
            ORDER BY total_reads DESC
            """,
            (account_id, cutoff),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_top_bottom_articles(account_id, top_n=5, bottom_n=5):
    """
    返回 TOP N 高表现 + BOTTOM N 低表现文章。
    数据不足时返回能拿到的全部。
    """
    items = get_recent_metrics(account_id)
    if not items:
        return {"top": [], "bottom": [], "total": 0}
    # 阅读量为 0 的文章放到底部
    sorted_items = sorted(items, key=lambda x: (x["total_reads"] or 0), reverse=True)
    return {
        "top": sorted_items[:top_n],
        "bottom": sorted_items[-bottom_n:] if len(sorted_items) > top_n else [],
        "total": len(items),
    }


# ============================================================
# Prompt 构建层
# ============================================================

def _build_account_block(account):
    """账号画像块"""
    return (
        f"## 账号画像\n"
        f"- 账号名称：{account.get('name') or '（未命名）'}\n"
        f"- 定位/人设：{account.get('positioning') or '（未填写）'}\n"
        f"- 赛道：{account.get('track') or '（未填写）'}\n"
        f"- 目标受众：{account.get('audience') or '（未填写）'}\n"
        f"- 内容风格：{account.get('style') or '（未填写）'}\n"
    )


def _build_stats_block(account, top_bottom):
    """数据概况块"""
    articles = top_bottom["total"]
    if articles == 0:
        return "## 数据概况\n暂无近30天有数据的文章。\n"

    avg_reads = (account.get("total_reads") or 0) // max(articles, 1)
    avg_likes = (account.get("total_likes") or 0) // max(articles, 1)
    like_rate = (
        100.0 * (account.get("total_likes") or 0) / max(account.get("total_reads") or 0, 1)
    )
    share_rate = (
        100.0 * (account.get("total_shares") or 0) / max(account.get("total_reads") or 0, 1)
    )
    return (
        f"## 数据概况（近{ANALYSIS_WINDOW_DAYS}天）\n"
        f"- 有数据文章数：{articles} 篇\n"
        f"- 总阅读量：{account.get('total_reads') or 0}\n"
        f"- 总点赞：{account.get('total_likes') or 0}\n"
        f"- 总分享：{account.get('total_shares') or 0}\n"
        f"- 总新增关注：{account.get('total_follows') or 0}\n"
        f"- 平均阅读：{avg_reads}/篇\n"
        f"- 平均点赞：{avg_likes}/篇\n"
        f"- 整体点赞率：{like_rate:.2f}%\n"
        f"- 整体分享率：{share_rate:.2f}%\n"
    )


def _build_articles_table(articles, label):
    """文章列表渲染为 Markdown 表格（截断标题避免 prompt 过长）"""
    if not articles:
        return f"## {label}\n（无数据）\n"
    lines = [f"## {label}", "", "| 标题 | 阅读 | 点赞 | 分享 | 关注 |",
             "|------|------|------|------|------|"]
    for a in articles:
        title = (a["title"] or "").replace("|", "｜")[:30]
        lines.append(
            f"| {title} | {a['total_reads']} | {a['total_likes']} | "
            f"{a['total_shares']} | {a['total_follows']} |"
        )
    lines.append("")
    return "\n".join(lines)


def build_suggest_prompt(account_id):
    """
    组装完整的 prompt（system + user），返回 (system_prompt, user_prompt)。
    业务层只关心 prompt 拼装，不关心后续 LLM 怎么调。
    """
    account = get_account_with_stats(account_id)
    if not account:
        raise ValueError(f"账号 #{account_id} 不存在")

    top_bottom = get_top_bottom_articles(account_id)

    system_prompt = (
        "你是一位资深的微信公众号内容运营顾问，擅长数据驱动的运营优化。"
        "你的任务是基于账号画像和真实数据，给出可落地、可验证、可在 1-2 周内执行的运营建议。\n"
        "要求：\n"
        "1. 输出严格使用 JSON 格式，不要附加任何解释或 markdown 代码块标记\n"
        "2. 建议必须基于数据，不要泛泛而谈\n"
        "3. 选题方向必须能直接复用账号的定位/受众/风格\n"
    )

    blocks = [
        f"# 公众号「{account.get('name')}」运营建议",
        _build_account_block(account),
        _build_stats_block(account, top_bottom),
        _build_articles_table(top_bottom["top"], "TOP 高表现文章"),
        _build_articles_table(top_bottom["bottom"], "BOTTOM 低表现文章"),
        "## 请输出以下 JSON 结构：",
        '{',
        '  "summary": "200字以内的运营数据总结（包含亮点与问题）",',
        '  "suggestions": [',
        '    "建议1：具体可执行的动作，预期效果，验证方法",',
        '    "建议2：...",',
        '    "建议3：..."',
        '  ],',
        '  "topic_ideas": [',
        '    {',
        '      "title": "选题标题",',
        '      "angle": "切入角度（结合账号定位）",',
        '      "expected_effect": "预期效果与差异化"',
        '    }',
        '  ]',
        '}',
    ]
    user_prompt = "\n".join(blocks)
    return system_prompt, user_prompt, account, top_bottom


# ============================================================
# LLM 调用与结果解析
# ============================================================

def call_suggest_llm(system_prompt, user_prompt):
    """
    调 LLM 生成建议。复用 ai_writer 的 provider 体系。
    强制要求输出 JSON。
    """
    provider = ai_writer.get_provider()
    if provider == "template":
        # template 模式不支持结构化输出，抛错让上层走兜底
        raise RuntimeError("未配置 AI Provider（需要 AI_WRITER_API_KEY），无法生成建议")

    # 走真实 LLM
    base_url = ai_writer.get_base_url()
    api_key = ai_writer.CONFIG["api_key"]
    model = ai_writer.get_model()

    return ai_writer._call_openai_compatible(
        base_url=base_url,
        api_key=api_key,
        model=model,
        system_prompt=system_prompt + "\n\n再次强调：只输出 JSON，不要任何额外文字。",
        user_prompt=user_prompt,
    )


def parse_suggest_json(raw_text):
    """
    从 LLM 原始输出中提取 JSON。模型有时会包 ```json 标记，做容错。
    返回 dict，失败抛 ValueError。
    """
    if not raw_text:
        raise ValueError("LLM 返回为空")

    text = raw_text.strip()
    # 去掉 ```json ... ``` 包裹
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)

    # 尝试直接 parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 尝试找第一个 { 最后一个 } 的子串
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError as e:
            raise ValueError(f"LLM 输出非合法 JSON: {e}; 原始: {text[:200]}")
    raise ValueError(f"LLM 输出中找不到 JSON 对象: {text[:200]}")


def _fallback_suggest(account, top_bottom):
    """无 LLM 时的兜底：基于规则的简化建议"""
    reads = account.get("total_reads") or 0
    return {
        "summary": (
            f"账号「{account.get('name')}」近{ANALYSIS_WINDOW_DAYS}天共发文 "
            f"{top_bottom['total']} 篇，累计阅读 {reads}。"
            f"建议尽快补全账号定位字段（赛道/受众/风格），"
            f"以便 AI 给出更精准的运营建议。"
        ),
        "suggestions": [
            "导入近 7-30 天的文章数据，让 AI 建议有数据基础",
            "完善账号定位/赛道/受众/风格字段",
            "关注 TOP 高表现文章的共性，提炼可复用的内容模板",
        ],
        "topic_ideas": [
            {
                "title": "账号定位自查清单：5 个必填字段",
                "angle": "结合当前定位缺失情况，引导用户补全",
                "expected_effect": "提升后续 AI 建议的精准度",
            }
        ],
    }


# ============================================================
# 频率限制（in-memory 简单实现）
# ============================================================

_suggest_history = {}  # {account_id: last_call_timestamp}


def check_cooldown(account_id, cooldown_sec=SUGGEST_COOLDOWN_SEC):
    """
    检查冷却时间。返回 (allowed, remaining_sec)。
    """
    last = _suggest_history.get(account_id)
    if not last:
        return True, 0
    elapsed = (datetime.now() - last).total_seconds()
    if elapsed >= cooldown_sec:
        return True, 0
    return False, int(cooldown_sec - elapsed)


def record_suggest_call(account_id):
    """记录一次成功调用"""
    _suggest_history[account_id] = datetime.now()


# ============================================================
# 主入口
# ============================================================

def generate_account_suggestion(account_id):
    """
    完整流程：构建 prompt → 调 LLM → 解析 → 写库。
    返回 dict {report_id, summary, suggestions, topic_ideas, mode: 'llm'|'fallback'}。

    失败不抛异常给上层（频率限制除外），而是返回 fallback 模式。
    """
    # 1) 频率限制
    allowed, remaining = check_cooldown(account_id)
    if not allowed:
        return {
            "error": f"冷却中，请 {remaining} 秒后再试",
            "cooldown_remaining": remaining,
            "code": "cooldown",
        }

    # 2) 准备 prompt
    system_prompt, user_prompt, account, top_bottom = build_suggest_prompt(account_id)

    # 3) 调 LLM（带兜底）
    mode = "fallback"
    summary = None
    suggestions = None
    topic_ideas = None
    error_msg = None

    try:
        raw = call_suggest_llm(system_prompt, user_prompt)
        parsed = parse_suggest_json(raw)
        summary = parsed.get("summary", "").strip()
        suggestions_list = parsed.get("suggestions", [])
        topic_ideas_list = parsed.get("topic_ideas", [])
        # 序列化为稳定字符串
        suggestions = "\n".join(f"• {s}" for s in suggestions_list) if suggestions_list else None
        topic_ideas = json.dumps(topic_ideas_list, ensure_ascii=False) if topic_ideas_list else None
        mode = "llm"
    except Exception as e:
        # 任何 LLM 错误都走 fallback
        fb = _fallback_suggest(account, top_bottom)
        summary = fb["summary"]
        suggestions = "\n".join(f"• {s}" for s in fb["suggestions"])
        topic_ideas = json.dumps(fb["topic_ideas"], ensure_ascii=False)
        error_msg = str(e)

    # 4) 写库
    period_start = (datetime.now() - timedelta(days=ANALYSIS_WINDOW_DAYS)).date().isoformat()
    period_end = datetime.now().date().isoformat()
    report_id = db_manager.create_account_report(
        account_id=account_id,
        report_type="operations",
        period_start=period_start,
        period_end=period_end,
        summary=summary,
        suggestions=suggestions,
        topic_ideas=topic_ideas,
    )

    # 5) 记录调用
    record_suggest_call(account_id)

    # 6) 解析 topic_ideas 给前端友好字段
    try:
        topic_ideas_obj = json.loads(topic_ideas) if topic_ideas else []
    except json.JSONDecodeError:
        topic_ideas_obj = []

    return {
        "report_id": report_id,
        "summary": summary,
        "suggestions": suggestions,
        "topic_ideas": topic_ideas_obj,
        "mode": mode,
        "error": error_msg,
        "period_start": period_start,
        "period_end": period_end,
    }
