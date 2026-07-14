#!/usr/bin/env python3
"""Generate a source-quality review HTML from search_raw JSON.
Organized by source type so you can easily spot garbage sources.
"""
import json, sys
from pathlib import Path
from collections import defaultdict
from datetime import datetime

def main(json_path: str):
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    results = data["raw_results"]
    rounds_summary = data["rounds_summary"]
    search_date = data.get("search_date", "unknown")

    # ── Group by source_type ──
    by_source = defaultdict(list)
    for r in results:
        by_source[r["_source_type"]].append(r)

    # ── Source metadata ──
    SOURCE_LABELS = {
        "ddgs":        ("DuckDuckGo 搜索", "#667eea"),
        "wechat_node": ("搜狗微信",         "#52c41a"),
        "google_news": ("Google News",      "#ea4335"),
        "hn_api":      ("Hacker News API",  "#ff6600"),
        "kr_rss":      ("36氪 RSS",         "#1890ff"),
        "tencent_wsa": ("元宝 WSA 搜索",    "#722ed1"),
    }

    # ── Build round summary for reference ──
    round_info = {r["round"]: r for r in rounds_summary}

    # ── HTML ──
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>信源质量审查 · {search_date}</title>
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#1f2329;font-size:14px}}
header{{background:#fff;border-bottom:1px solid #e5e6eb;padding:18px 24px;position:sticky;top:0;z-index:10}}
h1{{margin:0 0 4px;font-size:18px}}
.sub{{color:#86909c;font-size:12px}}
.stats{{display:flex;gap:14px;margin-top:10px;flex-wrap:wrap}}
.stat{{background:#f2f3f5;border-radius:8px;padding:6px 12px;font-size:13px}}
.stat b{{color:#165dff;font-size:16px}}

/* ── Source section ── */
.source-section{{margin:20px 24px;max-width:1200px}}
.source-header{{display:flex;align-items:center;gap:10px;margin-bottom:10px;padding-bottom:8px;border-bottom:2px solid #e5e6eb}}
.source-dot{{width:12px;height:12px;border-radius:50%;flex-shrink:0}}
.source-name{{font-size:16px;font-weight:600}}
.source-count{{font-size:13px;color:#86909c}}

/* ── Result card ── */
.card{{background:#fff;border:1px solid #e5e6eb;border-radius:8px;padding:12px 16px;margin-bottom:8px;transition:box-shadow .15s}}
.card:hover{{box-shadow:0 2px 8px rgba(0,0,0,.1)}}
.card .idx{{font-size:11px;color:#c9cdd4;margin-bottom:2px}}
.card h3{{font-size:14px;line-height:1.45;margin-bottom:4px}}
.card h3 a{{color:#1f2329;text-decoration:none}}
.card h3 a:hover{{color:#165dff;text-decoration:underline}}
.card .snip{{font-size:12px;color:#4e5969;line-height:1.55;margin-bottom:6px}}
.card .meta{{font-size:11px;color:#86909c;display:flex;gap:14px;flex-wrap:wrap;align-items:center}}
.card .meta .domain{{color:#165dff;font-weight:500}}
.card .meta .round-tag{{background:#f2f3f5;padding:1px 7px;border-radius:8px;font-size:10px}}
.card .warn{{color:#f53f3f;font-weight:500}}

/* ── Garbage markers ── */
.garbage-indicators{{display:flex;gap:6px;flex-wrap:wrap;margin-top:4px}}
.gi{{font-size:10px;padding:1px 6px;border-radius:8px}}
.gi.repost{{background:#fff3e8;color:#d25f00}}
.gi.nodate{{background:#fff1f0;color:#f53f3f}}
.gi.susdate{{background:#fff1f0;color:#f53f3f}}
.gi.old{{background:#f2f3f5;color:#86909c}}

/* ── Nav ── */
nav{{display:flex;gap:6px;padding:12px 24px;background:#fff;border-bottom:1px solid #e5e6eb;overflow-x:auto;position:sticky;top:96px;z-index:9;flex-wrap:wrap}}
nav a{{font-size:12px;padding:5px 12px;border:1px solid #d9dde3;border-radius:16px;text-decoration:none;color:#4e5969;white-space:nowrap;cursor:pointer}}
nav a:hover{{border-color:#165dff;color:#165dff}}

/* ── Round summary table ── */
.summary-table{{width:100%;border-collapse:collapse;font-size:12px;margin:12px 0}}
.summary-table th,.summary-table td{{padding:6px 10px;text-align:left;border-bottom:1px solid #e5e6eb}}
.summary-table th{{color:#86909c;font-weight:500}}
.summary-table .zero{{color:#f53f3f;font-weight:600}}
.summary-table .low{{color:#d25f00}}
</style>
</head>
<body>
<header>
  <h1>🔍 信源质量审查 · {search_date}（早班）</h1>
  <div class="sub">共 {len(results)} 条结果 · {len(by_source)} 种信源类型 · {len(rounds_summary)} 个搜索轮次</div>
  <div class="stats">
    <div class="stat">总结果 <b>{len(results)}</b></div>
"""

    # Per-source stats
    for stype, items in sorted(by_source.items(), key=lambda x: -len(x[1])):
        label, color = SOURCE_LABELS.get(stype, (stype, "#86909c"))
        html += f'    <div class="stat">{label} <b>{len(items)}</b></div>\n'

    html += """  </div>
</header>

<!-- ── Round summary ── -->
<div style="padding:14px 24px;max-width:1200px">
  <h2 style="font-size:15px;margin-bottom:8px">📊 搜索轮次总览</h2>
  <table class="summary-table">
    <tr><th>轮次</th><th>主题</th><th>信源</th><th>查询数</th><th>原始结果</th><th>去重后</th><th>评估</th></tr>
"""

    for r in rounds_summary:
        label, color = SOURCE_LABELS.get(r["type"], (r["type"], "#86909c"))
        after = r["after_dedup"]
        raw = r["results_found"]
        # Quality assessment
        if raw == 0:
            grade = '<span class="zero">❌ 零结果</span>'
        elif after == 0:
            grade = '<span class="zero">❌ 全部重复</span>'
        elif after <= 2 and raw >= 10:
            grade = f'<span class="low">⚠ 仅{after}条有效</span>'
        elif raw < 5:
            grade = f'<span style="color:#86909c">结果偏少({raw})</span>'
        else:
            grade = f'<span style="color:#00a854">✓ {after}条</span>'

        html += f"""    <tr>
      <td>R{r["round"]}</td>
      <td>{r["topic"]}</td>
      <td><span style="color:{color};font-weight:500">{label}</span></td>
      <td>{r["queries_count"]}</td>
      <td>{raw}</td>
      <td>{after}</td>
      <td>{grade}</td>
    </tr>
"""

    html += """  </table>
</div>

<!-- ── Per-source navigation ── -->
<nav>
"""

    for stype in sorted(by_source.keys()):
        label, color = SOURCE_LABELS.get(stype, (stype, "#86909c"))
        count = len(by_source[stype])
        html += f'  <a href="#src-{stype}">{label} ({count}条)</a>\n'

    html += """</nav>

"""

    # ── Per-source detail ──
    for stype in sorted(by_source.keys(), key=lambda s: -len(by_source[s])):
        items = by_source[stype]
        label, color = SOURCE_LABELS.get(stype, (stype, "#86909c"))

        # Group items by round/topic for this source
        by_round = defaultdict(list)
        for item in items:
            by_round[item["_round"]].append(item)

        html += f"""<div class="source-section" id="src-{stype}">
  <div class="source-header">
    <span class="source-dot" style="background:{color}"></span>
    <span class="source-name">{label}</span>
    <span class="source-count">— {len(items)} 条结果，覆盖 {len(by_round)} 个轮次</span>
  </div>
"""

        # Show results by round within this source
        for round_num in sorted(by_round.keys()):
            round_items = by_round[round_num]
            round_topic = round_items[0]["_topic"]
            html += f"""  <div style="margin-bottom:4px;margin-top:12px;color:#86909c;font-size:12px;font-weight:500">
    ▸ R{round_num}: {round_topic} ({len(round_items)}条)
  </div>
"""
            for i, item in enumerate(round_items, 1):
                url = item["url"]
                title = item["title"]
                snippet = item.get("snippet", "")
                query = item.get("_query", "")

                # Extract domain
                try:
                    from urllib.parse import urlparse
                    domain = urlparse(url).netloc
                except:
                    domain = url

                # Garbage indicators
                indicators = []
                if item.get("_is_repost_platform"):
                    indicators.append('<span class="gi repost">转载平台</span>')
                if item.get("_date_confidence") == "none":
                    indicators.append('<span class="gi nodate">无日期</span>')
                if item.get("_date_suspicious"):
                    indicators.append('<span class="gi susdate">日期可疑</span>')
                event_date = item.get("_event_date", "")
                if event_date:
                    # Check if old
                    try:
                        ed = datetime.strptime(event_date, "%Y-%m-%d")
                        sd = datetime.strptime(search_date, "%Y-%m-%d")
                        if (sd - ed).days > 7:
                            indicators.append(f'<span class="gi old">旧闻({event_date})</span>')
                    except:
                        pass

                ct = item.get("_content_type", "")

                html += f"""    <div class="card">
      <div class="idx">#{i} · <span class="domain">{domain}</span> · 类型:{ct}{' · 日期:' + event_date if event_date else ''}</div>
      <h3><a href="{url}" target="_blank">{title}</a></h3>
      <div class="snip">{snippet[:300]}{'…' if len(snippet) > 300 else ''}</div>
      <div class="meta">
        <span>查询词: {query}</span>
        <span class="round-tag">R{round_num}</span>
"""

                if indicators:
                    html += f"""        <div class="garbage-indicators">{' '.join(indicators)}</div>
"""
                html += """      </div>
    </div>
"""

        html += """</div>
"""

    html += f"""<div style="text-align:center;padding:24px;color:#86909c;font-size:12px">
  Generated from {Path(json_path).name} · {len(results)} results · {len(by_source)} source types
</div>
</body>
</html>"""

    # Write output
    out_path = Path(json_path).parent.parent / "output" / f"source_quality_review_{search_date}.html"
    out_path.write_text(html, encoding="utf-8")
    print(f"Written {len(results)} results -> {out_path}")
    return str(out_path)

if __name__ == "__main__":
    if len(sys.argv) > 1:
        path = sys.argv[1]
    else:
        path = "D:/click/molikeji/agent/1content-ops-system/data/search_raw_2026-07-08.json"
    main(path)
