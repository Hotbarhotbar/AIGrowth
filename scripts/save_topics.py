#!/usr/bin/env python3
"""热点选题保存脚本 - 将搜索结果JSON写入数据库"""

import sqlite3
import json
import os
import sys
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "content_ops.db")


def save_topics(json_str):
    """将热点选题JSON写入数据库"""
    data = json.loads(json_str)
    topics = data.get("topics", [])

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    saved_count = 0
    for topic in topics:
        # 检查是否已存在（按URL去重）
        if topic.get("source_url"):
            c.execute("SELECT id FROM hot_topics WHERE source_url = ?", (topic["source_url"],))
            if c.fetchone():
                print(f"  跳过（已存在）: {topic['title'][:40]}...")
                continue

        score_detail = topic.get("score_detail", {})
        angles = topic.get("angles", [])

        c.execute("""
            INSERT INTO hot_topics (
                title, source, source_url, heat_score, score_detail,
                topic_reason, angles, keywords, category,
                published_at, summary, level, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            topic.get("title", ""),
            topic.get("source", ""),
            topic.get("source_url", ""),
            topic.get("heat_score", 0),
            json.dumps(score_detail, ensure_ascii=False),
            topic.get("topic_reason", ""),
            json.dumps(angles, ensure_ascii=False),
            json.dumps(topic.get("keywords", []), ensure_ascii=False),
            topic.get("category", ""),
            topic.get("published_at", ""),
            topic.get("summary", ""),
            topic.get("level", ""),
            datetime.now().isoformat()
        ))
        saved_count += 1
        print(f"  保存: [{topic.get('level', '?')}] {topic['title'][:50]}... (分数: {topic.get('heat_score', 0)})")

    conn.commit()
    conn.close()
    print(f"\n完成：共保存 {saved_count} 条热点选题")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        # 从stdin读取
        json_str = sys.stdin.read()
    else:
        # 从文件读取
        with open(sys.argv[1], "r", encoding="utf-8") as f:
            json_str = f.read()

    save_topics(json_str)
