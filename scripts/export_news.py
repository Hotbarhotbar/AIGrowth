#!/usr/bin/env python3
"""导出指定日期的新闻到 Markdown 文件。支持 --top-n 和 --min-score 筛选。"""

import sqlite3
import os
import json
import argparse
from datetime import date, datetime

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "1content-ops-system", "data", "content_ops.db")
OUTPUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "exports")


def make_kw_str(keywords_json):
    """将 keywords JSON 数组转为 关键词1、关键词2 格式"""
    if not keywords_json:
        return "-"
    try:
        kw_list = json.loads(keywords_json)
        return "、".join(str(k) for k in kw_list)
    except (json.JSONDecodeError, TypeError):
        return str(keywords_json)


def make_angles_list(angles_json):
    """将 angles JSON 转为标题列表"""
    if not angles_json:
        return []
    try:
        items = json.loads(angles_json)
        return [a.get("title", "") for a in items if isinstance(a, dict)]
    except (json.JSONDecodeError, TypeError):
        return []


def _is_row_complete(row):
    """检查记录是否有完整的必要字段。

    2026-07-13：导出正式新闻报告时，不应把缺少摘要、关键词、
    有效分类或必要事件日期的记录伪装成完整新闻。

    返回 (is_complete: bool, reason: str)。
    """
    summary = (row["summary"] or "").strip()
    keywords = row["keywords"] or ""
    category = (row["category"] or "").strip()
    score_detail = row["score_detail"] or ""

    if not summary:
        return False, "summary_empty"
    if not keywords or keywords == "[]":
        return False, "keywords_empty"
    if not category or category not in ("市场热点", "行业选题", "国家政策", "研报"):
        return False, f"category_invalid({category})"
    if not score_detail or score_detail == "{}":
        return False, "score_detail_empty"
    return True, "ok"


def export_news_by_date(target_date="2026-07-07", top_n=None, min_score=None):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    # 查今日全部，取总条数
    all_rows = conn.execute(
        """SELECT * FROM hot_topics
           WHERE date(fetched_at) = ?
           ORDER BY
             CASE WHEN level = 'S' THEN 0
                  WHEN level = 'A' THEN 1
                  WHEN level = 'B' THEN 2
                  ELSE 3 END,
             heat_score DESC""",
        (target_date,)
    ).fetchall()
    conn.close()

    total_in_db = len(all_rows)

    # 完整性检查：跳过缺失关键字段的记录
    incomplete_skipped = 0
    complete_rows = []
    for r in all_rows:
        is_complete, reason = _is_row_complete(r)
        if not is_complete:
            incomplete_skipped += 1
            print(f"  [INCOMPLETE-SKIP] id={r['id']} '{r['title'][:50]}': {reason}")
        else:
            complete_rows.append(r)

    if incomplete_skipped > 0:
        print(f"[INCOMPLETE] {incomplete_skipped}/{total_in_db} records skipped due to missing fields")

    # 按最低分过滤
    rows = complete_rows
    if min_score is not None:
        rows = [r for r in rows if (r["heat_score"] or 0) >= min_score]
        print(f"[FILTER] min_score={min_score}: {len(rows)}/{len(complete_rows)} topics kept")

    # 截断 top N
    if top_n is not None and len(rows) > top_n:
        rows = rows[:top_n]
        print(f"[TOP-N] Limited to {top_n} topics")

    if not rows:
        print(f"No records found for {target_date} after filtering.")
        return

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    total = len(rows)

    # 统计
    cat_count = {}
    level_count = {}
    for r in rows:
        cat = r["category"] or "未分类"
        cat_count[cat] = cat_count.get(cat, 0) + 1
        lv = r["level"] or "未标注"
        level_count[lv] = level_count.get(lv, 0) + 1

    # ---- 生成 Markdown ----
    lines = []
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines.append(f"# 每日新闻检索报告")
    lines.append(f"")
    lines.append(f"**日期：** {target_date}　　**总计：** {total} 条　　**库内总计：** {total_in_db} 条　　**导出时间：** {now_str}")
    if min_score is not None:
        lines.append(f"**筛选条件：** 仅收录 {min_score} 分及以上选题")
    lines.append(f"")
    lines.append(f"---")
    lines.append(f"")

    for idx, row in enumerate(rows, 1):
        level = row["level"] or ""
        heat = row["heat_score"] or 0
        title = row["title"] or "（无标题）"
        cat = row["category"] or "未分类"
        source = row["source"] or "-"
        source_url = row["source_url"] or ""
        pub_date = row["published_at"] or "-"
        summary = row["summary"] or ""
        keywords_str = make_kw_str(row["keywords"])
        angles = make_angles_list(row["angles"])

        # 标题行：### N. [S级 90分] 标题
        lines.append(f"### {idx}. [{level}级 {heat}分] {title}")
        lines.append(f"")

        # 信息表格（固定 5 字段顺序）
        # 原文链接：有值则输出 Markdown 链接，无值则跳过该行
        lines.append(f"| 字段 | 内容 |")
        lines.append(f"|------|------|")
        lines.append(f"| **分类** | {cat} |")
        lines.append(f"| **来源** | {source} |")
        if source_url:
            lines.append(f"| **原文链接** | [{source_url}]({source_url}) |")
        lines.append(f"| **事件日期** | {pub_date} |")
        lines.append(f"| **关键词** | {keywords_str} |")
        lines.append(f"")

        # 摘要引用
        if summary:
            lines.append(f"> {summary}")
            lines.append(f"")

        # 切入角度
        if angles:
            lines.append(f"**切入角度：**")
            for a in angles:
                lines.append(f"- {a}")
            lines.append(f"")

        lines.append(f"")

    # ---- 统计汇总 ----
    lines.append(f"---")
    lines.append(f"")
    lines.append(f"## 统计汇总")
    lines.append(f"")
    lines.append(f"| 分类 | 数量 | 占比 |")
    lines.append(f"|------|------|------|")
    for cat, cnt in sorted(cat_count.items(), key=lambda x: -x[1]):
        pct = f"{cnt/total*100:.1f}%"
        lines.append(f"| {cat} | {cnt} | {pct} |")
    lines.append(f"| **合计** | **{total}** | **100%** |")
    lines.append(f"")

    lines.append(f"### 等级分布")
    lines.append(f"")
    lines.append(f"| 等级 | 数量 |")
    lines.append(f"|------|------|")
    for lv in sorted(level_count.keys()):
        lines.append(f"| {lv} | {level_count[lv]} |")
    lines.append(f"")

    # 写入文件
    output_path = os.path.join(OUTPUT_DIR, f"新闻日报_{target_date}.md")
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"[OK] Export successful!")
    print(f"File: {output_path}")
    print(f"Total: {total} news items, {len(cat_count)} categories")
    for cat, cnt in sorted(cat_count.items(), key=lambda x: -x[1]):
        print(f"   - {cat}: {cnt} items")

    return output_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export daily news report from hot_topics DB")
    parser.add_argument("--date", type=str, default=date.today().isoformat(),
                        help="Target date (default: today)")
    parser.add_argument("--top-n", type=int, default=None,
                        help="Max topics to export (default: all)")
    parser.add_argument("--min-score", type=int, default=None,
                        help="Minimum heat_score filter")
    args = parser.parse_args()
    export_news_by_date(args.date, args.top_n, args.min_score)
