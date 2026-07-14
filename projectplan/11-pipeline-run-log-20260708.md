# Pipeline Run Log - 2026-07-08

## Run Request

User asked Codex to run:

1. System A first.
2. Wait 10 minutes after System A.
3. Run System B.

## System A Run

- Start time: 2026-07-08 22:40 local time.
- Entry: `1content-ops-system/scripts/run_pipeline.py`
- Python: `C:\Users\86188\.workbuddy\binaries\python\envs\content_ops\Scripts\python.exe`
- Log files:
  - `logs/system_a_run_20260708_224039.out.log`
  - `logs/system_a_run_20260708_224039.err.log`

Observed result:

- Search completed successfully.
- Search stats:
  - 275 raw results.
  - 272 globally deduped results.
  - DDGS: 34 queries.
  - Sogou WeChat: 0 queries, because current configured Sogou rounds were skipped.
  - Google News: 38 queries.
  - Hacker News: 4 queries.
  - RSS: 1 query.
  - Tencent WSA: 23 queries.
- DeepSeek generation completed:
  - 272 raw items read.
  - 212 items kept after preprocessing.
  - 10 topics parsed from DeepSeek response.
- Database save failed for all 10 generated topics.

Failure:

```text
cannot access local variable 'actor' where it is not associated with a value
```

Impact:

- System A produced search raw/log files.
- System A inserted 0 new topics in this run.

## System B Run

- Waited 10 minutes after System A.
- Start time: 2026-07-08 22:56 local time.
- Entry: `scripts/run_full_pipeline.py`
- Python: `D:\KDR\anaconda\python.exe`
- Log files:
  - `logs/system_b_run_20260708_225618.out.log`
  - `logs/system_b_run_20260708_225618.err.log`

Observed result:

- Search completed.
- Search stats:
  - 809 raw results.
  - 682 deduped results.
  - Pre-filter: 682 -> 80 candidates.
  - Candidate source counts: DDGS 405, Tavily 81, Sogou WeChat 58, 36kr RSS 20, Brave 99, IT之家 RSS 19.
- LLM evaluation completed:
  - 80 candidates -> 6 batches.
  - 22 batch topics.
  - 22 deduped.
  - 20 final topics.
- Database save failed.

Failure stack:

```text
File "D:\click\molikeji\agent\1content-ops-system\scripts\save_topics.py", line 158, in save_topics
  existing = find_existing_event(conn, topic)
File "D:\click\molikeji\agent\1content-ops-system\scripts\topic_dedup.py", line 463, in find_existing_event
  if actor and obj:
UnboundLocalError: cannot access local variable 'actor' where it is not associated with a value
```

Impact:

- System B completed search and DeepSeek Batch-Shard-Merge evaluation.
- System B failed before saving final topics to SQLite.
- Because both A and B import the shared `topic_dedup.py`, the same bug blocks both systems at the database save stage.

## Root Cause

In `1content-ops-system/scripts/topic_dedup.py`, `find_existing_event()` uses `actor`, `obj`, and `event_date` in the new `actor + object + date` match block before those local variables are assigned.

The assignment currently appears after that block:

```python
actor = fp["event_subject"]
obj = fp["event_object"]
action = fp["event_action"]
event_date = fp["event_date"]
```

## Recommended Fix For Other Agent

Move the local variable assignment directly after `fp` is created, before any block uses `actor`, `obj`, `action`, or `event_date`.

Recommended defensive style:

```python
actor = fp.get("event_subject") or ""
obj = fp.get("event_object") or ""
action = fp.get("event_action") or ""
event_date = fp.get("event_date") or ""
```

Then remove the later duplicate assignment block to avoid future drift.

After fixing, rerun:

1. A lightweight unit check for `find_existing_event()` with topics missing actor/object/action.
2. `report_duplicate_events.py --date 2026-07-08 --format json`.
3. System A generation/save path.
4. System B save path, or the full pipeline if API cost is acceptable.

## Follow-up Change: Disable Sogou WeChat In System B

After the successful `--eval-only` run, several low-quality WeChat/公众号 style topics appeared again:

- `品牌做AI搜索优化，先避开这3个坑`
- `AI搜索品牌推荐榜：医疗险赛道首期排名发布`
- `GEO合规化避坑指南：315后中小企业如何避开AI投毒陷阱`

Root-cause check:

- These were traced to `_source_type = sogou_wechat`.
- `豆包AI搜索优化实战指南` came from DDGS via `spiderltd.com`.
- `First Page Sage` came from Brave.

Implemented mitigation in `scripts/run_full_pipeline.py`:

- `run_all_searches()` now has `use_sogou: bool = False`.
- Phase 2 Sogou WeChat is skipped by default.
- Added explicit opt-in CLI flag: `--with-sogou`.
- Existing `search_raw_*.json` files are also filtered before evaluation when `--with-sogou` is not set, so old `sogou_wechat` results do not re-enter LLM scoring through `--eval-only`.

Verification:

```text
python -m py_compile scripts/run_full_pipeline.py
```

passed.
