#!/usr/bin/env python3
"""数据库迁移：添加多账号管理相关表（accounts、account_reports）和 articles.account_id 字段"""

import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "content_ops.db")


def migrate():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    # --- 1. articles 表添加 account_id 字段 ---
    c.execute("PRAGMA table_info(articles)")
    existing_cols = {row[1] for row in c.fetchall()}

    if "account_id" not in existing_cols:
        c.execute("ALTER TABLE articles ADD COLUMN account_id INTEGER REFERENCES accounts(id)")
        print("  + articles.account_id 字段已添加")
    else:
        print("  = articles.account_id 已存在，跳过")

    if "source_url" not in existing_cols:
        c.execute("ALTER TABLE articles ADD COLUMN source_url TEXT")
        print("  + articles.source_url 字段已添加")
    else:
        print("  = articles.source_url 已存在，跳过")

    # --- 2. 创建 accounts 表 ---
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
    print("  + accounts 表已就绪")

    # --- 3. 创建 account_reports 表 ---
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
    print("  + account_reports 表已就绪")

    # --- 4. 创建索引 ---
    c.execute("CREATE INDEX IF NOT EXISTS idx_accounts_user_id ON accounts(user_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_articles_account_id ON articles(account_id)")
    print("  + 索引已就绪")

    conn.commit()
    conn.close()
    print("\n迁移完成！")


if __name__ == "__main__":
    migrate()
