#!/usr/bin/env python3
"""Generate System B source-quality review HTML from search_raw JSON.

Output style is identical to the "search_raw_review" card layout:
sticky header with stats, topic-type filter chips, source filter chips,
keyword search, nodate / suspicious toggles, and flat result cards.

Data mapping (System B raw -> card fields):
  title            -> t   (card title)
  url              -> u   (link)
  snippet          -> s   (snippet)
  _topic           -> tp  (topic-type badge / filter)
  _source_type     -> st  (source badge / filter)
  _content_type    -> ct  (content-type badge)
  pub_time/_event_date -> dt  (date badge; empty = no date)
  _query           -> q   (query shown in meta)
  _date_suspicious -> susp
  (not pub_time/_event_date) -> nodate
  _is_repost_platform -> repost
  _round           -> rd  (round shown in meta)
"""
import json, re, sys
from pathlib import Path
from collections import Counter
from datetime import datetime, timedelta

SOURCE_LABELS = {
    "ddgs":         "DDGS 搜索",
    "sogou_wechat": "搜狗微信",
    "36kr_rss":     "36氪 RSS",
    "ithome_rss":   "IT之家 RSS",
    "huxiu_rss":    "虎嗅 RSS",
    "brave":        "Brave Search",
    "tavily":       "Tavily Search",
    "google_news":  "GoogleNews",
    "tencent_wsa":  "元宝WSA",
    "hn_api":       "HackerNews",
    "kr_rss":       "36氪RSS",
}

STOPPED_TOPICS = {
    "行业选题+GEO核心",
    "招标中标+GEO市场信号",
    "内容平台:头条知乎百家号",
    "AI行业新闻",
    "国内综合媒体补充",
    "微信爆款",
    "微信爆款补充",
}


def esc(s: str) -> str:
    return (s or "").replace("\\", "\\\\").replace('"', '\\"')


def infer_display_date(record: dict, search_date: str) -> str:
    explicit = record.get("pub_time") or record.get("_event_date") or ""
    if explicit:
        return explicit[:10]

    try:
        base = datetime.strptime(search_date, "%Y-%m-%d").date()
    except ValueError:
        base = datetime.now().date()

    text = " ".join(str(record.get(k, "")) for k in ("snippet", "title"))
    relative_patterns = [
        (re.compile(r"(\d+)\s*(?:minutes?|mins?)\s*ago", re.I), "minutes"),
        (re.compile(r"(\d+)\s*(?:hours?|hrs?)\s*ago", re.I), "hours"),
        (re.compile(r"(\d+)\s*days?\s*ago", re.I), "days"),
        (re.compile(r"(\d+)\s*weeks?\s*ago", re.I), "weeks"),
        (re.compile(r"(\d+)\s*分钟前"), "minutes"),
        (re.compile(r"(\d+)\s*小时(?:前)?"), "hours"),
        (re.compile(r"(\d+)\s*天前"), "days"),
        (re.compile(r"昨天"), "yesterday"),
        (re.compile(r"今天"), "today"),
    ]
    for pattern, unit in relative_patterns:
        m = pattern.search(text)
        if not m:
            continue
        if unit in ("minutes", "hours", "today"):
            return base.isoformat()
        if unit == "days":
            return (base - timedelta(days=int(m.group(1)))).isoformat()
        if unit == "weeks":
            return (base - timedelta(weeks=int(m.group(1)))).isoformat()
        if unit == "yesterday":
            return (base - timedelta(days=1)).isoformat()

    return ""


def main(json_path: str):
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    raw_results = data["raw_results"]
    raw_rounds_summary = data.get("rounds_summary", [])
    search_date = data.get("search_date", "unknown")
    source_name = Path(json_path).name
    stopped_topics_hit = Counter(r.get("_topic", "—") for r in raw_results if r.get("_topic") in STOPPED_TOPICS)
    results = [r for r in raw_results if r.get("_topic") not in STOPPED_TOPICS]
    rounds_summary = [r for r in raw_rounds_summary if r.get("topic") not in STOPPED_TOPICS]
    filtered_count = len(raw_results) - len(results)

    # ── Counters ──
    tp_counts = Counter(r.get("_topic", "—") for r in results)
    st_counts = Counter(r.get("_source_type", "—") for r in results)
    total = len(results)
    raw_total = len(raw_results)
    num_sources = len(st_counts)
    num_rounds = len(rounds_summary)
    nodate_count = sum(1 for r in results if not infer_display_date(r, search_date))
    susp_count = sum(1 for r in results if r.get("_date_suspicious"))

    # ── Build DATA array (JS literal) ──
    records = []
    for r in results:
        pub_time = infer_display_date(r, search_date)
        records.append({
            "t": r.get("title", ""),
            "u": r.get("url", ""),
            "s": r.get("snippet", ""),
            "tp": r.get("_topic", "—"),
            "st": r.get("_source_type", "—"),
            "ct": r.get("_content_type", ""),
            "dt": pub_time,
            "q": r.get("_query", ""),
            "susp": bool(r.get("_date_suspicious")),
            "nodate": (not pub_time),
            "repost": bool(r.get("_is_repost_platform")),
            "rd": r.get("_round", ""),
        })
    data_js = json.dumps(records, ensure_ascii=False)
    # guard against breaking out of <script>
    data_js = data_js.replace("</", "<\\/")

    # ── Filter chips ──
    all_btn = f'<button class="fbtn on" data-tp="__ALL__">全部 <span class="c">{total}</span></button>'
    tp_btns = "".join(
        f'<button class="fbtn" data-tp="{esc(tp)}">{esc(tp)} <span class="c">{n}</span></button>'
        for tp, n in tp_counts.most_common()
    )
    st_btns = "".join(
        f'<button class="fbtn src" data-st="{esc(st)}">{esc(SOURCE_LABELS.get(st, st))} <span class="c">{n}</span></button>'
        for st, n in st_counts.most_common()
    )

    gen_at = datetime.now().strftime("%H:%M")

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>System B 信源质量审查 · {search_date}</title>
<style>
*{{box-sizing:border-box}}
body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;margin:0;background:#f5f6f8;color:#1f2329;font-size:14px}}
header{{background:#fff;border-bottom:1px solid #e5e6eb;padding:18px 24px;position:sticky;top:0;z-index:10}}
h1{{margin:0 0 6px;font-size:18px}}
.sub{{color:#86909c;font-size:12px}}
.stats{{display:flex;gap:18px;margin-top:10px;flex-wrap:wrap}}
.stat{{background:#f2f3f5;border-radius:8px;padding:8px 14px}}
.stat b{{font-size:18px;color:#165dff}}
.bar{{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;align-items:center}}
.fbtn{{border:1px solid #d9dde3;background:#fff;border-radius:16px;padding:5px 12px;cursor:pointer;font-size:12px;color:#4e5969}}
.fbtn:hover{{border-color:#165dff;color:#165dff}}
.fbtn.on{{background:#165dff;border-color:#165dff;color:#fff}}
.fbtn .c{{opacity:.6;margin-left:4px}}
input{{border:1px solid #d9dde3;border-radius:8px;padding:7px 12px;font-size:13px;width:260px}}
.toggles{{display:flex;gap:8px;margin-left:auto}}
.toggles label{{font-size:12px;color:#4e5969;display:flex;align-items:center;gap:4px;cursor:pointer}}
main{{padding:18px 24px;max-width:1100px;margin:0 auto}}
.card{{background:#fff;border:1px solid #e5e6eb;border-radius:10px;padding:14px 16px;margin-bottom:12px}}
.card .top{{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:6px}}
.badge{{font-size:11px;padding:2px 8px;border-radius:10px;background:#e8f3ff;color:#165dff}}
.badge.src{{background:#e8ffea;color:#00a854}}
.badge.ct{{background:#fff3e8;color:#d25f00}}
.badge.warn{{background:#fff1f0;color:#f53f3f}}
.badge.mut{{background:#f2f3f5;color:#86909c}}
.card h3{{margin:4px 0 6px;font-size:15px;line-height:1.4}}
.card h3 a{{color:#1f2329;text-decoration:none}}
.card h3 a:hover{{color:#165dff}}
.card .snip{{color:#4e5969;line-height:1.6;font-size:13px}}
.card .meta{{margin-top:8px;color:#86909c;font-size:12px}}
.empty{{text-align:center;color:#86909c;padding:40px}}
</style></head>
<body>
<header>
  <h1>System B 信源质量审查 · {search_date}（早班）</h1>
  <div class="sub">数据源 data/{source_name} ｜ 展示 {total}/{raw_total} 条 ｜ 已过滤废弃轮次 {filtered_count} 条 ｜ 生成于 {gen_at}</div>
  <div class="stats">
    <div class="stat">总条数 <b>{total}</b></div>
    <div class="stat">信源数 <b>{num_sources}</b></div>
    <div class="stat">轮次 <b>{num_rounds}</b></div>
    <div class="stat">无日期 <b style="color:#d25f00">{nodate_count}</b></div>
    <div class="stat">可疑日期 <b style="color:#f53f3f">{susp_count}</b></div>
  </div>
  <div class="bar">
    {all_btn}{tp_btns}
  </div>
  <div class="bar">
    <span style="font-size:12px;color:#86909c">按信源：</span>{st_btns}
    <input id="kw" placeholder="搜索标题/摘要关键词…">
    <div class="toggles">
      <label><input type="checkbox" id="f_nodate"> 仅看无日期</label>
      <label><input type="checkbox" id="f_susp"> 仅看可疑日期</label>
    </div>
  </div>
</header>
<main id="list"></main>
<script>
const DATA = {data_js};
const list = document.getElementById('list');
let curTp = '__ALL__', curSt = '__ALL__';
function badge(cls,txt){{return `<span class="badge ${{cls}}">${{txt}}</span>`;}}
function card(r){{
  const flags = [];
  if(r.nodate) flags.push(badge('warn','无日期'));
  if(r.susp) flags.push(badge('warn','可疑日期'));
  if(r.repost) flags.push(badge('mut','转载平台'));
  const link = r.u ? `<a href="${{r.u}}" target="_blank" rel="noopener">${{r.t}}</a>` : r.t;
  return `<div class="card">
    <div class="top">${{badge('',r.tp)}}${{badge('src',r.st)}}${{badge('ct',r.ct||'—')}}${{r.dt?badge('mut',r.dt):''}}${{flags.join('')}}</div>
    <h3>${{link}}</h3>
    <div class="snip">${{r.s||'（无摘要）'}}</div>
    <div class="meta">查询词：${{r.q||'—'}}${{r.rd?(' · 轮次 R'+r.rd):''}}</div>
  </div>`;
}}
function render(){{
  const kw = document.getElementById('kw').value.trim().toLowerCase();
  const onlyNo = document.getElementById('f_nodate').checked;
  const onlySusp = document.getElementById('f_susp').checked;
  let out = DATA.filter(r=>{{
    if(curTp!=='__ALL__' && r.tp!==curTp) return false;
    if(curSt!=='__ALL__' && r.st!==curSt) return false;
    if(onlyNo && !r.nodate) return false;
    if(onlySusp && !r.susp) return false;
    if(kw && !(r.t.toLowerCase().includes(kw) || r.s.toLowerCase().includes(kw))) return false;
    return true;
  }}).map(card).join('');
  list.innerHTML = out || '<div class="empty">没有匹配的结果</div>';
}}
document.querySelectorAll('.fbtn[data-tp]').forEach(b=>b.onclick=()=>{{
  document.querySelectorAll('.fbtn[data-tp]').forEach(x=>x.classList.remove('on'));
  b.classList.add('on'); curTp=b.dataset.tp; render();
}});
document.querySelectorAll('.fbtn.src').forEach(b=>b.onclick=()=>{{
  if(b.classList.contains('on')){{b.classList.remove('on');curSt='__ALL__';}}
  else{{document.querySelectorAll('.fbtn.src').forEach(x=>x.classList.remove('on'));b.classList.add('on');curSt=b.dataset.st;}}
  render();
}});
document.getElementById('kw').oninput=render;
document.getElementById('f_nodate').onchange=render;
document.getElementById('f_susp').onchange=render;
render();
</script></body></html>"""

    out_path = Path(json_path).parent.parent / "output" / f"systemB_source_review_{search_date}.html"
    out_path.write_text(html, encoding="utf-8")
    print(f"Written {total} results -> {out_path}")
    return str(out_path)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        path = sys.argv[1]
    else:
        # NOTE: search_raw_2026-07-08.json 现已被 System A 的 hot_topic_search.py
        # 覆盖为 System A 数据（含 元宝WSA/GoogleNews/HackerNews）。System B 的源数据
        # 快照在 .bak_pre20260708.json（ddgs/sogou_wechat/36kr_rss/ithome_rss）。
        # 两者共用同一文件名是冲突根因，建议后续给 System B 单独的数据文件。
        path = "D:/click/molikeji/agent/1content-ops-system/data/search_raw_2026-07-08.bak_pre20260708.json"
    main(path)
