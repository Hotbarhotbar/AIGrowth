# System A Batch-Shard-Merge Review - 2026-07-09

## Verification

- `generate_topics.py` compiles.
- All 13 mock unit tests pass.
- The implementation now performs batch evaluation with default batch size 15 and five workers.
- DeepSeek raw batch responses are persisted before parsing.
- All-batch failure prevents database writes.

## Blocking Findings

1. The existing-topic `UPDATE` in `save_topics()` has 12 SQL placeholders but only 11 bound values.
   The `keywords` value is missing, shifting every later value and causing every merge update to fail.
   Add `json.dumps(merged_fields.get("keywords", keywords), ensure_ascii=False)` before
   `merged_fields.get("supporting_sources", "")`, and avoid double-encoding supporting sources.

2. `merge_results()` auto-merges when title similarity is greater than 0.5 or event keys match.
   This bypasses the stricter `should_merge_topics()` checks in the shared dedup module and can
   merge different events. Lowering the threshold would make this worse, not better.
   Prefer exact URL, then high title similarity (for example 0.75), or a positive
   `should_merge_topics()` result with a defined minimum confidence.

3. The evaluation archive is written before `save_topics()` and is never updated afterward.
   It therefore does not contain the promised database insertion/merge/filter/error statistics.

## Additional Findings

- Raw response filenames contain only date, shift, batch, and attempt. A rerun on the same date
  overwrites the previous audit artifacts. Include a per-run timestamp or run ID.
- `recover_candidate_data()` reads `_source_type` from normalized candidates, but the normalized
  key is `source_type`. This can record the search topic label instead of the actual source type.
- The 2026-07-09 backup does not broadly lack dates: 266 of 281 records contain `pub_time`.
- Add CLI validation requiring `batch_size >= 1` and `max_workers >= 1`.

## Decision

Do not run the real 2026-07-09 backfill until the SQL binding error and over-aggressive merge
logic are fixed and covered by tests.

## Independent Recheck After Fixes

The reported fixes were independently inspected and the full suite was rerun:

```text
py_compile: passed
unittest: Ran 18 tests in 0.313s - OK
```

Confirmed fixed:

- The missing `keywords` SQL binding was added.
- High title similarity now uses a 0.75 threshold.
- Medium title similarity no longer merges without a matching event key.
- Database UPDATE and INSERT/filter tests were added.
- Source recovery uses the normalized `source_type` field.
- Raw response filenames include a run timestamp.
- Archive generation now occurs after database saving.

Residual issues before a real backfill:

1. `merged_fields["supporting_sources"]` is already JSON text from `merge_topic_fields()`,
   but `save_topics()` applies `json.dumps()` again. Store it directly to avoid double encoding.
2. `fetched_at_iso` is always set to the selected date at midnight. Restore the previous behavior:
   use the actual current timestamp for a normal current-day run, and midnight only for a
   historical `--date` backfill.
3. The archive contains a top-level populated `save_stats`, while `summary.save_stats` is always
   `null`. Remove the duplicate summary field or populate it consistently.
4. Add argument validation for `batch_size >= 1` and `max_workers >= 1`.

The real API backfill remains deferred until items 1 and 2 are fixed.

## Second Recheck

The next revision passed `20/20` tests and fixed supporting-source encoding, archive statistics,
and CLI lower-bound validation.

One timestamp issue remains. The implementation decides whether a run is historical by checking
whether `--input` was supplied. Input selection and event date are independent concepts:

- A current-day run may legitimately use `--input` and should still use the actual run time.
- A historical date may use the default date-derived input path and should still use midnight.

Determine historical status by comparing `args.date` with the current local date, not by checking
`args.input`. The two timestamp tests currently encode the incorrect input-based behavior and must
be changed to test current versus historical dates.

The real API backfill remains deferred until this final timestamp condition is corrected.
