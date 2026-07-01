#!/usr/bin/env python3
"""认证模块 - 登录/登出/会话管理"""

from functools import wraps
from flask import request, jsonify, session
from werkzeug.security import check_password_hash, generate_password_hash
import db_manager


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            return jsonify({"error": "未登录"}), 401
        return f(*args, **kwargs)
    return decorated_function


def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            return jsonify({"error": "未登录"}), 401
        user = db_manager.get_user_by_id(session["user_id"])
        if not user or user["role"] != "admin":
            return jsonify({"error": "权限不足"}), 403
        return f(*args, **kwargs)
    return decorated_function


def login(username, password):
    user = db_manager.get_user_by_username(username)
    if not user:
        return None, "用户不存在"
    if not user["is_active"]:
        return None, "账号已停用"
    if not check_password_hash(user["password_hash"], password):
        return None, "密码错误"
    return user, None


def get_current_user():
    if "user_id" not in session:
        return None
    return db_manager.get_user_by_id(session["user_id"])


def to_dict(user):
    if not user:
        return None
    return {
        "id": user["id"],
        "username": user["username"],
        "display_name": user["display_name"],
        "role": user["role"],
        "is_active": user["is_active"],
    }
