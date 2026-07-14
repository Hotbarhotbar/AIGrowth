#!/usr/bin/env python3
"""数据库管理模块 - 提供所有CRUD操作"""

import sqlite3
import os
import json
from datetime import datetime, date

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "content_ops.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# ============================================================
# 用户管理
# ============================================================

def get_user_by_username(username):
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    conn.close()
    return user


def get_user_by_id(user_id):
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    return user


def get_all_users():
    conn = get_db()
    users = conn.execute(
        "SELECT id, username, display_name, role, created_at, is_active FROM users ORDER BY created_at"
    ).fetchall()
    conn.close()
    return users


def create_user(username, password_hash, display_name, role="member"):
    conn = get_db()
    cursor = conn.execute(
        "INSERT INTO users (username, password_hash, display_name, role) VALUES (?, ?, ?, ?)",
        (username, password_hash, display_name, role)
    )
    conn.commit()
    user_id = cursor.lastrowid
    conn.close()
    return user_id


def update_user(user_id, **kwargs):
    conn = get_db()
    for key, value in kwargs.items():
        if key in ("display_name", "role", "is_active", "password_hash"):
            conn.execute(f"UPDATE users SET {key} = ? WHERE id = ?", (value, user_id))
    conn.commit()
    conn.close()


# ============================================================
# 热点选题
# ============================================================

def create_topic(title, source=None, source_url=None, heat_score=0, topic_score=0,
                 topic_reason=None, keywords=None, category=None):
    conn = get_db()
    keywords_json = json.dumps(keywords, ensure_ascii=False) if keywords else None
    cursor = conn.execute(
        """INSERT INTO hot_topics (title, source, source_url, heat_score, topic_score,
           topic_reason, keywords, category)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (title, source, source_url, heat_score, topic_score, topic_reason, keywords_json, category)
    )
    conn.commit()
    topic_id = cursor.lastrowid
    conn.close()
    return topic_id


def get_topics(limit=50, offset=0, days=7):
    conn = get_db()
    topics = conn.execute(
        """SELECT * FROM hot_topics
           WHERE fetched_at >= datetime('now', ?)
           ORDER BY topic_score DESC, heat_score DESC
           LIMIT ? OFFSET ?""",
        (f"-{days} days", limit, offset)
    ).fetchall()
    conn.close()
    return topics


def get_topic_by_id(topic_id):
    conn = get_db()
    topic = conn.execute("SELECT * FROM hot_topics WHERE id = ?", (topic_id,)).fetchone()
    conn.close()
    return topic


def get_topic_selections(topic_id):
    conn = get_db()
    selections = conn.execute(
        """SELECT ts.*, u.display_name, u.username
           FROM topic_selections ts
           JOIN users u ON ts.user_id = u.id
           WHERE ts.topic_id = ?
           ORDER BY ts.selected_at""",
        (topic_id,)
    ).fetchall()
    conn.close()
    return selections


def select_topic(topic_id, user_id):
    conn = get_db()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO topic_selections (topic_id, user_id) VALUES (?, ?)",
            (topic_id, user_id)
        )
        conn.commit()
    except sqlite3.IntegrityError:
        pass
    conn.close()


def get_topics_with_selections(limit=50, offset=0, days=7, category=None):
    """旧版API（保留兼容），按评分排序"""
    conn = get_db()
    where_clause = "WHERE t.fetched_at >= datetime('now', ?)"
    params = [f"-{days} days"]
    if category:
        where_clause += " AND t.category = ?"
        params.append(category)
    topics = conn.execute(
        f"""SELECT t.*,
           COUNT(ts.id) as selection_count
           FROM hot_topics t
           LEFT JOIN topic_selections ts ON t.id = ts.topic_id
           {where_clause}
           GROUP BY t.id
           ORDER BY t.topic_score DESC, t.heat_score DESC
           LIMIT ? OFFSET ?""",
        params + [limit, offset]
    ).fetchall()

    result = []
    for t in topics:
        topic_dict = dict(t)
        selections = conn.execute(
            """SELECT u.display_name, u.username, ts.selected_at
               FROM topic_selections ts
               JOIN users u ON ts.user_id = u.id
               WHERE ts.topic_id = ?
               ORDER BY ts.selected_at""",
            (t["id"],)
        ).fetchall()
        topic_dict["selections"] = [dict(s) for s in selections]
        result.append(topic_dict)

    conn.close()
    return result


def get_topics_paginated(page=1, per_page=10, category=None):
    """分页获取选题，按 fetched_at 倒序（最新在前）。
    国家政策类不限制天数，其他分类默认默认不过滤天数（全量），
    按时间倒序天然实现"今天不够补昨天"的瀑布流效果。
    返回: (topics_list, total_count)"""
    conn = get_db()
    offset = (page - 1) * per_page

    where_parts = []
    params = []

    if category:
        where_parts.append("t.category = ?")
        params.append(category)

    where_clause = ""
    if where_parts:
        where_clause = "WHERE " + " AND ".join(where_parts)

    # 总数
    count_sql = f"SELECT COUNT(*) FROM hot_topics t {where_clause}"
    total = conn.execute(count_sql, params).fetchone()[0]

    # 分页查询
    query = f"""SELECT t.*,
           COUNT(ts.id) as selection_count
           FROM hot_topics t
           LEFT JOIN topic_selections ts ON t.id = ts.topic_id
           {where_clause}
           GROUP BY t.id
           ORDER BY t.fetched_at DESC
           LIMIT ? OFFSET ?"""

    topics = conn.execute(query, params + [per_page, offset]).fetchall()

    result = []
    for t in topics:
        topic_dict = dict(t)
        selections = conn.execute(
            """SELECT u.display_name, u.username, ts.selected_at
               FROM topic_selections ts
               JOIN users u ON ts.user_id = u.id
               WHERE ts.topic_id = ?
               ORDER BY ts.selected_at""",
            (t["id"],)
        ).fetchall()
        topic_dict["selections"] = [dict(s) for s in selections]
        result.append(topic_dict)

    conn.close()
    return result, total


def get_topic_stats(days=7):
    conn = get_db()
    stats = conn.execute(
        """SELECT DATE(fetched_at) as date, COUNT(*) as count
           FROM hot_topics
           WHERE fetched_at >= datetime('now', ?)
           GROUP BY DATE(fetched_at)
           ORDER BY date""",
        (f"-{days} days",)
    ).fetchall()
    conn.close()
    return stats


# ============================================================
# 文章管理
# ============================================================

def create_article(topic_id, title, created_by, content=None):
    conn = get_db()
    cursor = conn.execute(
        """INSERT INTO articles (topic_id, title, content, status, created_by)
           VALUES (?, ?, ?, 'topic_selected', ?)""",
        (topic_id, title, content, created_by)
    )
    article_id = cursor.lastrowid
    conn.execute(
        """INSERT INTO article_edits (article_id, user_id, action)
           VALUES (?, ?, 'create')""",
        (article_id, created_by)
    )
    conn.commit()
    conn.close()
    return article_id


def get_article_by_id(article_id):
    conn = get_db()
    article = conn.execute("""
        SELECT a.*,
               u.display_name as creator_name,
               t.title as topic_title,
               acc.name as account_name
        FROM articles a
        LEFT JOIN users u ON a.created_by = u.id
        LEFT JOIN hot_topics t ON a.topic_id = t.id
        LEFT JOIN accounts acc ON a.account_id = acc.id
        WHERE a.id = ?
    """, (article_id,)).fetchone()
    conn.close()
    return article


def get_articles(status=None, limit=50, offset=0):
    conn = get_db()
    query = """
        SELECT a.*, u.display_name as creator_name,
               t.title as topic_title
        FROM articles a
        LEFT JOIN users u ON a.created_by = u.id
        LEFT JOIN hot_topics t ON a.topic_id = t.id
    """
    params = []
    if status:
        query += " WHERE a.status = ?"
        params.append(status)
    query += " ORDER BY a.updated_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    articles = conn.execute(query, params).fetchall()
    conn.close()
    return articles


def get_article_count(status=None):
    conn = get_db()
    if status:
        count = conn.execute("SELECT COUNT(*) FROM articles WHERE status = ?", (status,)).fetchone()[0]
    else:
        count = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    conn.close()
    return count


def update_article(article_id, user_id, **kwargs):
    conn = get_db()
    allowed_fields = ("title", "content", "formatted_content", "status", "word_count", "published_at")

    for key, value in kwargs.items():
        if key in allowed_fields:
            old = conn.execute(f"SELECT {key} FROM articles WHERE id = ?", (article_id,)).fetchone()
            old_value = old[key] if old else None
            conn.execute(f"UPDATE articles SET {key} = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (value, article_id))
            if old_value != value:
                conn.execute(
                    """INSERT INTO article_edits (article_id, user_id, action, field_changed, old_value, new_value)
                       VALUES (?, ?, 'edit', ?, ?, ?)""",
                    (article_id, user_id, key, str(old_value)[:500] if old_value else None,
                     str(value)[:500] if value else None)
                )

    conn.commit()
    conn.close()


def get_articles_by_account(account_id):
    """账号详情页用：返回该账号绑定的所有文章"""
    conn = get_db()
    articles = conn.execute(
        """SELECT a.*, u.display_name as creator_name
           FROM articles a
           LEFT JOIN users u ON a.created_by = u.id
           WHERE a.account_id = ?
           ORDER BY a.updated_at DESC""",
        (account_id,)
    ).fetchall()
    conn.close()
    return articles


def delete_article(article_id):
    conn = get_db()
    # 先取 article 记录的 topic_id 和 created_by
    row = conn.execute("SELECT topic_id, created_by FROM articles WHERE id = ?", (article_id,)).fetchone()
    if not row:
        conn.close()
        return
    topic_id, created_by = row["topic_id"], row["created_by"]

    # 级联删除关联数据
    conn.execute("DELETE FROM article_edits WHERE article_id = ?", (article_id,))
    conn.execute("DELETE FROM article_metrics WHERE article_id = ?", (article_id,))
    conn.execute("DELETE FROM ai_tasks WHERE article_id = ?", (article_id,))
    conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))

    # 同步清除选题被"我选过"的标记：
    # 1) 如果该用户还通过其他文章绑定了这个选题（说明选题还在用），保留
    # 2) 否则删除 topic_selections
    if topic_id and created_by:
        still_using = conn.execute(
            """SELECT COUNT(*) FROM articles
               WHERE topic_id = ? AND created_by = ? AND id != ?""",
            (topic_id, created_by, article_id)
        ).fetchone()[0]
        if still_using == 0:
            conn.execute(
                "DELETE FROM topic_selections WHERE topic_id = ? AND user_id = ?",
                (topic_id, created_by)
            )

    conn.commit()
    conn.close()


def get_article_edits(article_id):
    conn = get_db()
    edits = conn.execute(
        """SELECT ae.*, u.display_name
           FROM article_edits ae
           LEFT JOIN users u ON ae.user_id = u.id
           WHERE ae.article_id = ?
           ORDER BY ae.created_at""",
        (article_id,)
    ).fetchall()
    conn.close()
    return edits


# ============================================================
# 文章数据指标
# ============================================================

def import_metrics(article_id, metrics_data, imported_by):
    """metrics_data: list of dicts with keys: metric_date, reads, likes, shares, comments, favorites, follow_subs"""
    conn = get_db()
    for m in metrics_data:
        conn.execute(
            """INSERT INTO article_metrics
               (article_id, metric_date, reads, likes, shares, comments, favorites, follow_subs, imported_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (article_id, m.get("metric_date"), m.get("reads", 0), m.get("likes", 0),
             m.get("shares", 0), m.get("comments", 0), m.get("favorites", 0),
             m.get("follow_subs", 0), imported_by)
        )
    conn.commit()
    conn.close()


def _normalize_title(title):
    """统一标题用于模糊匹配：去首尾空白 + 折叠中间连续空白"""
    if not title:
        return ""
    return " ".join(str(title).split())


def get_article_by_title_in_account(account_id, title):
    """在指定账号下按（规范化后的）标题精确匹配文章。返回单条记录或 None。

    匹配规则：去掉首尾空白、连续空白折叠为单空格后做精确比对。
    若同账号下出现多篇同名文章，返回最早创建的一篇并在调用方日志中提示。
    """
    conn = get_db()
    candidates = conn.execute(
        """SELECT id, title, created_at FROM articles
           WHERE account_id = ? AND title IS NOT NULL
           ORDER BY created_at ASC""",
        (account_id,)
    ).fetchall()
    conn.close()
    norm_target = _normalize_title(title)
    if not norm_target:
        return None
    matches = [c for c in candidates if _normalize_title(c["title"]) == norm_target]
    if not matches:
        return None
    return matches[0]  # 最早创建的那一篇


def get_articles_by_titles_in_account(account_id, titles):
    """批量按标题匹配，返回 {normalized_title: article_row} 字典，跳过未命中的。"""
    conn = get_db()
    candidates = conn.execute(
        """SELECT id, title, created_at FROM articles
           WHERE account_id = ? AND title IS NOT NULL""",
        (account_id,)
    ).fetchall()
    conn.close()
    norm_to_first = {}
    for c in candidates:
        key = _normalize_title(c["title"])
        # 同标题冲突时，保留最早创建的
        if key not in norm_to_first or c["created_at"] < norm_to_first[key]["created_at"]:
            norm_to_first[key] = c
    result = {}
    for t in titles:
        key = _normalize_title(t)
        if key in norm_to_first:
            result[key] = norm_to_first[key]
    return result


def set_article_account(article_id, account_id):
    """将文章绑定到指定账号（写入 articles.account_id）。"""
    conn = get_db()
    conn.execute(
        """UPDATE articles SET account_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
        (account_id, article_id)
    )
    conn.commit()
    conn.close()


def get_metrics(article_id):
    conn = get_db()
    metrics = conn.execute(
        """SELECT * FROM article_metrics WHERE article_id = ? ORDER BY metric_date""",
        (article_id,)
    ).fetchall()
    conn.close()
    return metrics


def get_all_metrics_summary():
    conn = get_db()
    summary = conn.execute(
        """SELECT a.id, a.title,
                  SUM(m.reads) as total_reads,
                  SUM(m.likes) as total_likes,
                  SUM(m.shares) as total_shares,
                  SUM(m.comments) as total_comments,
                  SUM(m.favorites) as total_favorites,
                  SUM(m.follow_subs) as total_follow_subs
           FROM articles a
           LEFT JOIN article_metrics m ON a.id = m.article_id
           GROUP BY a.id
           ORDER BY total_reads DESC NULLS LAST"""
    ).fetchall()
    conn.close()
    return summary


# ============================================================
# 知识库
# ============================================================

def add_knowledge(category, title, content, source_file=None, file_type=None, updated_by=None):
    conn = get_db()
    cursor = conn.execute(
        """INSERT INTO knowledge_base (category, title, content, source_file, file_type, updated_by)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (category, title, content, source_file, file_type, updated_by)
    )
    conn.commit()
    kid = cursor.lastrowid
    conn.close()
    return kid


def get_knowledge(category=None):
    conn = get_db()
    if category:
        items = conn.execute(
            "SELECT * FROM knowledge_base WHERE category = ? ORDER BY updated_at DESC", (category,)
        ).fetchall()
    else:
        items = conn.execute("SELECT * FROM knowledge_base ORDER BY updated_at DESC").fetchall()
    conn.close()
    return items


def get_knowledge_content(category=None):
    """获取知识库全文，用于AI写作时提供上下文"""
    conn = get_db()
    if category:
        items = conn.execute(
            "SELECT title, content FROM knowledge_base WHERE category = ?", (category,)
        ).fetchall()
    else:
        items = conn.execute("SELECT category, title, content FROM knowledge_base").fetchall()
    conn.close()

    result = []
    for item in items:
        result.append(dict(item))
    return result


# ============================================================
# 分析报告
# ============================================================

def create_report(article_id, report_type, summary, suggestions, topic_insights=None,
                  period_start=None, period_end=None):
    conn = get_db()
    cursor = conn.execute(
        """INSERT INTO analysis_reports
           (article_id, report_type, period_start, period_end, summary, suggestions, topic_insights)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (article_id, report_type, period_start, period_end, summary, suggestions, topic_insights)
    )
    conn.commit()
    report_id = cursor.lastrowid
    conn.close()
    return report_id


def get_reports(article_id=None, limit=20):
    conn = get_db()
    if article_id:
        reports = conn.execute(
            """SELECT r.*, a.title as article_title
               FROM analysis_reports r
               LEFT JOIN articles a ON r.article_id = a.id
               WHERE r.article_id = ?
               ORDER BY r.generated_at DESC LIMIT ?""",
            (article_id, limit)
        ).fetchall()
    else:
        reports = conn.execute(
            """SELECT r.*, a.title as article_title
               FROM analysis_reports r
               LEFT JOIN articles a ON r.article_id = a.id
               ORDER BY r.generated_at DESC LIMIT ?""",
            (limit,)
        ).fetchall()
    conn.close()
    return reports


# ============================================================
# AI任务队列
# ============================================================

def create_ai_task(task_type, requested_by, article_id=None, topic_id=None):
    conn = get_db()
    cursor = conn.execute(
        """INSERT INTO ai_tasks (task_type, article_id, topic_id, requested_by, status)
           VALUES (?, ?, ?, ?, 'pending')""",
        (task_type, article_id, topic_id, requested_by)
    )
    conn.commit()
    task_id = cursor.lastrowid
    conn.close()
    return task_id


def get_pending_tasks():
    conn = get_db()
    tasks = conn.execute(
        """SELECT * FROM ai_tasks WHERE status = 'pending' ORDER BY requested_at"""
    ).fetchall()
    conn.close()
    return tasks


def get_task_by_id(task_id):
    conn = get_db()
    task = conn.execute("SELECT * FROM ai_tasks WHERE id = ?", (task_id,)).fetchone()
    conn.close()
    return task


def update_task_status(task_id, status, result=None, error_message=None):
    conn = get_db()
    if status == "completed":
        conn.execute(
            """UPDATE ai_tasks SET status = ?, result = ?, completed_at = CURRENT_TIMESTAMP WHERE id = ?""",
            (status, result, task_id)
        )
    elif status == "failed":
        conn.execute(
            """UPDATE ai_tasks SET status = ?, error_message = ?, completed_at = CURRENT_TIMESTAMP WHERE id = ?""",
            (status, error_message, task_id)
        )
    else:
        conn.execute("UPDATE ai_tasks SET status = ? WHERE id = ?", (status, task_id))
    conn.commit()
    conn.close()


def get_tasks_by_article(article_id):
    conn = get_db()
    tasks = conn.execute(
        """SELECT * FROM ai_tasks WHERE article_id = ? ORDER BY requested_at DESC""",
        (article_id,)
    ).fetchall()
    conn.close()
    return tasks


# ============================================================
# 微信公众号账号管理
# ============================================================

def create_account(user_id, name, wechat_id=None, positioning=None, track=None,
                   audience=None, style=None, notes=None):
    conn = get_db()
    c = conn.execute(
        """INSERT INTO accounts (user_id, name, wechat_id, positioning, track, audience, style, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (user_id, name, wechat_id, positioning, track, audience, style, notes)
    )
    conn.commit()
    aid = c.lastrowid
    conn.close()
    return aid


def get_account_for_article(article_id):
    """
    根据 article_id 反查它绑定的账号画像。
    返回 dict（含 name/positioning/track/audience/style/notes），
    无关联账号或账号被删时返回 None。
    用于 AI 写作时注入账号上下文（Phase 9）。
    """
    conn = get_db()
    row = conn.execute(
        """
        SELECT a.id, a.name, a.positioning, a.track, a.audience, a.style, a.notes
        FROM accounts a
        JOIN articles art ON art.account_id = a.id
        WHERE art.id = ?
        """,
        (article_id,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_account_by_id(account_id):
    conn = get_db()
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    conn.close()
    return account


def get_accounts_by_user(user_id):
    conn = get_db()
    accounts = conn.execute(
        """SELECT a.*, u.display_name, u.username,
                  (SELECT COUNT(*) FROM articles WHERE account_id = a.id) AS article_count,
                  (SELECT MAX(updated_at) FROM articles WHERE account_id = a.id) AS last_active
           FROM accounts a
           LEFT JOIN users u ON a.user_id = u.id
           WHERE a.user_id = ?
           ORDER BY a.created_at DESC""",
        (user_id,)
    ).fetchall()
    conn.close()
    return accounts


def get_all_accounts():
    """Admin 总览用，返回所有账号+所属用户信息+文章统计"""
    conn = get_db()
    accounts = conn.execute(
        """SELECT a.*, u.display_name, u.username,
                  (SELECT COUNT(*) FROM articles WHERE account_id = a.id) AS article_count,
                  (SELECT MAX(updated_at) FROM articles WHERE account_id = a.id) AS last_active
           FROM accounts a
           LEFT JOIN users u ON a.user_id = u.id
           ORDER BY a.created_at DESC"""
    ).fetchall()
    conn.close()
    return accounts


def update_account(account_id, **kwargs):
    conn = get_db()
    allowed = ("name", "wechat_id", "positioning", "track", "audience", "style", "notes")
    for key, value in kwargs.items():
        if key in allowed:
            conn.execute(
                f"UPDATE accounts SET {key} = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (value, account_id)
            )
    conn.commit()
    conn.close()


def delete_account(account_id):
    conn = get_db()
    # 外键关联清理
    conn.execute("DELETE FROM account_reports WHERE account_id = ?", (account_id,))
    conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    conn.commit()
    conn.close()


# ============================================================
# 账号运营分析报告
# ============================================================

def create_account_report(account_id, report_type="operations", period_start=None,
                          period_end=None, summary=None, suggestions=None, topic_ideas=None):
    conn = get_db()
    c = conn.execute(
        """INSERT INTO account_reports (account_id, report_type, period_start, period_end,
           summary, suggestions, topic_ideas)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (account_id, report_type, period_start, period_end, summary, suggestions, topic_ideas)
    )
    conn.commit()
    rid = c.lastrowid
    conn.close()
    return rid


def get_reports_by_account(account_id, limit=20):
    conn = get_db()
    reports = conn.execute(
        """SELECT * FROM account_reports WHERE account_id = ? ORDER BY generated_at DESC LIMIT ?""",
        (account_id, limit)
    ).fetchall()
    conn.close()
    return reports


def delete_account_report(report_id):
    conn = get_db()
    conn.execute("DELETE FROM account_reports WHERE id = ?", (report_id,))
    conn.commit()
    conn.close()


# ============================================================
# 手动录入文章（关联到公众号账号）
# ============================================================

def create_manual_article(account_id, title, created_by, source_url=None,
                          published_at=None, content=None, word_count=0,
                          reads=0, likes=0, shares=0,
                          comments=0, favorites=0, follow_subs=0):
    """创建手动录入的文章（非系统流程产出），同时写入指标数据"""
    conn = get_db()
    pub_time = published_at or datetime.now().isoformat()
    c = conn.execute(
        """INSERT INTO articles (title, source_url, status, word_count, content,
           created_by, account_id, published_at)
           VALUES (?, ?, 'published', ?, ?, ?, ?, ?)""",
        (title, source_url, word_count, content, created_by, account_id, pub_time)
    )
    article_id = c.lastrowid

    # 写入初始指标
    metric_date = (published_at or datetime.now().isoformat())[:10]
    conn.execute(
        """INSERT INTO article_metrics
           (article_id, metric_date, reads, likes, shares, comments, favorites, follow_subs, imported_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (article_id, metric_date, reads, likes, shares, comments, favorites, follow_subs, created_by)
    )

    # 写编辑记录
    conn.execute(
        """INSERT INTO article_edits (article_id, user_id, action)
           VALUES (?, ?, 'manual_import')""",
        (article_id, created_by)
    )

    conn.commit()
    conn.close()
    return article_id


# ============================================================
# Admin 总览
# ============================================================

def get_admin_overview(days=30):
    """Admin 总览：平台 + 成员 + 账号 + 30天趋势
    返回 dict:
      totals: {users, accounts, articles, metrics_rows, total_reads, total_likes, total_shares}
      users:  [{id, username, display_name, role, is_active, account_count,
                total_articles, total_reads, total_likes, total_shares,
                accounts: [{id, name, track, article_count, reads, likes, shares}]}]
      trend_30d: [{date, reads, likes, shares, articles_published}]
    """
    import json
    from datetime import datetime, timedelta

    conn = get_db()
    conn.row_factory = None  # 走默认 tuple，最后手工转

    # ---------- 1. 平台总览 ----------
    platform = conn.execute("""
        SELECT
          (SELECT COUNT(*) FROM users) AS users,
          (SELECT COUNT(*) FROM accounts) AS accounts,
          (SELECT COUNT(*) FROM articles) AS articles,
          (SELECT COUNT(*) FROM article_metrics) AS metrics_rows,
          (SELECT COALESCE(SUM(reads),0)   FROM article_metrics) AS total_reads,
          (SELECT COALESCE(SUM(likes),0)   FROM article_metrics) AS total_likes,
          (SELECT COALESCE(SUM(shares),0)  FROM article_metrics) AS total_shares
    """).fetchone()
    totals = {
        "users": platform[0], "accounts": platform[1], "articles": platform[2],
        "metrics_rows": platform[3],
        "total_reads": platform[4] or 0, "total_likes": platform[5] or 0, "total_shares": platform[6] or 0,
    }

    # ---------- 2. 每个成员的总览 ----------
    # 用一个 CTE 一次性聚合账号维度的数据，避免 N+1
    user_rows = conn.execute("""
        SELECT
          u.id, u.username, u.display_name, u.role, u.is_active,
          COUNT(DISTINCT a.id)  AS account_count,
          COALESCE(SUM(ac_agg.article_count), 0)  AS total_articles,
          COALESCE(SUM(ac_agg.total_reads), 0)    AS total_reads,
          COALESCE(SUM(ac_agg.total_likes), 0)    AS total_likes,
          COALESCE(SUM(ac_agg.total_shares), 0)   AS total_shares
        FROM users u
        LEFT JOIN accounts a ON a.user_id = u.id
        LEFT JOIN (
          SELECT
            art.account_id,
            COUNT(DISTINCT art.id) AS article_count,
            COALESCE(SUM(m.reads), 0)  AS total_reads,
            COALESCE(SUM(m.likes), 0)  AS total_likes,
            COALESCE(SUM(m.shares), 0) AS total_shares
          FROM articles art
          LEFT JOIN article_metrics m ON m.article_id = art.id
          WHERE art.account_id IS NOT NULL
          GROUP BY art.account_id
        ) ac_agg ON ac_agg.account_id = a.id
        GROUP BY u.id
        ORDER BY u.role DESC, u.id
    """).fetchall()

    users = []
    for r in user_rows:
        uid = r[0]
        # 每个用户下的账号详情
        acc_rows = conn.execute("""
            SELECT
              a.id, a.name, a.track,
              COUNT(DISTINCT art.id) AS article_count,
              COALESCE(SUM(m.reads),0)  AS total_reads,
              COALESCE(SUM(m.likes),0)  AS total_likes,
              COALESCE(SUM(m.shares),0) AS total_shares
            FROM accounts a
            LEFT JOIN articles art ON art.account_id = a.id
            LEFT JOIN article_metrics m ON m.article_id = art.id
            WHERE a.user_id = ?
            GROUP BY a.id
            ORDER BY a.created_at DESC
        """, (uid,)).fetchall()

        accounts = [{
            "id": ar[0], "name": ar[1], "track": ar[2],
            "article_count": ar[3] or 0,
            "total_reads": ar[4] or 0, "total_likes": ar[5] or 0, "total_shares": ar[6] or 0,
        } for ar in acc_rows]

        users.append({
            "id": uid, "username": r[1], "display_name": r[2],
            "role": r[3], "is_active": bool(r[4]),
            "account_count": r[5] or 0,
            "total_articles": r[6] or 0,
            "total_reads": r[7] or 0, "total_likes": r[8] or 0, "total_shares": r[9] or 0,
            "accounts": accounts,
        })

    # ---------- 3. 30天日趋势 ----------
    cutoff_date = (datetime.now() - timedelta(days=days-1)).strftime("%Y-%m-%d")
    trend_rows = conn.execute("""
        SELECT
          m.metric_date,
          COALESCE(SUM(m.reads),0)  AS reads,
          COALESCE(SUM(m.likes),0)  AS likes,
          COALESCE(SUM(m.shares),0) AS shares,
          COUNT(DISTINCT m.article_id) AS articles_with_data
        FROM article_metrics m
        WHERE m.metric_date >= ?
        GROUP BY m.metric_date
        ORDER BY m.metric_date
    """, (cutoff_date,)).fetchall()
    trend = [{
        "date": tr[0], "reads": tr[1] or 0, "likes": tr[2] or 0, "shares": tr[3] or 0,
        "articles_with_data": tr[4] or 0,
    } for tr in trend_rows]

    # 发文数趋势（基于 articles.published_at）
    pub_rows = conn.execute("""
        SELECT
          substr(published_at, 1, 10) AS pub_date,
          COUNT(*) AS cnt
        FROM articles
        WHERE published_at IS NOT NULL
          AND substr(published_at, 1, 10) >= ?
        GROUP BY pub_date
        ORDER BY pub_date
    """, (cutoff_date,)).fetchall()
    pub_map = {pr[0]: pr[1] for pr in pub_rows}
    for t in trend:
        t["articles_published"] = pub_map.get(t["date"], 0)

    conn.close()
    return {
        "totals": totals,
        "users": users,
        "trend_30d": trend,
        "period_days": days,
    }
