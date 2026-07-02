#!/usr/bin/env python3
"""认证模块 - JWT 登录/登出/令牌管理，2小时过期"""

import os
import time
from functools import wraps
from flask import request, jsonify, redirect
import jwt
import db_manager

# JWT 配置
JWT_SECRET = os.environ.get("JWT_SECRET_KEY", "content-ops-jwt-v2-secret-key-2026-07-long-enough")
JWT_ALGORITHM = "HS256"
JWT_EXP_HOURS = 2  # 令牌有效期：2小时
JWT_COOKIE_NAME = "auth_token"


def generate_token(user):
    """生成 JWT，返回 token 字符串"""
    now = int(time.time())
    payload = {
        "user_id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "iat": now,
        "exp": now + JWT_EXP_HOURS * 3600,
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token):
    """验证并解码 JWT，成功返回 payload，失败返回 None"""
    if not token:
        return None
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


def _get_token_from_request():
    """从请求中提取 JWT：优先 Cookie，其次 Authorization header"""
    token = request.cookies.get(JWT_COOKIE_NAME)
    if token:
        return token
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:]
    return None


def login_required(f):
    """JWT 认证装饰器 — 检查 Cookie 或 Authorization header"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        token = _get_token_from_request()
        payload = decode_token(token)
        if not payload:
            return jsonify({"error": "未登录或令牌已过期"}), 401
        # 将用户信息注入 request
        request.user_id = payload["user_id"]
        request.user_role = payload["role"]
        return f(*args, **kwargs)
    return decorated_function


def admin_required(f):
    """管理员权限装饰器"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        token = _get_token_from_request()
        payload = decode_token(token)
        if not payload:
            return jsonify({"error": "未登录或令牌已过期"}), 401
        if payload.get("role") != "admin":
            return jsonify({"error": "权限不足"}), 403
        request.user_id = payload["user_id"]
        request.user_role = payload["role"]
        return f(*args, **kwargs)
    return decorated_function


def login(username, password):
    """登录验证，成功返回 (user_dict, token)，失败返回 (None, error_msg)"""
    user = db_manager.get_user_by_username(username)
    if not user:
        return None, None, "用户不存在"
    if not user["is_active"]:
        return None, None, "账号已停用"
    from werkzeug.security import check_password_hash
    if not check_password_hash(user["password_hash"], password):
        return None, None, "密码错误"

    token = generate_token(user)
    return dict(user), token, None


def get_current_user():
    """从 JWT 中获取当前用户（仅 API 内部使用，需先过 login_required）"""
    user_id = getattr(request, "user_id", None)
    if not user_id:
        return None
    return db_manager.get_user_by_id(user_id)


def to_dict(user):
    """用户信息脱敏输出"""
    if not user:
        return None
    return {
        "id": user["id"],
        "username": user["username"],
        "display_name": user["display_name"],
        "role": user["role"],
        "is_active": user["is_active"],
    }


# ----- 静态文件拦截辅助 -----

def redirect_if_not_logged_in():
    """用于静态文件路由：未登录则重定向到登录页"""
    token = _get_token_from_request()
    payload = decode_token(token)
    if payload:
        request.user_id = payload["user_id"]
        request.user_role = payload["role"]
        return None  # 已登录，放行
    # 未登录 → 如果是 HTML 页面请求，重定向到登录页
    if request.path == "/" or request.path.endswith(".html") or "." not in request.path.split("/")[-1]:
        return redirect("/login.html")
    return jsonify({"error": "未登录"}), 401
