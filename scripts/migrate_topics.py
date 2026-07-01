#!/usr/bin/env python3
"""数据库迁移：为 hot_topics 表添加7维度评分、3角度、等级等字段"""

import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "content_ops.db")


def migrate():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    # 检查现有列
    c.execute("PRAGMA table_info(hot_topics)")
    existing_cols = {row[1] for row in c.fetchall()}

    new_cols = [
        ("score_detail", "TEXT"),      # JSON: 7维度评分明细
        ("angles", "TEXT"),             # JSON: 3个选题角度
        ("published_at", "TEXT"),       # 新闻发布日期
        ("summary", "TEXT"),            # 新闻摘要
        ("level", "TEXT"),              # 等级: S/A/B
    ]

    for col_name, col_type in new_cols:
        if col_name not in existing_cols:
            c.execute(f"ALTER TABLE hot_topics ADD COLUMN {col_name} {col_type}")
            print(f"  + 添加列: {col_name} ({col_type})")
        else:
            print(f"  = 已存在: {col_name}")

    conn.commit()
    conn.close()
    print("迁移完成")


if __name__ == "__main__":
    migrate()
