# Current Project Handoff - 2026-07-09

## Collaboration Model

- Codex reviews architecture, run results, defects, and proposed changes.
- Another agent often implements changes and reports back.
- Codex independently verifies implementation and tests before approving real pipeline runs.

## System A

- Entry: `1content-ops-system/scripts/run_pipeline.py`
- Search: `1content-ops-system/scripts/hot_topic_search.py`
- Evaluation and save: `1content-ops-system/scripts/generate_topics.py`
- Python:
  `C:\Users\86188\.workbuddy\binaries\python\envs\content_ops\Scripts\python.exe`
- LLM: DeepSeek API.
- Prompt: `1content-ops-system/prompts/evaluation.md`
- Sogou WeChat is disabled.
- Evaluation now uses Batch-Shard-Merge:
  - batch size 15
  - five workers
  - each batch returns up to 4-5 topics
  - final selection is currently capped at 12
  - minimum database score is 55
- Batch refactor tests: 20 tests passed at the last verification.

## System B

- Entry: `scripts/run_full_pipeline.py`
- Sources: DDGS, domestic media supplement, Brave, Tavily, 36kr RSS, Huxiu RSS,
  and IT Home RSS.
- Sogou WeChat is disabled by default and requires `--with-sogou` to enable.
- LLM: DeepSeek API.
- Prompt: `1content-ops-system/prompts/evaluation.md`
- Evaluation:
  - pre-filter cap 80 candidates
  - batch size 15
  - five workers
  - each batch asks for 3-5 topics
  - global final cap 20
- To target 50 new rows per run, the proposed design is:
  - candidate cap 150
  - per-batch output 8-10
  - final candidate pool around 70
  - add `--target-new 50`
  - check the database before saving and refill when a candidate would merge

## Shared Data And Deduplication

- Database: `1content-ops-system/data/content_ops.db`
- Shared dedup module: `1content-ops-system/scripts/topic_dedup.py`
- Major unresolved defect:
  System B still performs automatic merges with `match_method=unknown` and `confidence=0%`.
- Next deduplication change should prevent automatic UPDATE when confidence is zero or the
  match method is unknown.

## 2026-07-09 Run State

- System B first run: 13 inserted, 7 merged.
- System A successful backfill: 10 inserted.
- System A raw-response expansion: 27 inserted without another API call.
- System B rerun: 7 inserted, 12 merged, 1 rejected for severe age overage.
- Current rows with `date(fetched_at) = 2026-07-09`: 57.
- Latest new IDs: 572 through 578.

## Quality State

- Volume was intentionally prioritized when expanding from 23 to 50 rows.
- Near-duplicate themes remain, including Grok 4.5, Kling financing, LongCat,
  DeepSeek chips, and Alipay AI platform topics.
- System B zero-confidence merge behavior is the highest-priority correctness issue.

## Important Logs

- `projectplan/12-pipeline-run-log-20260709.md`
- `projectplan/13-system-a-batch-review-20260709.md`
- `projectplan/10-future-upgrade-todo.md`

## Suggested First Instruction In A New Thread

```text
请先读取 projectplan/14-current-handoff-20260709.md，
再读取 projectplan/12-pipeline-run-log-20260709.md 和
projectplan/13-system-a-batch-review-20260709.md。
这是上一轮协作的项目状态，请基于这些记录继续，不要重新猜测架构。
```
