#!/usr/bin/env python3
"""Flask 主应用 - 内容运营协作系统后端"""

import os
import sys
import csv
import io
import json
from datetime import datetime

from flask import Flask, request, jsonify, session, send_from_directory
from werkzeug.security import generate_password_hash
from flask_login import LoginManager

# 确保能找到 db_manager 和 auth
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db_manager
import auth

app = Flask(__name__, static_folder=None)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "content-ops-secret-key-2024")

# ============================================================
# 认证路由
# ============================================================

@app.post("/api/auth/login")
def api_login():
    data = request.get_json()
    if not data or not data.get("username") or not data.get("password"):
        return jsonify({"error": "请输入用户名和密码"}), 400

    user, error = auth.login(data["username"], data["password"])
    if error:
        return jsonify({"error": error}), 401

    session["user_id"] = user["id"]
    return jsonify(auth.to_dict(user))


@app.post("/api/auth/logout")
def api_logout():
    session.clear()
    return jsonify({"message": "已登出"})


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
    user_id = session["user_id"]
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

    user_id = session["user_id"]
    article_id = db_manager.create_article(
        topic_id=data["topic_id"],
        title=data["title"],
        created_by=user_id
    )
    # 自动选择选题
    db_manager.select_topic(data["topic_id"], user_id)
    return jsonify({"id": article_id, "message": "文章已创建"}), 201


@app.put("/api/articles/<int:article_id>")
@auth.login_required
def api_update_article(article_id):
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    data = request.get_json()
    user_id = session["user_id"]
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

    user_id = session["user_id"]
    db_manager.update_article(article_id, user_id, status="formatting")
    db_manager.create_ai_task("layout", user_id, article_id=article_id)
    return jsonify({"message": "已提交排版，AI处理中"})


@app.post("/api/articles/<int:article_id>/complete")
@auth.login_required
def api_complete_article(article_id):
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    user_id = session["user_id"]
    db_manager.update_article(article_id, user_id, status="completed")
    return jsonify({"message": "文章已完成"})


@app.post("/api/articles/<int:article_id>/publish")
@auth.login_required
def api_publish_article(article_id):
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    user_id = session["user_id"]
    db_manager.update_article(article_id, user_id, status="published",
                              published_at=datetime.now().isoformat())
    return jsonify({"message": "已标记为已发布"})


@app.delete("/api/articles/<int:article_id>")
@auth.admin_required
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
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    user_id = session["user_id"]
    db_manager.update_article(article_id, user_id, status="writing")
    task_id = db_manager.create_ai_task("write", user_id, article_id=article_id)
    return jsonify({"task_id": task_id, "message": "AI写作任务已提交"})


@app.post("/api/tasks/layout")
@auth.login_required
def api_request_layout():
    data = request.get_json()
    article_id = data.get("article_id")
    article = db_manager.get_article_by_id(article_id)
    if not article:
        return jsonify({"error": "文章不存在"}), 404

    user_id = session["user_id"]
    db_manager.update_article(article_id, user_id, status="formatting")
    task_id = db_manager.create_ai_task("layout", user_id, article_id=article_id)
    return jsonify({"task_id": task_id, "message": "AI排版任务已提交"})


@app.post("/api/tasks/analyze")
@auth.login_required
def api_request_analyze():
    data = request.get_json()
    article_id = data.get("article_id")
    user_id = session["user_id"]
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
    if not article_id:
        return jsonify({"error": "缺少文章ID"}), 400

    content = file.read().decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(content))

    metrics_data = []
    for row in reader:
        metrics_data.append({
            "metric_date": row.get("metric_date") or row.get("日期"),
            "reads": int(row.get("reads", row.get("阅读量", 0))),
            "likes": int(row.get("likes", row.get("点赞", 0))),
            "shares": int(row.get("shares", row.get("分享", 0))),
            "comments": int(row.get("comments", row.get("评论", 0))),
            "favorites": int(row.get("favorites", row.get("收藏", 0))),
            "follow_subs": int(row.get("follow_subs", row.get("关注", 0))),
        })

    user_id = session["user_id"]
    db_manager.import_metrics(article_id, metrics_data, user_id)
    return jsonify({"message": f"已导入 {len(metrics_data)} 条数据"})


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
    user_id = session["user_id"]

    filename = file.filename
    if filename.endswith(".md"):
        content = file.read().decode("utf-8")
        title = filename.replace(".md", "")
        kid = db_manager.add_knowledge(category, title, content, filename, "md", user_id)
        return jsonify({"id": kid, "message": "MD文件已导入"})
    elif filename.endswith(".pdf"):
        # PDF需要额外处理，先保存文件
        upload_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                  "knowledge-base", "import", "pdf")
        os.makedirs(upload_dir, exist_ok=True)
        filepath = os.path.join(upload_dir, filename)
        file.save(filepath)
        # 简单提取文本（后续可增强）
        title = filename.replace(".pdf", "")
        content = f"[PDF文件: {filename}]"
        kid = db_manager.add_knowledge(category, title, content, filepath, "pdf", user_id)
        return jsonify({"id": kid, "message": "PDF文件已导入"})
    else:
        return jsonify({"error": "仅支持MD和PDF文件"}), 400


# ============================================================
# 管理员路由
# ============================================================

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
# 静态文件服务
# ============================================================

@app.route("/")
def index():
    frontend_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")
    return send_from_directory(frontend_dir, "index.html")


@app.route("/<path:path>")
def static_files(path):
    frontend_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")
    if os.path.exists(os.path.join(frontend_dir, path)):
        return send_from_directory(frontend_dir, path)
    return send_from_directory(frontend_dir, "index.html")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
