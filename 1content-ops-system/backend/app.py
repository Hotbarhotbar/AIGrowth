#!/usr/bin/env python3
"""Flask 主应用 - 内容运营协作系统后端 (JWT认证)"""

import os
import sys
import csv
import io
import json
import threading
import time
import re
from datetime import datetime

from flask import Flask, request, jsonify, make_response, send_from_directory
from werkzeug.security import generate_password_hash

# 确保能找到 db_manager 和 auth
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db_manager
import auth
import ai_writer
import ai_helper

# 知识库基础路径
KNOWLEDGE_BASE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "knowledge-base")

app = Flask(__name__, static_folder=None)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "content-ops-secret-key-2024")

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


# ============================================================
# 认证路由
# ============================================================

@app.post("/api/auth/login")
def api_login():
    data = request.get_json()
    if not data or not data.get("username") or not data.get("password"):
        return jsonify({"error": "请输入用户名和密码"}), 400

    user, token, error = auth.login(data["username"], data["password"])
    if error:
        return jsonify({"error": error}), 401

    resp = make_response(jsonify({
        **auth.to_dict(user),
        "token": token,
    }))
    # 设置 httpOnly Cookie，2小时过期
    resp.set_cookie(
        auth.JWT_COOKIE_NAME, token,
        httponly=True,
        max_age=auth.JWT_EXP_HOURS * 3600,
        samesite="Lax",
    )
    return resp


@app.post("/api/auth/logout")
def api_logout():
    resp = make_response(jsonify({"message": "已登出"}))
    resp.delete_cookie(auth.JWT_COOKIE_NAME)
    return resp


@app.get("/api/auth/me")
@auth.login_required
def api_me():
    user = auth.get_current_user()
    return jsonify(auth.to_dict(user))


# ============================================================
# 选题路由
# ============================================================

@app.get("/api/topics")
@auth.login_required
def api_topics():
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 10, type=int)
    category = request.args.get("category")
    topics, total = db_manager.get_topics_paginated(page=page, per_page=per_page, category=category)
    total_pages = max(1, (total + per_page - 1) // per_page)
    return jsonify({
        "items": [dict(t) for t in topics],
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages
    })


@app.get("/api/topics/stats")
@auth.login_required
def api_topic_stats():
    days = request.args.get("days", 7, type=int)
    stats = db_manager.get_topic_stats(days=days)
    return jsonify([dict(s) for s in stats])


@app.get("/api/topics/<int:topic_id>")
@auth.login_required
def api_topic_detail(topic_id):
    topic = db_manager.get_topic_by_id(topic_id)
    if not topic:
        return jsonify({"error": "选题不存在"}), 404
    selections = db_manager.get_topic_selections(topic_id)
    result = dict(topic)
    result["selections"] = [dict(s) for s in selections]
    return jsonify(result)


@app.post("/api/topics/<int:topic_id>/select")
@auth.login_required
def api_select_topic(topic_id):
    user_id = request.user_id
    topic = db_manager.get_topic_by_id(topic_id)
    if not topic:
        return jsonify({"error": "选题不存在"}), 404
    db_manager.select_topic(topic_id, user_id)
    selections = db_manager.get_topic_selections(topic_id)
    return jsonify({
        "message": "选题成功",
        "selections": [dict(s) for s in selections]
    })


# ============================================================
# 文章路由
# ============================================================

@app.get("/api/articles")
@auth.login_required
def api_articles():
    status = request.args.get("status")
    limit = request.args.get("limit", 50, type=int)
    offset = request.args.get("offset", 0, type=int)
    articles = db_manager.get_articles(status=status, limit=limit, offset=offset)
    return jsonify([dict(a) for a in articles])


@app.get("/api/articles/<int:article_id>")
@auth.login_required
def api_article_detail(article_id):
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404
    edits = db_manager.get_article_edits(article_id)
    tasks = db_manager.get_tasks_by_article(article_id)
    result = dict(article)
    result["edits"] = [dict(e) for e in edits]
    result["tasks"] = [dict(t) for t in tasks]
    return jsonify(result)


@app.post("/api/articles")
@auth.login_required
def api_create_article():
    data = request.get_json()
    if not data or not data.get("topic_id") or not data.get("title"):
        return jsonify({"error": "缺少选题ID或标题"}), 400

    user_id = request.user_id
    article_id = db_manager.create_article(
        topic_id=data["topic_id"],
        title=data["title"],
        created_by=user_id
    )
    # Phase 9：创建文章时可选绑定账号，使 AI 写作能注入账号画像
    account_id = data.get("account_id")
    if account_id is not None:
        account = db_manager.get_account_by_id(account_id)
        if not account:
            return jsonify({"error": "账号不存在"}), 404
        if account["user_id"] != user_id and request.user_role != "admin":
            return jsonify({"error": "无权操作该账号"}), 403
        db_manager.set_article_account(article_id, account_id)
    # 自动选择选题
    db_manager.select_topic(data["topic_id"], user_id)
    return jsonify({"id": article_id, "message": "文章已创建", "account_id": account_id}), 201


@app.put("/api/articles/<int:article_id>")
@auth.login_required
def api_update_article(article_id):
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    data = request.get_json()
    user_id = request.user_id
    allowed = ("title", "content", "formatted_content", "word_count")
    update_data = {k: v for k, v in data.items() if k in allowed}

    if update_data:
        db_manager.update_article(article_id, user_id, **update_data)

    return jsonify({"message": "更新成功"})


@app.post("/api/articles/<int:article_id>/submit-layout")
@auth.login_required
def api_submit_layout(article_id):
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    user_id = request.user_id
    db_manager.update_article(article_id, user_id, status="formatting")
    db_manager.create_ai_task("layout", user_id, article_id=article_id)
    return jsonify({"message": "已提交排版，AI处理中"})


@app.post("/api/articles/<int:article_id>/complete")
@auth.login_required
def api_complete_article(article_id):
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    user_id = request.user_id
    db_manager.update_article(article_id, user_id, status="completed")
    return jsonify({"message": "文章已完成"})


@app.post("/api/articles/<int:article_id>/publish")
@auth.login_required
def api_publish_article(article_id):
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    user_id = request.user_id
    # Phase 9：可选 account_id，发布时把文章绑定到指定公众号账号
    data = request.get_json(silent=True) or {}
    account_id = data.get("account_id")
    if account_id is not None:
        account = db_manager.get_account_by_id(account_id)
        if not account:
            return jsonify({"error": "账号不存在"}), 404
        # 权限校验：member 只能绑定到自己的账号；admin 可以绑定到任意账号
        if account["user_id"] != user_id and request.user_role != "admin":
            return jsonify({"error": "无权操作该账号"}), 403
        db_manager.set_article_account(article_id, account_id)

    db_manager.update_article(article_id, user_id, status="published",
                              published_at=datetime.now().isoformat())
    return jsonify({"message": "已标记为已发布", "account_id": account_id})


@app.delete("/api/articles/<int:article_id>")
@auth.login_required
def api_delete_article(article_id):
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404
    db_manager.delete_article(article_id)
    return jsonify({"message": "已删除"})


# ============================================================
# AI任务路由
# ============================================================

@app.post("/api/tasks/write")
@auth.login_required
def api_request_write():
    data = request.get_json()
    article_id = data.get("article_id")
    custom_prompt = data.get("custom_prompt", "")
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    user_id = request.user_id
    db_manager.update_article(article_id, user_id, status="writing")
    task_id = db_manager.create_ai_task("write", user_id, article_id=article_id)

    # 后台线程实际执行AI写作（非阻塞）
    thread = threading.Thread(
        target=_execute_ai_writing,
        args=(article_id, task_id, user_id, custom_prompt),
        daemon=True
    )
    thread.start()

    return jsonify({"task_id": task_id, "message": "AI写作任务已提交", "status": "writing"})


def _execute_ai_writing(article_id, task_id, user_id, custom_prompt=""):
    """后台执行AI写作——生成文章内容并回写到数据库"""
    try:
        # 模拟思考时间
        time.sleep(2)

        article = db_manager.get_article_by_id(article_id)
        if not article:
            return

        title = article["title"] or "未命名文章"
        topic_info = ""
        if article["topic_id"]:
            topic = db_manager.get_topic_by_id(article["topic_id"])
            if topic:
                source = topic["source"] if topic["source"] else "未知"
                summary = topic["summary"] if topic["summary"] else (topic["topic_reason"] if topic["topic_reason"] else "暂无")
                topic_info = f"\n\n## 选题背景\n来源：{source}\n摘要：{summary}\n"

        # Phase 9：注入关联账号画像（定位/受众/风格），让 AI 写作贴合公众号调性
        topic_info += _build_account_writing_context(article_id)

        # 加载知识库内容
        kb_context = _load_knowledge_context()

        # 生成文章内容（通过 ai_writer 模块，支持 template/DeepSeek/OpenAI/混元）
        content = ai_writer.generate_article(title, topic_info, kb_context, custom_prompt)

        # 更新文章内容和状态
        db_manager.update_article(
            article_id, user_id,
            content=content,
            word_count=len(content),
            status="written"
        )
        db_manager.update_task_status(task_id, "completed", result=f"生成 {len(content)} 字")

        # 记录编辑
        conn = db_manager.get_db()
        conn.execute(
            """INSERT INTO article_edits (article_id, user_id, action)
               VALUES (?, ?, 'ai_write')""",
            (article_id, user_id)
        )
        conn.commit()
        conn.close()

    except Exception as e:
        try:
            db_manager.update_article(article_id, user_id, status="topic_selected")
            db_manager.update_task_status(task_id, "failed", error_message=str(e))
        except:
            pass


def _build_account_writing_context(article_id):
    """
    Phase 9：根据 article_id 查关联账号，生成「账号定位要求」注入片段。
    无关联账号或画像为空时返回空串，避免污染 prompt。
    """
    account = db_manager.get_account_for_article(article_id)
    if not account:
        return ""
    # 至少要有一个非空画像字段，否则不注入
    fields = ["name", "positioning", "track", "audience", "style", "notes"]
    has_content = any((account.get(f) or "").strip() for f in fields)
    if not has_content:
        return ""

    lines = ["", "## 账号定位要求（必须严格遵守）", ""]
    label_map = {
        "name": "目标公众号",
        "positioning": "账号定位/人设",
        "track": "所在赛道",
        "audience": "目标读者",
        "style": "内容风格",
        "notes": "其他要求",
    }
    for f in fields:
        v = (account.get(f) or "").strip()
        if v:
            lines.append(f"- {label_map[f]}：{v}")
    lines.append("")
    lines.append("文章的语气、案例选择、术语深度、CTA 都要与上述账号画像一致，"
                 "不要写成与目标账号调性不符的通用内容。")
    return "\n".join(lines)


def _load_knowledge_context():
    """加载知识库内容作为AI写作上下文"""
    context_parts = []
    kb_files = {
        "product/positioning.md": "产品定位",
        "company/data.md": "公司数据",
        "updates/changelog.md": "产品更新",
        "writing/style-guide.md": "写作风格指南"
    }
    for rel_path, label in kb_files.items():
        full_path = os.path.join(KNOWLEDGE_BASE_DIR, rel_path)
        if os.path.exists(full_path):
            try:
                with open(full_path, "r", encoding="utf-8") as f:
                    content = f.read()[:2000]  # 限制长度
                context_parts.append(f"【{label}】\n{content}")
            except:
                pass
    return "\n\n".join(context_parts) if context_parts else ""


@app.post("/api/tasks/layout")
@auth.login_required
def api_request_layout():
    data = request.get_json()
    article_id = data.get("article_id")
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    user_id = request.user_id
    db_manager.update_article(article_id, user_id, status="formatting")
    task_id = db_manager.create_ai_task("layout", user_id, article_id=article_id)
    return jsonify({"task_id": task_id, "message": "AI排版任务已提交"})


@app.post("/api/tasks/analyze")
@auth.login_required
def api_request_analyze():
    data = request.get_json()
    article_id = data.get("article_id")
    user_id = request.user_id
    task_id = db_manager.create_ai_task("analyze", user_id, article_id=article_id)
    return jsonify({"task_id": task_id, "message": "AI分析任务已提交"})


@app.get("/api/tasks")
@auth.login_required
def api_tasks():
    article_id = request.args.get("article_id", type=int)
    if article_id:
        tasks = db_manager.get_tasks_by_article(article_id)
    else:
        tasks = db_manager.get_pending_tasks()
    return jsonify([dict(t) for t in tasks])


@app.get("/api/tasks/<int:task_id>")
@auth.login_required
def api_task_detail(task_id):
    task = db_manager.get_task_by_id(task_id)
    if not task:
        return jsonify({"error": "任务不存在"}), 404
    return jsonify(dict(task))


# ============================================================
# 数据指标路由
# ============================================================

@app.get("/api/metrics/<int:article_id>")
@auth.login_required
def api_metrics(article_id):
    metrics = db_manager.get_metrics(article_id)
    return jsonify([dict(m) for m in metrics])


@app.get("/api/metrics")
@auth.login_required
def api_all_metrics():
    summary = db_manager.get_all_metrics_summary()
    return jsonify([dict(s) for s in summary])


@app.post("/api/metrics/import")
@auth.login_required
def api_import_metrics():
    if "file" not in request.files:
        return jsonify({"error": "请上传文件"}), 400

    file = request.files["file"]
    article_id = request.form.get("article_id", type=int)
    account_id = request.form.get("account_id", type=int)
    match_by_title = request.form.get("match_by_title", "").lower() in ("1", "true", "yes")

    user = auth.get_current_user()
    user_id = request.user_id

    # === 三种合法模式：article_id 单独；account_id + match_by_title；account_id 单独（兜底）===
    if not article_id and not account_id:
        return jsonify({"error": "请提供 article_id 或 account_id"}), 400

    if account_id:
        acc = db_manager.get_account_by_id(account_id)
        if not acc:
            return jsonify({"error": "账号不存在"}), 404
        if user["role"] != "admin" and acc["user_id"] != user_id:
            return jsonify({"error": "无权操作此账号"}), 403

    content = file.read().decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(content))
    rows = [dict(r) for r in reader]

    # === 模式 A：按账号 + 标题自动匹配 ===
    if account_id and match_by_title:
        title_col = None
        for candidate in ("article_title", "title", "文章标题", "标题"):
            if candidate in reader.fieldnames:
                title_col = candidate
                break
        if not title_col:
            return jsonify({
                "error": "CSV 中找不到「文章标题」列。请包含「文章标题」字段或改用文章ID直接导入。",
                "fieldnames": list(reader.fieldnames or []),
            }), 400

        # 解析每行的指标
        parsed_rows = []
        titles = []
        for row in rows:
            m = {
                "metric_date": row.get("metric_date") or row.get("日期"),
                "reads": int(float(row.get("reads", row.get("阅读量", 0)) or 0)),
                "likes": int(float(row.get("likes", row.get("点赞", 0)) or 0)),
                "shares": int(float(row.get("shares", row.get("分享", 0)) or 0)),
                "comments": int(float(row.get("comments", row.get("评论", 0)) or 0)),
                "favorites": int(float(row.get("favorites", row.get("收藏", 0)) or 0)),
                "follow_subs": int(float(row.get("follow_subs", row.get("关注", 0)) or 0)),
            }
            t = (row.get(title_col) or "").strip()
            m["_title"] = t
            parsed_rows.append(m)
            titles.append(t)

        title_map = db_manager.get_articles_by_titles_in_account(account_id, titles)

        imported = 0
        skipped = []
        for m in parsed_rows:
            t = m.pop("_title", "")
            if not t:
                skipped.append({"title": "", "reason": "标题为空"})
                continue
            key = db_manager._normalize_title(t)
            art = title_map.get(key)
            if not art:
                skipped.append({"title": t, "reason": "在账号下未找到匹配文章"})
                continue
            # 自动绑定账号（保险：若文章尚未绑定该账号则补上）
            db_manager.import_metrics(art["id"], [m], user_id)
            imported += 1

        return jsonify({
            "message": f"成功导入 {imported} 篇，跳过 {len(skipped)} 篇",
            "imported": imported,
            "skipped": skipped,
            "account_id": account_id,
            "mode": "title_match",
        })

    # === 模式 B：直接 article_id（保持原行为） ===
    if not article_id:
        return jsonify({"error": "缺少文章ID"}), 400

    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    metrics_data = []
    for row in rows:
        metrics_data.append({
            "metric_date": row.get("metric_date") or row.get("日期"),
            "reads": int(float(row.get("reads", row.get("阅读量", 0)) or 0)),
            "likes": int(float(row.get("likes", row.get("点赞", 0)) or 0)),
            "shares": int(float(row.get("shares", row.get("分享", 0)) or 0)),
            "comments": int(float(row.get("comments", row.get("评论", 0)) or 0)),
            "favorites": int(float(row.get("favorites", row.get("收藏", 0)) or 0)),
            "follow_subs": int(float(row.get("follow_subs", row.get("关注", 0)) or 0)),
        })

    db_manager.import_metrics(article_id, metrics_data, user_id)
    return jsonify({
        "message": f"已导入 {len(metrics_data)} 条数据",
        "imported": len(metrics_data),
        "article_id": article_id,
        "mode": "single_article",
    })


# ============================================================
# 报告路由
# ============================================================

@app.get("/api/reports")
@auth.login_required
def api_reports():
    article_id = request.args.get("article_id", type=int)
    limit = request.args.get("limit", 20, type=int)
    reports = db_manager.get_reports(article_id=article_id, limit=limit)
    return jsonify([dict(r) for r in reports])


# ============================================================
# 知识库路由
# ============================================================

@app.get("/api/knowledge")
@auth.login_required
def api_knowledge():
    category = request.args.get("category")
    items = db_manager.get_knowledge(category=category)
    return jsonify([dict(i) for i in items])


@app.post("/api/knowledge/import")
@auth.login_required
def api_import_knowledge():
    if "file" not in request.files:
        return jsonify({"error": "请上传文件"}), 400

    file = request.files["file"]
    category = request.form.get("category", "general")
    user_id = request.user_id

    filename = file.filename
    if filename.endswith(".md"):
        content = file.read().decode("utf-8")
        title = filename.replace(".md", "")
        kid = db_manager.add_knowledge(category, title, content, filename, "md", user_id)
        return jsonify({"id": kid, "message": "MD文件已导入"})
    elif filename.endswith(".pdf"):
        upload_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                  "knowledge-base", "import", "pdf")
        os.makedirs(upload_dir, exist_ok=True)
        filepath = os.path.join(upload_dir, filename)
        file.save(filepath)
        title = filename.replace(".pdf", "")
        content = f"[PDF文件: {filename}]"
        kid = db_manager.add_knowledge(category, title, content, filepath, "pdf", user_id)
        return jsonify({"id": kid, "message": "PDF文件已导入"})
    else:
        return jsonify({"error": "仅支持MD和PDF文件"}), 400


# ============================================================
# 管理员路由
# ============================================================

@app.get("/api/admin/overview")
@auth.admin_required
def api_admin_overview():
    """平台总览：用户/账号/文章/数据 + 30天趋势
    Query: ?days=30 (默认 30)
    """
    days = request.args.get("days", default=30, type=int)
    if days < 1 or days > 365:
        return jsonify({"error": "days 必须在 1-365 之间"}), 400
    overview = db_manager.get_admin_overview(days=days)
    return jsonify(overview)


@app.get("/api/admin/users")
@auth.admin_required
def api_admin_users():
    users = db_manager.get_all_users()
    return jsonify([dict(u) for u in users])


@app.post("/api/admin/users")
@auth.admin_required
def api_admin_create_user():
    data = request.get_json()
    if not data or not data.get("username") or not data.get("password"):
        return jsonify({"error": "缺少用户名或密码"}), 400

    existing = db_manager.get_user_by_username(data["username"])
    if existing:
        return jsonify({"error": "用户名已存在"}), 400

    password_hash = generate_password_hash(data["password"], method="pbkdf2:sha256")
    role = data.get("role", "member")
    display_name = data.get("display_name", data["username"])
    user_id = db_manager.create_user(data["username"], password_hash, display_name, role)
    return jsonify({"id": user_id, "message": "用户已创建"}), 201


@app.get("/api/admin/users/<int:user_id>")
@auth.admin_required
def api_admin_user_detail(user_id):
    """管理员查看单个用户详情（含密码哈希）"""
    user = db_manager.get_user_by_id(user_id)
    if not user:
        return jsonify({"error": "用户不存在"}), 404
    return jsonify(dict(user))


@app.put("/api/admin/users/<int:user_id>")
@auth.admin_required
def api_admin_update_user(user_id):
    data = request.get_json()
    update_data = {}
    if "display_name" in data:
        update_data["display_name"] = data["display_name"]
    if "role" in data:
        update_data["role"] = data["role"]
    if "is_active" in data:
        update_data["is_active"] = data["is_active"]
    if "password" in data:
        update_data["password_hash"] = generate_password_hash(
            data["password"], method="pbkdf2:sha256")

    if update_data:
        db_manager.update_user(user_id, **update_data)

    return jsonify({"message": "用户已更新"})


# ============================================================
# 账号管理路由
# ============================================================

@app.get("/api/accounts")
@auth.login_required
def api_accounts():
    user = auth.get_current_user()
    if user["role"] == "admin":
        accounts = db_manager.get_all_accounts()
    else:
        accounts = db_manager.get_accounts_by_user(user["id"])
    return jsonify([dict(a) for a in accounts])


@app.post("/api/accounts")
@auth.login_required
def api_create_account():
    data = request.get_json()
    if not data or not data.get("name"):
        return jsonify({"error": "请填写账号名称"}), 400
    user_id = request.user_id
    aid = db_manager.create_account(
        user_id=user_id,
        name=data["name"],
        wechat_id=data.get("wechat_id"),
        positioning=data.get("positioning"),
        track=data.get("track"),
        audience=data.get("audience"),
        style=data.get("style"),
        notes=data.get("notes")
    )
    return jsonify({"id": aid, "message": "账号已创建"}), 201


@app.get("/api/accounts/<int:account_id>")
@auth.login_required
def api_account_detail(account_id):
    account = db_manager.get_account_by_id(account_id)
    if not account:
        return jsonify({"error": "账号不存在"}), 404
    return jsonify(dict(account))


@app.get("/api/accounts/<int:account_id>/articles")
@auth.login_required
def api_account_articles(account_id):
    """账号详情页用：返回该账号绑定的所有文章（按更新时间倒序）"""
    account = db_manager.get_account_by_id(account_id)
    if not account:
        return jsonify({"error": "账号不存在"}), 404
    articles = db_manager.get_articles_by_account(account_id)
    return jsonify([dict(a) for a in articles])


@app.put("/api/accounts/<int:account_id>")
@auth.login_required
def api_update_account(account_id):
    account = db_manager.get_account_by_id(account_id)
    if not account:
        return jsonify({"error": "账号不存在"}), 404
    user = auth.get_current_user()
    if user["role"] != "admin" and account["user_id"] != user["id"]:
        return jsonify({"error": "无权修改此账号"}), 403

    data = request.get_json()
    allowed = ("name", "wechat_id", "positioning", "track", "audience", "style", "notes")
    update_data = {k: v for k, v in data.items() if k in allowed}
    if update_data:
        db_manager.update_account(account_id, **update_data)
    return jsonify({"message": "已更新"})


@app.delete("/api/accounts/<int:account_id>")
@auth.login_required
def api_delete_account(account_id):
    account = db_manager.get_account_by_id(account_id)
    if not account:
        return jsonify({"error": "账号不存在"}), 404
    user = auth.get_current_user()
    if user["role"] != "admin" and account["user_id"] != user["id"]:
        return jsonify({"error": "无权删除此账号"}), 403
    db_manager.delete_account(account_id)
    return jsonify({"message": "已删除"})


@app.post("/api/accounts/<int:account_id>/articles")
@auth.login_required
def api_account_add_article(account_id):
    """手动录入文章数据到指定账号"""
    account = db_manager.get_account_by_id(account_id)
    if not account:
        return jsonify({"error": "账号不存在"}), 404
    user = auth.get_current_user()
    if user["role"] != "admin" and account["user_id"] != user["id"]:
        return jsonify({"error": "无权操作此账号"}), 403

    data = request.get_json()
    if not data or not data.get("title"):
        return jsonify({"error": "请填写文章标题"}), 400

    article_id = db_manager.create_manual_article(
        account_id=account_id,
        title=data["title"],
        source_url=data.get("source_url"),
        published_at=data.get("published_at"),
        created_by=user["id"],
        content=data.get("content"),
        word_count=data.get("word_count", 0),
        reads=data.get("reads", 0),
        likes=data.get("likes", 0),
        shares=data.get("shares", 0),
        comments=data.get("comments", 0),
        favorites=data.get("favorites", 0),
        follow_subs=data.get("follow_subs", 0)
    )
    return jsonify({"id": article_id, "message": "文章数据已录入"}), 201


@app.get("/api/accounts/<int:account_id>/reports")
@auth.login_required
def api_account_reports(account_id):
    """获取账号的AI运营建议历史"""
    account = db_manager.get_account_by_id(account_id)
    if not account:
        return jsonify({"error": "账号不存在"}), 404
    user = auth.get_current_user()
    if user["role"] != "admin" and account["user_id"] != user["id"]:
        return jsonify({"error": "无权查看此账号"}), 403

    limit = request.args.get("limit", 20, type=int)
    reports = db_manager.get_reports_by_account(account_id, limit=limit)
    # 解析 topic_ideas JSON
    out = []
    for r in reports:
        d = dict(r)
        if d.get("topic_ideas"):
            try:
                d["topic_ideas"] = json.loads(d["topic_ideas"])
            except (json.JSONDecodeError, TypeError):
                d["topic_ideas"] = []
        else:
            d["topic_ideas"] = []
        out.append(d)
    return jsonify(out)


@app.get("/api/accounts/<int:account_id>/suggest-status")
@auth.login_required
def api_account_suggest_status(account_id):
    """查询账号AI建议冷却状态"""
    account = db_manager.get_account_by_id(account_id)
    if not account:
        return jsonify({"error": "账号不存在"}), 404
    user = auth.get_current_user()
    if user["role"] != "admin" and account["user_id"] != user["id"]:
        return jsonify({"error": "无权查看此账号"}), 403

    allowed, remaining = ai_helper.check_cooldown(account_id)
    last_reports = db_manager.get_reports_by_account(account_id, limit=1)
    last_at = last_reports[0]["generated_at"] if last_reports else None
    return jsonify({
        "allowed": allowed,
        "cooldown_remaining": remaining,
        "cooldown_total": ai_helper.SUGGEST_COOLDOWN_SEC,
        "last_report_at": last_at,
    })


@app.post("/api/accounts/<int:account_id>/suggest")
@auth.login_required
def api_account_suggest(account_id):
    """触发AI运营建议生成（手动同步调用，前端轮询结果）"""
    account = db_manager.get_account_by_id(account_id)
    if not account:
        return jsonify({"error": "账号不存在"}), 404
    user = auth.get_current_user()
    if user["role"] != "admin" and account["user_id"] != user["id"]:
        return jsonify({"error": "无权操作此账号"}), 403

    result = ai_helper.generate_account_suggestion(account_id)

    # 冷却中
    if result.get("code") == "cooldown":
        return jsonify(result), 429

    return jsonify(result)


# ============================================================
# 静态文件服务（带JWT认证拦截）
# ============================================================

AUTH_WHITELIST = {"/login.html", "/api/auth/login", "/api/auth/logout"}


def _check_auth_for_static():
    """检查 JWT，已登录返回 True，否则返回 False"""
    token = request.cookies.get(auth.JWT_COOKIE_NAME)
    if not token:
        return False
    payload = auth.decode_token(token)
    if not payload:
        return False
    request.user_id = payload["user_id"]
    request.user_role = payload["role"]
    return True


@app.route("/")
@app.route("/login.html")
def serve_static_root():
    path = request.path
    # login.html 和登录 API 无需认证
    if path == "/login.html":
        return send_from_directory(FRONTEND_DIR, "login.html")

    # 其他所有页面检查 JWT
    if not _check_auth_for_static():
        return send_from_directory(FRONTEND_DIR, "login.html")

    return send_from_directory(FRONTEND_DIR, "index.html")


@app.route("/<path:path>")
def static_files(path):
    # CSS/JS/图片等静态资源直接放行（不影响安全）
    if path.endswith((".css", ".js", ".png", ".jpg", ".svg", ".ico", ".woff", ".woff2", ".ttf")):
        file_path = os.path.join(FRONTEND_DIR, path)
        if os.path.exists(file_path):
            return send_from_directory(FRONTEND_DIR, path)
        return jsonify({"error": "文件不存在"}), 404

    # 其他路径（如直接访问 /topics）检查 JWT
    if not _check_auth_for_static():
        return send_from_directory(FRONTEND_DIR, "login.html")

    # 已登录 → 返回 index.html（SPA 前端接管路由）
    return send_from_directory(FRONTEND_DIR, "index.html")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
