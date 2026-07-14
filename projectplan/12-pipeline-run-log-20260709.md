# Pipeline Run Log - 2026-07-09

## System A

Command:

```text
C:\Users\86188\.workbuddy\binaries\python\envs\content_ops\Scripts\python.exe scripts\run_pipeline.py
```

Result: partial failure.

- Search completed at 09:14.
- 281 raw results were retained after global deduplication.
- Sogou WeChat was disabled; zero Sogou queries were made.
- Raw search data was saved to `1content-ops-system/data/search_raw_2026-07-09.json`.
- DeepSeek returned malformed/truncated JSON, so parsing failed and no System A topics were inserted.
- A generation-only retry failed for the same reason at roughly 17K response characters.
- Before System B ran, the System A files were preserved as:
  - `1content-ops-system/data/search_raw_2026-07-09_system_a.json`
  - `1content-ops-system/data/search_log_2026-07-09_system_a.json`

Required follow-up:

- Replace System A's single large DeepSeek call with batch-shard-merge, or reduce the required output size.
- Save the raw DeepSeek response before parsing so malformed responses can be repaired or audited without another API call.

## System B

Command:

```text
python scripts/run_full_pipeline.py
```

Result: success.

- Sogou WeChat was disabled by default.
- Search produced 728 raw results and 621 deduplicated results.
- Source totals entering pre-filter: DDGS 407, Tavily 71, Brave 104, IT Home RSS 19, 36kr RSS 20.
- Pre-filter selected 80 candidates.
- Batch-shard evaluation produced 25 topics, deduplicated to 20 final topics.
- Database write completed: 13 new rows and 7 merges.
- Report: `outputs/hotspot-summary-2026-07-09.md`.

Observed risk:

- Several merges still reported `unknown, conf=0%`, including merges into existing IDs 485, 427, 519, 517, 488, and 51.
- Empty event keys were still generated for several ranking/guide topics.
- These cases require a separate deduplication precision audit before zero-confidence merging can be trusted.

## System A Backfill After Batch Refactor

Run completed at 10:47 using the preserved System A input file.

- 220 candidates were split into 15 batches.
- All 15 batches succeeded.
- Batch results produced 71 topics before final selection.
- Final selection: 10 topics.
- Database result: 10 inserted, 0 merged, 0 skipped, 0 errors, 0 filtered.
- New database IDs: 535 through 544.

Combined database contribution for 2026-07-09:

- System B: 13 new rows (IDs 522-534) plus 7 updates to existing rows.
- System A: 10 new rows (IDs 535-544).
- Total newly created rows: 23.

## Expansion To 50 Daily Rows

At 11:10, the persisted raw DeepSeek responses from the successful System A batch run were
reused. No additional search or LLM API calls were made.

- Starting daily rows: 23.
- Additional System A batch topics inserted: 27.
- New IDs: 545 through 571.
- Final daily rows: exactly 50.
- Write errors: 0.
- Audit: `1content-ops-system/data/backfill_target50_2026-07-09_111044.json`.
- Pre-write database snapshot:
  `1content-ops-system/data/backups/content_ops_before_target50_20260709_111008.db`.

Quality note:

- This expansion intentionally prioritized volume.
- Near-duplicate themes remain, including Grok 4.5, Kling financing, LongCat, DeepSeek chips,
  and Alipay AI platform topics.

## System B Rerun At 11:19

System B was run again as a complete search, evaluation, and database-write pipeline.

- Sogou WeChat remained disabled.
- Search: 734 raw results, 623 after URL deduplication.
- Pre-filter: 80 candidates.
- Evaluation: 6 batches, 23 selected batch topics, 20 final topics.
- Database result: 7 inserted, 12 merged, 1 rejected for severe age overage.
- New IDs: 572 through 578.
- Daily row count increased from 50 to 57.
- Report `outputs/hotspot-summary-2026-07-09.md` was overwritten with this latest run.
- Database snapshot before the run:
  `1content-ops-system/data/backups/content_ops_before_system_b_rerun_20260709_111918.db`.

Observed issue for the next work item:

- Most merge decisions still reported `unknown, conf=0%`.
- These zero-confidence merges affected existing IDs 428, 444, 438, 530, 484, 497, 489,
  488, 531, 439, 51, and 493.
- The next change should prevent automatic database updates when merge confidence is zero or
  the match method is unknown.
