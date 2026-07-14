#!/usr/bin/env python3
"""
从数据库查询指定日期的净新增 hot_topics，按 heat_score 降序排列，
直接生成飞书原生块（绕过 Markdown 转换，确保格式严谨）。

用法:
  python scripts/export_combined_feishu.py
  python scripts/export_combined_feishu.py --no-publish
  python scripts/export_combined_feishu.py --date 2026-07-14
"""

import os
import sys
import json
import sqlite3
import argparse
from pathlib import Path
from datetime import datetime

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "1content-ops-system" / "backend"
sys.path.insert(0, str(BACKEND))

_ENV_FILE = ROOT / "1content-ops-system" / ".env"
if _ENV_FILE.exists():
    for _line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            _k, _v = _k.strip(), _v.strip()
            if _k not in os.environ:
                os.environ[_k] = _v


# ═══════════════════════════════════════════════════════════════
# 数据加载
# ═══════════════════════════════════════════════════════════════

def load_from_db(date_str: str, id_range: str = None) -> list[dict]:
    """从 SQLite 查询指定日期入库的所有 topic，按 heat_score 降序。

    id_range: 可选 ID 范围筛选，如 '982-1021'、'982-'、'-1021'
    """
    db_path = ROOT / "1content-ops-system" / "data" / "content_ops.db"
    if not db_path.exists():
        raise FileNotFoundError(f"数据库不存在: {db_path}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    # 构建 ID 范围条件
    id_clause = ""
    params = [date_str]
    if id_range:
        parts = id_range.split("-")
        if len(parts) == 2:
            lo, hi = parts[0].strip(), parts[1].strip()
            if lo and hi:
                id_clause = "AND id >= ? AND id <= ?"
                params.extend([int(lo), int(hi)])
            elif lo:
                id_clause = "AND id >= ?"
                params.append(int(lo))
            elif hi:
                id_clause = "AND id <= ?"
                params.append(int(hi))

    cur.execute(f"""
        SELECT id, title, canonical_title, heat_score, score_detail, level,
               category, source, source_url, summary, keywords, angles,
               pain_point, fetched_at
        FROM hot_topics
        WHERE date(fetched_at) = ? {id_clause}
        ORDER BY heat_score DESC
    """, params)

    rows = cur.fetchall()
    conn.close()

    topics = []
    for row in rows:
        t = dict(row)
        for field in ("score_detail", "keywords", "angles"):
            val = t.get(field)
            if isinstance(val, str):
                try:
                    t[field] = json.loads(val)
                except (json.JSONDecodeError, TypeError):
                    t[field] = val
            elif val is None:
                t[field] = {} if field == "score_detail" else []
        topics.append(t)

    return topics


def load_stats(date_str: str) -> tuple[dict, dict]:
    stats_a = {"inserted": 0, "merged": 0}
    stats_b = {"inserted": 0, "merged": 0}

    path_a = ROOT / "1content-ops-system" / "data" / f"eval_result_system_a_{date_str}_morning.json"
    if path_a.exists():
        try:
            with open(path_a, "r", encoding="utf-8") as f:
                data = json.load(f)
            ss = data.get("save_stats", {})
            stats_a["inserted"] = ss.get("inserted", 0)
            stats_a["merged"] = ss.get("merged", 0)
        except Exception:
            pass

    path_b = ROOT / "outputs" / f"eval_result_{date_str}.json"
    if path_b.exists():
        try:
            with open(path_b, "r", encoding="utf-8") as f:
                data = json.load(f)
            stats_b["inserted"] = data.get("inserted", 0)
            stats_b["merged"] = data.get("save_stats", {}).get("merged", 0)
        except Exception:
            pass

    return stats_a, stats_b


# ═══════════════════════════════════════════════════════════════
# 飞书原生块构建器（不经过 Markdown）
# ═══════════════════════════════════════════════════════════════

def text_element(content: str, bold: bool = False, italic: bool = False,
                 color: int = None, link: str = None) -> dict:
    """构建一个 text_run element。"""
    style = {}
    if bold:
        style["bold"] = True
    if italic:
        style["italic"] = True
    if color is not None:
        style["text_color"] = color
    if link:
        style["link"] = {"url": link}
    elem = {"text_run": {"content": content}}
    if style:
        elem["text_run"]["text_element_style"] = style
    return elem


# 飞书 text_color 只支持 1-7
CLR_DEFAULT = None       # 默认
CLR_SECONDARY = 2        # 次要文本 (灰)
CLR_BLUE = 3             # 蓝色 (链接)


def h1(title: str) -> dict:
    """大标题"""
    return {"block_type": 3, "heading1": {
        "elements": [text_element(title, bold=True)]
    }}


def h2(title: str) -> dict:
    """二级标题"""
    return {"block_type": 4, "heading2": {
        "elements": [text_element(title, bold=True)]
    }}


def h3(title: str) -> dict:
    """三级标题（每条热点标题）"""
    return {"block_type": 5, "heading3": {
        "elements": [text_element(title, bold=True)]
    }}


def para(*elements: dict) -> dict:
    """普通文本块"""
    return {"block_type": 2, "text": {"elements": list(elements)}}


def bullet(*elements: dict) -> dict:
    """无序列表项"""
    return {"block_type": 12, "bullet": {"elements": list(elements)}}


def quote(*elements: dict) -> dict:
    """引用块"""
    return {"block_type": 15, "quote": {"elements": list(elements)}}


def divider() -> dict:
    """分隔线 — 用空文本行代替（飞书 children API 不支持 divider）"""
    return {"block_type": 2, "text": {"elements": [text_element("")]}}


def make_para_text(text: str) -> dict:
    """把纯文本包装为段落块。"""
    return para(text_element(text))


def make_bold_label(label: str, value: str) -> dict:
    """构造 **label:** value 段落。"""
    return para(
        text_element(f"{label}: ", bold=True, color=CLR_SECONDARY),
        text_element(value),
    )


def make_meta_line(category: str, source: str, url: str) -> dict:
    """构造 分类 | 信源 | 链接 行。"""
    return para(
        text_element("分类: ", bold=True, color=CLR_SECONDARY),
        text_element(category),
        text_element("  |  ", color=CLR_SECONDARY),
        text_element("信源: ", bold=True, color=CLR_SECONDARY),
        text_element(source),
        text_element("  |  ", color=CLR_SECONDARY),
        text_element("链接: ", bold=True, color=CLR_SECONDARY),
        text_element(url, color=CLR_BLUE, link=url),
    )


def make_score_line(score_detail: dict) -> dict:
    """构造评分明细行（灰色小字）。"""
    items = sorted(score_detail.items(), key=lambda x: x[1], reverse=True)
    parts = [f"{k}={v}" for k, v in items if v > 0]
    text = ",  ".join(parts) if parts else "-"
    return para(text_element(f"评分明细: {text}", color=CLR_SECONDARY))


def make_keywords_line(keywords: list) -> dict:
    if not keywords:
        return para(text_element("关键词: -", color=CLR_SECONDARY))
    kw_str = "、".join(str(k) for k in keywords)
    return para(
        text_element("关键词: ", bold=True, color=CLR_SECONDARY),
        text_element(kw_str, color=CLR_SECONDARY),
    )


def make_angle_blocks(angles: list) -> list[dict]:
    """把 angles 转成 bullet 列表。"""
    blocks = []
    blocks.append(para(text_element("角度:", bold=True)))
    if not angles:
        blocks.append(bullet(text_element("-")))
        return blocks

    for a in angles[:5]:
        if isinstance(a, dict):
            angle_text = a.get("title", a.get("angle", str(a)))
        else:
            angle_text = str(a)
        blocks.append(bullet(text_element(angle_text)))
    return blocks


def make_summary_block(summary: str) -> dict:
    """摘要用引用块突出显示。"""
    return quote(text_element(summary or "-"))


def level_emoji(level: str) -> str:
    return {"S": "🔴", "A": "🟠", "B": "🟡", "C": "⚪"}.get(level, "⚪")


# ═══════════════════════════════════════════════════════════════
# 文档构建
# ═══════════════════════════════════════════════════════════════

def build_blocks(topics: list[dict], date_str: str,
                 stats_a: dict, stats_b: dict) -> list[dict]:
    """生成飞书原生块列表。"""
    blocks = []

    inserted_a = stats_a["inserted"]
    inserted_b = stats_b["inserted"]
    merged_a = stats_a["merged"]
    merged_b = stats_b["merged"]
    total = inserted_a + inserted_b
    total_merged = merged_a + merged_b

    # ── 大标题 ──
    blocks.append(h1(f"GEO 热点日报 — {date_str}"))

    # ── 入库统计 ──
    blocks.append(h2("入库统计"))
    blocks.append(para(
        text_element("System A: INSERT ", bold=True),
        text_element(str(inserted_a)),
        text_element(" 条  |  MERGE ", bold=True),
        text_element(str(merged_a)),
        text_element(" 条"),
    ))
    blocks.append(para(
        text_element("System B: INSERT ", bold=True),
        text_element(str(inserted_b)),
        text_element(" 条  |  MERGE ", bold=True),
        text_element(str(merged_b)),
        text_element(" 条"),
    ))
    blocks.append(para(
        text_element("合计净新增: ", bold=True),
        text_element(f"{total} 条", bold=True),
        text_element(f"  |  合并已有: {total_merged} 条", color=CLR_SECONDARY),
    ))

    # ── 分数分布 ──
    levels = {"S": 0, "A": 0, "B": 0, "C": 0}
    for t in topics:
        lv = t.get("level", "C") or "C"
        levels[lv] = levels.get(lv, 0) + 1
    dist_parts = []
    for lv in ["S", "A", "B", "C"]:
        if levels.get(lv, 0) > 0:
            dist_parts.append(text_element(
                f"{level_emoji(lv)} {lv}级 {levels[lv]}条  "
            ))
    blocks.append(para(*dist_parts))

    # ── 分类分布 ──
    cats: dict[str, int] = {}
    for t in topics:
        cat = t.get("category", "未分类") or "未分类"
        cats[cat] = cats.get(cat, 0) + 1
    cat_parts = []
    for cat, cnt in sorted(cats.items(), key=lambda x: x[1], reverse=True):
        cat_parts.append(text_element(f"{cat} {cnt}条  "))
    blocks.append(para(*cat_parts))
    blocks.append(divider())

    # ═══════════════════════════════════════════════════════════
    # 热点详表（紧凑格式）
    # ═══════════════════════════════════════════════════════════
    blocks.append(h2(f"热点详表（按分数降序，共 {len(topics)} 条）"))
    blocks.append(divider())

    for i, t in enumerate(topics, 1):
        lv = t.get("level", "C") or "C"
        score = t.get("heat_score", 0) or 0
        title = t.get("title") or t.get("canonical_title", "-") or "-"
        category = t.get("category", "-") or "-"
        source = t.get("source", "-") or "-"
        source_url = t.get("source_url", "-") or "-"
        summary = t.get("summary", "-") or "-"
        pain_point = t.get("pain_point", "-") or "-"
        sd = t.get("score_detail", {}) or {}
        keywords = t.get("keywords", []) or []
        angles = t.get("angles", []) or []

        # 标题
        emoji = level_emoji(lv)
        blocks.append(h3(f"{i}. {emoji} [{score}分] {title}"))

        # 元信息行
        blocks.append(make_meta_line(category, source, source_url))

        # 关键词
        if keywords:
            blocks.append(make_keywords_line(keywords))

        # 角度
        blocks.extend(make_angle_blocks(angles))

        # 摘要
        blocks.append(make_summary_block(summary))

        # 分隔
        blocks.append(divider())

    return blocks


# ═══════════════════════════════════════════════════════════════
# 发布入口
# ═══════════════════════════════════════════════════════════════

MAX_BLOCKS_PER_CALL = 50


def publish_blocks_to_feishu(client, title: str, blocks: list[dict],
                             folder_token: str = None) -> str:
    """创建飞书文档 → 分批写入原生块。"""
    print(f"创建飞书文档: {title}")
    doc_id = client.create_document(title, folder_token=folder_token)
    print(f"文档已创建: {client.get_doc_url(doc_id)}")

    total = len(blocks)
    print(f"共 {total} 个块，分批次写入 ...")
    for offset in range(0, total, MAX_BLOCKS_PER_CALL):
        batch = blocks[offset:offset + MAX_BLOCKS_PER_CALL]
        client.append_blocks(doc_id, batch)
        done = min(offset + MAX_BLOCKS_PER_CALL, total)
        print(f"  已写入 {done}/{total} ({done * 100 // total}%)")

    print(f"[OK] 文档发布完成: {client.get_doc_url(doc_id)}")
    return doc_id


def main():
    parser = argparse.ArgumentParser(description="DB 查询 → 飞书原生块日报")
    parser.add_argument("--date", "-d", default=datetime.now().strftime("%Y-%m-%d"))
    parser.add_argument("--id-range", help="ID 范围筛选，如 '982-1021' 或 '982-' 或 '-1021'")
    parser.add_argument("--no-publish", action="store_true")
    parser.add_argument("--folder", "-f", help="飞书文件夹 token")
    parser.add_argument("--title", "-t", default=None)
    args = parser.parse_args()

    date_str = args.date
    print(f"日期: {date_str}")

    topics = load_from_db(date_str, id_range=args.id_range)
    range_tag = f" (ID: {args.id_range})" if args.id_range else ""
    print(f"DB 查询结果: {len(topics)} 条 (净新增 INSERT){range_tag}")

    stats_a, stats_b = load_stats(date_str)
    total = stats_a["inserted"] + stats_b["inserted"]
    print(f"System A: INSERT {stats_a['inserted']} | MERGE {stats_a['merged']}")
    print(f"System B: INSERT {stats_b['inserted']} | MERGE {stats_b['merged']}")
    print(f"合计净新增: {total}")

    # 生成原生块
    if args.title:
        title = args.title
    elif args.id_range:
        title = f"GEO热点日报 {date_str} (System A 重跑新增 ID:{args.id_range})"
    else:
        title = f"GEO热点日报 {date_str}"
    blocks = build_blocks(topics, date_str, stats_a, stats_b)
    print(f"生成 {len(blocks)} 个飞书原生块")

    # 同时保存 Markdown 备份到 exports
    md_text = generate_markdown_backup(topics, date_str, stats_a, stats_b)
    exports_dir = ROOT / "exports"
    exports_dir.mkdir(exist_ok=True)
    md_path = exports_dir / f"GEO热点日报_{date_str}.md"
    md_path.write_text(md_text, encoding="utf-8")
    print(f"Markdown 备份已保存: {md_path}")

    if args.no_publish:
        print("跳过飞书发布 (--no-publish)")
        return

    from outputs.feishu import FeishuClient

    client = FeishuClient()
    if not client.app_id or not client.app_secret:
        print("[ERROR] 未配置飞书凭证")
        sys.exit(1)

    print(f"\n发布到飞书...")
    doc_id = publish_blocks_to_feishu(client, title, blocks, folder_token=args.folder)
    print(f"\n飞书文档链接: {client.get_doc_url(doc_id)}")


def generate_markdown_backup(topics, date_str, stats_a, stats_b) -> str:
    """生成简洁的 Markdown 备份（不做表格，纯段落）。"""
    lines = []
    inserted_a = stats_a["inserted"]
    inserted_b = stats_b["inserted"]
    merged_a = stats_a["merged"]
    merged_b = stats_b["merged"]
    total = inserted_a + inserted_b

    lines.append(f"# GEO热点日报 — {date_str}")
    lines.append("")
    lines.append(f"**System A:** INSERT {inserted_a} | MERGE {merged_a}")
    lines.append(f"**System B:** INSERT {inserted_b} | MERGE {merged_b}")
    lines.append(f"**合计净新增: {total}** | 合并已有: {merged_a + merged_b}")
    lines.append("")
    lines.append(f"## 热点详表（共 {len(topics)} 条）")
    lines.append("")

    for i, t in enumerate(topics, 1):
        lv = t.get("level", "C") or "C"
        score = t.get("heat_score", 0) or 0
        title = t.get("title") or t.get("canonical_title", "-") or "-"
        category = t.get("category", "-") or "-"
        source = t.get("source", "-") or "-"
        source_url = t.get("source_url", "-") or "-"
        summary = t.get("summary", "-") or "-"
        sd = t.get("score_detail", {}) or {}
        keywords = t.get("keywords", []) or []
        angles = t.get("angles", []) or []

        lines.append(f"### {i}. [{lv}级] [{score}分] {title}")
        lines.append("")
        lines.append(f"**分类:** {category} | **信源:** {source}")
        lines.append(f"**链接:** {source_url}")
        if isinstance(sd, dict) and sd:
            items = sorted(sd.items(), key=lambda x: x[1], reverse=True)
            sd_str = ", ".join(f"{k}={v}" for k, v in items if v > 0)
            lines.append(f"**评分:** {sd_str}")
        if keywords:
            lines.append(f"**关键词:** {', '.join(str(k) for k in keywords)}")
        if angles:
            lines.append("**角度:**")
            for a in angles[:5]:
                text = a.get("title", a) if isinstance(a, dict) else str(a)
                lines.append(f"- {text}")
        lines.append("")
        lines.append(f"> {summary}")
        lines.append("")

    return "\n".join(lines)


if __name__ == "__main__":
    main()
