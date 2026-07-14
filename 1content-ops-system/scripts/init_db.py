#!/usr/bin/env python3
"""数据库初始化脚本 - 创建所有11张表 + 默认管理员账号"""

import sqlite3
import hashlib
import os
from werkzeug.security import generate_password_hash

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "content_ops.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = get_db()
    c = conn.cursor()

    # 1. 用户表
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            display_name TEXT NOT NULL,
            role TEXT DEFAULT 'member',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_active BOOLEAN DEFAULT 1
        )
    """)

    # 2. 热点选题表
    c.execute("""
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

    # 3. 选题选择记录
    c.execute("""
        CREATE TABLE IF NOT EXISTS topic_selections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            topic_id INTEGER REFERENCES hot_topics(id),
            user_id INTEGER REFERENCES users(id),
            selected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(topic_id, user_id)
        )
    """)

    # 4. 文章表
    c.execute("""
        CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            topic_id INTEGER REFERENCES hot_topics(id),
            title TEXT NOT NULL,
            source_url TEXT,
            content TEXT,
            formatted_content TEXT,
            status TEXT DEFAULT 'topic_selected',
            word_count INTEGER,
            created_by INTEGER REFERENCES users(id),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            published_at TIMESTAMP
        )
    """)

    # 5. 文章编辑记录
    c.execute("""
        CREATE TABLE IF NOT EXISTS article_edits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            article_id INTEGER REFERENCES articles(id),
            user_id INTEGER REFERENCES users(id),
            action TEXT,
            field_changed TEXT,
            old_value TEXT,
            new_value TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 6. 文章数据指标
    c.execute("""
        CREATE TABLE IF NOT EXISTS article_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            article_id INTEGER REFERENCES articles(id),
            metric_date DATE,
            reads INTEGER DEFAULT 0,
            likes INTEGER DEFAULT 0,
            shares INTEGER DEFAULT 0,
            comments INTEGER DEFAULT 0,
            favorites INTEGER DEFAULT 0,
            follow_subs INTEGER DEFAULT 0,
            imported_by INTEGER REFERENCES users(id),
            imported_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 7. 知识库
    c.execute("""
        CREATE TABLE IF NOT EXISTS knowledge_base (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT,
            title TEXT NOT NULL,
            content TEXT,
            source_file TEXT,
            file_type TEXT,
            updated_by INTEGER REFERENCES users(id),
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 8. 分析报告
    c.execute("""
        CREATE TABLE IF NOT EXISTS analysis_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            article_id INTEGER REFERENCES articles(id),
            report_type TEXT,
            period_start DATE,
            period_end DATE,
            summary TEXT,
            suggestions TEXT,
            topic_insights TEXT,
            generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 9. AI任务队列
    c.execute("""
        CREATE TABLE IF NOT EXISTS ai_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_type TEXT,
            article_id INTEGER REFERENCES articles(id),
            topic_id INTEGER REFERENCES hot_topics(id),
            status TEXT DEFAULT 'pending',
            result TEXT,
            error_message TEXT,
            requested_by INTEGER REFERENCES users(id),
            requested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP
        )
    """)

    # 10. 微信公众号账号表
    c.execute("""
        CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id) NOT NULL,
            name TEXT NOT NULL,
            wechat_id TEXT,
            positioning TEXT,
            track TEXT,
            audience TEXT,
            style TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 11. 账号运营分析报告表
    c.execute("""
        CREATE TABLE IF NOT EXISTS account_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER REFERENCES accounts(id) NOT NULL,
            report_type TEXT DEFAULT 'operations',
            period_start DATE,
            period_end DATE,
            summary TEXT,
            suggestions TEXT,
            topic_ideas TEXT,
            generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 创建索引
    c.execute("CREATE INDEX IF NOT EXISTS idx_topics_fetched ON hot_topics(fetched_at)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_articles_created_by ON articles(created_by)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON ai_tasks(status)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_selections_topic ON topic_selections(topic_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_accounts_user_id ON accounts(user_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_articles_account_id ON articles(account_id)")

    # 创建默认管理员账号
    c.execute("SELECT COUNT(*) FROM users WHERE role='admin'")
    if c.fetchone()[0] == 0:
        admin_hash = generate_password_hash("admin123", method='pbkdf2:sha256')
        c.execute(
            "INSERT INTO users (username, password_hash, display_name, role) VALUES (?, ?, ?, ?)",
            ("admin", admin_hash, "管理员", "admin")
        )
        print("默认管理员账号已创建: admin / admin123")

    conn.commit()
    conn.close()
    print(f"数据库初始化完成: {DB_PATH}")


if __name__ == "__main__":
    init_db()
