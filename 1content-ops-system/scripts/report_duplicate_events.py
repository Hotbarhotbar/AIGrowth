#!/usr/bin/env python3
"""
report_duplicate_events.py — 重复事件审计报告（P2：人工复核队列）
==============================================================
只读脚本，不修改数据库。扫描 hot_topics 表，识别疑似重复的事件组，
输出结构化报告供人工审核。

用法:
  python scripts/report_duplicate_events.py --date 2026-07-08
  python scripts/report_duplicate_events.py --date 2026-07-08 --threshold 0.55
  python scripts/report_duplicate_events.py --date 2026-07-08 --format json --output report.json
  python scripts/report_duplicate_events.py --all  # 扫描全部历史

不默认删除数据，只生成报告。
"""

import json
import argparse
import sys
from datetime import date, timedelta
from pathlib import Path
from collections import defaultdict

# 确保能找到 topic_dedup
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from topic_dedup import (
    get_db_connection,
    ensure_dedup_schema,
    backfill_event_fields,
    title_similarity,
    extract_event_fingerprint,
    build_event_key,
    should_merge_topics,
    _row_to_dict,
)


def find_duplicate_groups(conn, date_str: str = None,
                          threshold: float = 0.55) -> list[dict]:
    """扫描 hot_topics，找出疑似重复的事件组。

    Args:
        conn: 数据库连接
        date_str: 限定日期 YYYY-MM-DD，None 表示全部
        threshold: 标题相似度阈值，超过此值视为可疑

    Returns:
        [{canonical, duplicates: [...], confidence, reason, suggested_action}, ...]
    """
    # 查询
    if date_str:
        cur = conn.execute(
            "SELECT * FROM hot_topics WHERE date(fetched_at) = ? "
            "ORDER BY heat_score DESC",
            (date_str,),
        )
    else:
        cur = conn.execute(
            "SELECT * FROM hot_topics ORDER BY fetched_at DESC LIMIT 500"
        )

    all_topics = [_row_to_dict(cur, row) for row in cur.fetchall()]
    print(f"  Scanned {len(all_topics)} topics"
          + (f" for date {date_str}" if date_str else " (last 500)"))

    # Phase 1: 按 event_key 聚类（确定性分组）
    key_groups = defaultdict(list)
    no_key_topics = []
    for t in all_topics:
        ek = t.get("event_key", "")
        if ek:
            key_groups[ek].append(t)
        else:
            no_key_topics.append(t)

    # 收集多成员组 (with should_merge_topics secondary check)
    duplicate_groups = []
    for ek, members in key_groups.items():
        if len(members) >= 2:
            # 选 canonical: 最高分 + 信息最完整
            canonical = max(members, key=lambda t: (
                t.get("heat_score", 0) or 0,
                len(t.get("summary", "") or ""),
                len(t.get("topic_reason", "") or ""),
            ))
            # Filter duplicates: only include those that should_merge_topics agrees with
            valid_duplicates = []
            review_duplicates = []
            for t in members:
                if t["id"] == canonical["id"]:
                    continue
                should_merge, reason, conf = should_merge_topics(canonical, t)
                if should_merge:
                    valid_duplicates.append(t)
                else:
                    review_duplicates.append((t, reason, conf))

            if valid_duplicates:
                duplicate_groups.append({
                    "match_type": "event_key",
                    "confidence": 0.80,
                    "canonical": canonical,
                    "duplicates": valid_duplicates,
                    "reason": f"event_key 匹配: {ek}（经 should_merge_topics 确认）",
                    "suggested_action": "merge",
                })
            # Items that share event_key but only has 1 member after filtering →
            # still flag as review if there are review_duplicates
            elif review_duplicates:
                # No valid duplicates — all members conflict — group as review
                for t, reason, conf in review_duplicates:
                    duplicate_groups.append({
                        "match_type": "event_key_conflict",
                        "confidence": conf,
                        "canonical": canonical,
                        "duplicates": [t],
                        "reason": f"event_key 相同但 should_merge 拒绝: {reason}",
                        "suggested_action": "review",
                    })
            # Items that share event_key but shouldn't merge → separate review groups
            for t, reason, conf in review_duplicates:
                duplicate_groups.append({
                    "match_type": "event_key_conflict",
                    "confidence": conf,
                    "canonical": canonical,
                    "duplicates": [t],
                    "reason": f"event_key相同但不应合并: {reason}",
                    "suggested_action": "review",
                })

    # Phase 2: 用 should_merge_topics() 做 pairwise 比较
    # (覆盖 event_key 未捕获的 + 关键词重叠 + 中等相似度等场景)
    remaining = list(no_key_topics)
    for ek, members in key_groups.items():
        if len(members) == 1:
            remaining.extend(members)

    # 按 actor 分组后做 pairwise should_merge_topics 比较
    actor_groups = defaultdict(list)
    for t in remaining:
        fp = extract_event_fingerprint(t)
        actor = fp["event_subject"] or "_unknown_"
        actor_groups[actor].append(t)

    for actor, group in actor_groups.items():
        if len(group) < 2:
            continue
        # Pairwise comparison within same actor
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                should_merge, reason, conf = should_merge_topics(group[i], group[j])
                if should_merge:
                    duplicate_groups.append({
                        "match_type": "should_merge_topics",
                        "confidence": conf,
                        "canonical": group[i],
                        "duplicates": [group[j]],
                        "reason": reason,
                        "suggested_action": "merge" if conf >= 0.65 else "review",
                    })
                elif conf >= 0.40:
                    # Borderline — flag for review
                    duplicate_groups.append({
                        "match_type": "borderline",
                        "confidence": conf,
                        "canonical": group[i],
                        "duplicates": [group[j]],
                        "reason": f"疑似重复(需复核): {reason}",
                        "suggested_action": "review",
                    })

    # Sort: highest confidence first
    duplicate_groups.sort(key=lambda g: (
        -(g.get("confidence", 0)),
        -len(g.get("duplicates", [])),
    ))

    return duplicate_groups


def _cluster_pairs(pairs: list[dict], all_topics: list[dict]) -> list[dict]:
    """将 pairwise 疑似重复聚类为连通组。"""
    if not pairs:
        return []

    # Union-Find
    id_to_idx = {t["id"]: i for i, t in enumerate(all_topics)}
    parent = list(range(len(all_topics)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x, y):
        px, py = find(x), find(y)
        if px != py:
            parent[py] = px

    for pair in pairs:
        id_a = pair["topic_a"]["id"]
        id_b = pair["topic_b"]["id"]
        if id_a in id_to_idx and id_b in id_to_idx:
            union(id_to_idx[id_a], id_to_idx[id_b])

    # Collect groups
    root_to_members = defaultdict(list)
    for t in all_topics:
        tid = t["id"]
        if tid in id_to_idx:
            root = find(id_to_idx[tid])
            root_to_members[root].append(t)

    groups = []
    for root, members in root_to_members.items():
        if len(members) >= 2:
            canonical = max(members, key=lambda t: (
                t.get("heat_score", 0) or 0,
                len(t.get("summary", "") or ""),
            ))
            # Find the pair that triggered this cluster
            group_ids = {t["id"] for t in members}
            trigger_pair = None
            for p in pairs:
                if (p["topic_a"]["id"] in group_ids
                        and p["topic_b"]["id"] in group_ids):
                    trigger_pair = p
                    break

            groups.append({
                "match_type": "title_similarity",
                "confidence": trigger_pair["confidence"] if trigger_pair else 0.55,
                "canonical": canonical,
                "duplicates": [t for t in members if t["id"] != canonical["id"]],
                "reason": trigger_pair["reason"] if trigger_pair else "标题相似度聚类",
                "suggested_action": (
                    "merge" if (trigger_pair and trigger_pair["should_merge"])
                    else "review"
                ),
            })

    return groups


def render_markdown(groups: list[dict], date_str: str = None) -> str:
    """渲染为 Markdown 报告。"""
    title = f"# 重复事件审计报告"
    if date_str:
        title += f" — {date_str}"

    lines = [
        title,
        "",
        f"**扫描范围:** {'全部历史(最近500条)' if not date_str else date_str}　　"
        f"**发现重复组:** {len(groups)}　　"
        f"**涉及记录:** {sum(1 + len(g['duplicates']) for g in groups)}",
        "",
        "---",
        "",
    ]

    if not groups:
        lines.append("[OK] 未发现疑似重复事件。")
        return "\n".join(lines)

    for i, group in enumerate(groups, 1):
        canonical = group["canonical"]
        duplicates = group["duplicates"]
        conf = group.get("confidence", 0)
        match_type = group.get("match_type", "unknown")
        action = group.get("suggested_action", "review")

        action_emoji = {"merge": "[MERGE]", "review": "[REVIEW]", "keep_separate": "[KEEP]"}
        confidence_bar = "#" * int(conf * 10) + "-" * (10 - int(conf * 10))

        lines.extend([
            f"### {i}. {action_emoji.get(action, '[?]')} [{action.upper()}] "
            f"置信度: {conf:.0%} ({confidence_bar})",
            "",
            "#### Canonical（保留为主记录）",
            "",
            f"| 字段 | 值 |",
            f"|------|-----|",
            f"| **ID** | {canonical.get('id')} |",
            f"| **标题** | {canonical.get('title', '')} |",
            f"| **等级** | {canonical.get('level', '?')} |",
            f"| **分数** | {canonical.get('heat_score', 0)} |",
            f"| **分类** | {canonical.get('category', '')} |",
            f"| **来源** | {canonical.get('source', '')} |",
            f"| **事件日期** | {canonical.get('event_date') or canonical.get('published_at', '')} |",
            f"| **匹配方式** | {match_type} |",
            f"| **合并理由** | {group.get('reason', '')} |",
            f"| **事件指纹** | subject={canonical.get('event_subject','?')} obj={canonical.get('event_object','?')} action={canonical.get('event_action','?')} stage={canonical.get('event_stage','?')} |",
            f"| **event_key** | `{canonical.get('event_key','')}` |",
            f"| **event_delta** | {canonical.get('event_delta','')[:80]} |",
            "",
        ])

        # Source URLs
        urls = []
        for t in [canonical] + duplicates:
            url = t.get("source_url", "")
            if url:
                urls.append(f"- [{t.get('source', '?')}]({url}) (ID:{t['id']})")
        if urls:
            lines.append("**来源链接:**")
            lines.extend(urls)
            lines.append("")

        action_label = {"merge": "建议合并入 canonical", "review": "建议人工复核"}.get(action, "待确认")
        lines.append(f"#### 疑似重复（{action_label}）")
        lines.append("")
        lines.append("| ID | 标题 | 等级 | 分数 | 来源 | event_key |")
        lines.append("|----|------|------|------|------|-----------|")
        for dup in duplicates:
            dup_ek = dup.get("event_key", "") or ""
            lines.append(
                f"| {dup.get('id')} "
                f"| {dup.get('title', '')[:45]} "
                f"| {dup.get('level', '?')} "
                f"| {dup.get('heat_score', 0)} "
                f"| {dup.get('source', '')[:20]} "
                f"| {dup_ek[:30]} |"
            )
        lines.append("")
        lines.append("---")
        lines.append("")

    # Summary stats
    merge_count = sum(1 for g in groups if g.get("suggested_action") == "merge")
    review_count = sum(1 for g in groups if g.get("suggested_action") == "review")
    lines.extend([
        "## 统计摘要",
        "",
        f"| 指标 | 数量 |",
        f"|------|:---:|",
        f"| 重复组总数 | {len(groups)} |",
        f"| 建议合并 (merge) | {merge_count} |",
        f"| 建议人工复核 (review) | {review_count} |",
        f"| 涉及重复记录 | {sum(len(g['duplicates']) for g in groups)} |",
        f"| 涉及独立记录 | {sum(1 + len(g['duplicates']) for g in groups)} |",
        "",
    ])

    return "\n".join(lines)


def render_json(groups: list[dict]) -> str:
    """渲染为 JSON。"""
    output = []
    for group in groups:
        output.append({
            "canonical_id": group["canonical"]["id"],
            "canonical_title": group["canonical"]["title"],
            "confidence": group["confidence"],
            "match_type": group["match_type"],
            "reason": group["reason"],
            "suggested_action": group["suggested_action"],
            "duplicate_ids": [d["id"] for d in group["duplicates"]],
            "duplicate_titles": [d["title"] for d in group["duplicates"]],
            "source_urls": [
                t.get("source_url") for t in [group["canonical"]] + group["duplicates"]
                if t.get("source_url")
            ],
        })
    return json.dumps(output, ensure_ascii=False, indent=2)


def main():
    parser = argparse.ArgumentParser(
        description="重复事件审计报告 — 扫描 hot_topics，识别疑似重复事件组"
    )
    parser.add_argument("--date", default=None,
                       help="限定日期 YYYY-MM-DD (默认: 今天)")
    parser.add_argument("--all", action="store_true",
                       help="扫描全部历史 (最近500条)")
    parser.add_argument("--threshold", type=float, default=0.55,
                       help="标题相似度阈值 (默认: 0.55)")
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown",
                       help="输出格式 (默认: markdown)")
    parser.add_argument("--output", "-o", default=None,
                       help="输出文件路径 (默认: stdout)")
    parser.add_argument("--backfill", action="store_true",
                       help="先回填 event_key 字段再扫描")
    args = parser.parse_args()

    # Default to today if no date and no --all
    date_str = args.date
    if not date_str and not args.all:
        date_str = date.today().isoformat()

    conn = get_db_connection()

    # Ensure schema + optionally backfill
    ensure_dedup_schema(conn)
    if args.backfill:
        backfill_event_fields(conn, limit=1000)

    # Scan
    print(f"=== 重复事件审计 ===")
    groups = find_duplicate_groups(conn, date_str=date_str if not args.all else None,
                                   threshold=args.threshold)

    # Render
    if args.format == "json":
        output = render_json(groups)
    else:
        output = render_markdown(groups, date_str=date_str if not args.all else "全部历史")

    # Output
    if args.output:
        Path(args.output).write_text(output, encoding="utf-8")
        print(f"  报告已保存: {args.output}")
    else:
        print(output)

    conn.close()


if __name__ == "__main__":
    main()
