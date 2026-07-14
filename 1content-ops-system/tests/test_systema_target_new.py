#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_systema_target_new.py — System A 定向新增（target_new / strict_target）验证
=================================================================================
仅做代码与单元测试，不调用真实搜索 / DeepSeek API，不写入真实 content_ops.db。

覆盖规格十大场景：
  1. 默认不传 target_new 时，现有行为完全不变（5-tuple 契约 + run_pipeline_core 默认归档）
  2. INSERT/MERGE/SKIP/FILTER 混合批：target_new 只计实际 INSERT
  3. 达到目标后立即停止，尾部候选绝不入库
  4. 候选不足（默认/非严格）：run_status=partial，退出码 0
  5. 候选不足（--strict-target）：退出码 2（不伪装成技术错误）
  6. 达到目标：退出码 0，status=success
  7. final_topics / inserted_topics 只含实际 INSERT 的选题
  8. P0（事件冲突拒绝混合）与 P1.2（同事件归并）防线在 target_new 模式下依然生效
  9. 参数组合与非法值校验（target_new 必须正整数；strict 须配 target；no-save+strict 拒绝）
 10. run_pipeline.py 透传 --target-new / --strict-target 给 generate_topics.py

所有 DB 操作均指向临时库（tempfile），绝不触碰真实 content_ops.db。
"""
import os
import sys
import json
import sqlite3
import tempfile
import types as _types
import unittest
from pathlib import Path
from datetime import datetime
from unittest import mock

import importlib.util

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate_topics as gt

# 与 test_generate_topics_save_guard.py 一致的基线 schema；dedup 列由
# ensure_dedup_schema 在 _save_topics_structured 内自动补齐。
BASE_SCHEMA = """
CREATE TABLE hot_topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT, source TEXT, source_url TEXT, heat_score INTEGER,
    topic_score INTEGER, score_detail TEXT, topic_reason TEXT,
    angles TEXT, keywords TEXT, category TEXT, published_at TEXT,
    summary TEXT, level TEXT, pain_point TEXT, fetched_at TEXT,
    supporting_sources TEXT
)
"""

SEED_URL = "http://seed.example.com/article/1"


def _make_topic(title, heat=80, track="track1", url="", source="测试来源", level="A",
                summary=None, angles=None, keywords=None, topic_reason="x",
                event_date="", event=None):
    d = {
        "title": title,
        "heat_score": heat,
        "level": level,
        "track": track,
        "source_url": url,
        "source": source,
        "summary": summary if summary is not None else ("这是一个内容足够长的测试摘要用于确保通过质量门禁检查 " + title),
        "angles": angles if angles is not None else [f"角度:{title}"],
        "keywords": keywords if keywords is not None else ["GEO", "AI"],
        "topic_reason": topic_reason,
        "event_date": event_date,
        "category": "市场热点" if track == "track1" else "行业选题",
        "score_detail": {"virality": 20, "timeliness": 25, "topic_heat": 15,
                         "industry_impact": 15, "commercial_value": 10,
                         "big_tech_relevance": 10, "actionability": 3, "exclusivity": 2},
    }
    if event:
        d.update(event)
    return d


class SystemATargetNewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.db_path = tmp.name
        conn = sqlite3.connect(self.db_path)
        conn.execute(BASE_SCHEMA)
        conn.commit()
        conn.close()
        self.today = datetime(2026, 7, 9)
        self.fetched = "2026-07-09T00:00:00.000000"
        self.tmpdir = tempfile.mkdtemp()
        # --input 占位文件（main() 边界测试用，避免去读真实 search_raw）
        self.input_file = Path(self.tmpdir) / "search_raw_stub.json"
        self.input_file.write_text(json.dumps({"raw_results": []}), encoding="utf-8")

    def tearDown(self):
        for p in (self.db_path,):
            if os.path.exists(p):
                os.unlink(p)
        import shutil
        if os.path.isdir(self.tmpdir):
            shutil.rmtree(self.tmpdir, ignore_errors=True)

    # ── 工具 ──
    def _insert_seed(self, **kwargs):
        defaults = {
            "title": "种子标题",
            "source": "种子来源",
            "source_url": SEED_URL,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI", "GEO"]),
            "category": "市场热点",
            "published_at": "2026-07-09",
            "supporting_sources": "[]",
        }
        defaults.update(kwargs)
        conn = sqlite3.connect(self.db_path)
        cur = conn.execute(
            f"INSERT INTO hot_topics ({', '.join(defaults.keys())}) "
            f"VALUES ({', '.join('?' for _ in defaults)})",
            list(defaults.values()),
        )
        conn.commit()
        seed_id = cur.lastrowid
        conn.close()
        return seed_id

    def _seed_row_dict(self, seed_id, match_method, confidence, source_url):
        return {
            "id": seed_id,
            "title": "种子标题",
            "source_url": source_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
            "supporting_sources": "[]",
            "event_key": "",
            "event_subject": "OpenAI",
            "event_object": "GPT",
            "event_action": "发布",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            "_match_method": match_method,
            "_confidence": confidence,
        }

    def _count_rows(self):
        conn = sqlite3.connect(self.db_path)
        n = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        conn.close()
        return n

    def _get_row(self, topic_id):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM hot_topics WHERE id=?", (topic_id,)).fetchone()
        conn.close()
        return dict(row) if row else None

    def _structured(self, topics, target_new=None, find_side_effect=None):
        """重定向 sqlite 连接到临时库并（可选）mock find_existing_event。"""
        real_connect = sqlite3.connect

        def _fake_connect(path, *a, **k):
            return real_connect(self.db_path, *a, **k)

        with mock.patch.object(gt.sqlite3, "connect", side_effect=_fake_connect), \
             mock.patch("builtins.print"):
            if find_side_effect is not None:
                with mock.patch.object(gt, "find_existing_event", side_effect=find_side_effect):
                    return gt._save_topics_structured(
                        topics, self.fetched, self.today, db_path=self.db_path, target_new=target_new)
            return gt._save_topics_structured(
                topics, self.fetched, self.today, db_path=self.db_path, target_new=target_new)

    # ════════════════════════════════════════════════════════════
    # 场景 1: 默认不传 target_new 时，现有行为完全不变
    # ════════════════════════════════════════════════════════════
    def test_default_no_target_unchanged(self):
        topics = [_make_topic(f"默认选题{i}", heat=80, url=f"http://d.com/{i}") for i in range(4)]
        d = self._structured(topics, target_new=None)
        # 全量处理，不提前停止
        self.assertEqual(d["processed"], 4)
        self.assertEqual(d["inserted"], 4)
        self.assertEqual(d["merged"], 0)
        self.assertEqual(d["skipped"], 0)
        self.assertEqual(d["filtered"], 0)
        self.assertEqual(d["target_new"], None)
        self.assertFalse(d["target_reached"])
        self.assertEqual(d["remaining_unprocessed"], 0)
        # 五元 tuple 契约仍成立（用全新 url，避免与上面 4 条冲突被 skip）
        fresh = [_make_topic(f"契约选题{i}", heat=80, url=f"http://e.com/{i}") for i in range(4)]
        tup = gt.save_topics(fresh, self.fetched, self.today, db_path=self.db_path)
        self.assertEqual(len(tup), 5)
        self.assertEqual(tup[0], 4)

    def test_default_run_pipeline_core_archive_unchanged(self):
        """run_pipeline_core 默认模式（无 target_new）：status=ok，save_stats 为 5-tuple，不早停。"""
        items = [{"title": f"候选{i}", "url": f"http://c.com/{i}", "_source_type": "ddgs",
                  "pub_time": "2026-07-09", "_topic": "geo", "snippet": f"摘要{i}"}
                 for i in range(4)]

        def topics_factory():
            return [_make_topic(f"选题{i}", heat=80, url=f"http://c.com/{i}") for i in range(4)]

        def call_fn(system_prompt, user_prompt, max_tokens):
            return {"content": json.dumps({"topics": topics_factory()}),
                    "finish_reason": "stop", "error": None}

        args_ns = _types.SimpleNamespace(shift="morning", date="2026-07-09",
                                          batch_size=15, max_workers=1, input=None)
        with mock.patch("builtins.print"):
            result = gt.run_pipeline_core(
                items, args_ns, "SYS", call_fn=call_fn, do_save=False, target_new=None,
                llm_raw_dir=self.tmpdir, eval_result_path=str(Path(self.tmpdir) / "eval.json"))
        self.assertEqual(result["status"], "ok")
        self.assertIsNone(result["target_new"])
        self.assertIsNone(result["save_stats"])  # do_save=False -> 不入库，避免触碰真实 DB
        self.assertEqual(result["final_count"], 4)
        self.assertFalse(result["strict_target"])

    # ════════════════════════════════════════════════════════════
    # 场景 2: INSERT/MERGE/SKIP/FILTER 混合批：target_new 只计实际 INSERT
    # ════════════════════════════════════════════════════════════
    def test_mixed_counts_only_insert_toward_target(self):
        seed_id = self._insert_seed(heat_score=80)
        topics = [
            _make_topic("MERGE_T", heat=92, url=SEED_URL,
                        keywords=["GEO", "AI", "OpenAI"]),          # 可信同 URL -> 合并
            _make_topic("SKIP_T", heat=90, url=SEED_URL),           # 不可信同 URL -> 跳过
            _make_topic("FILTER_T", heat=40, url="http://b.com"),  # 低分 -> 过滤
            _make_topic("INSERT_A", heat=80, url="http://new.com/a"),
            _make_topic("INSERT_B", heat=80, url="http://new.com/b"),
        ]

        def fake_find(conn, topic_dict):
            url = topic_dict.get("source_url") or ""
            title = topic_dict.get("title") or ""
            if url == SEED_URL:
                if title == "MERGE_T":
                    return self._seed_row_dict(seed_id, "source_url_exact", 1.0, SEED_URL)
                return self._seed_row_dict(seed_id, "unknown", 0.0, SEED_URL)
            return None

        d = self._structured(topics, target_new=2, find_side_effect=fake_find)

        self.assertEqual(d["inserted"], 2, "target_new=2 应只计 2 条实际 INSERT")
        self.assertEqual(d["merged"], 1)
        self.assertEqual(d["skipped"], 1)
        self.assertEqual(d["filtered"], 1)
        self.assertTrue(d["target_reached"], "MERGE/SKIP/FILTER 不计入目标，仍应达标")
        # 所有候选均被处理（尾部恰好为空）
        self.assertEqual(d["processed"], 5)
        self.assertEqual(d["remaining_unprocessed"], 0)
        # inserted_topics 仅含 INSERT_A / INSERT_B，绝不含合并/跳过项
        ins_titles = {t["title"] for t in d["inserted_topics"]}
        self.assertEqual(ins_titles, {"INSERT_A", "INSERT_B"})

    # ════════════════════════════════════════════════════════════
    # 场景 3: 达到目标后立即停止，尾部候选绝不入库
    # ════════════════════════════════════════════════════════════
    def test_tail_never_written_after_target_reached(self):
        topics = [_make_topic(f"INSERT_{i}", heat=80, url=f"http://x.com/{i}")
                  for i in range(5)]
        d = self._structured(topics, target_new=3)
        self.assertEqual(d["inserted"], 3)
        self.assertTrue(d["target_reached"])
        # 仅 3 条入库，尾部 2 条不在 DB
        self.assertEqual(self._count_rows(), 3)
        conn = sqlite3.connect(self.db_path)
        tail = conn.execute(
            "SELECT COUNT(*) FROM hot_topics WHERE source_url IN (?,?)",
            ("http://x.com/3", "http://x.com/4")).fetchone()[0]
        conn.close()
        self.assertEqual(tail, 0, "尾部候选（第4、5条）绝不入库")
        # outcomes 仅 3 条，且均为 inserted
        self.assertEqual(len(d["outcomes"]), 3)
        self.assertTrue(all(o["status"] == "inserted" for o in d["outcomes"]))
        self.assertEqual(d["remaining_unprocessed"], 2, "尾部 2 条计入 remaining_unprocessed")

    # ════════════════════════════════════════════════════════════
    # 场景 7: inserted_topics / final_topics 只含实际 INSERT 的选题
    # ════════════════════════════════════════════════════════════
    def test_inserted_topics_only_actual_inserts(self):
        seed_id = self._insert_seed(heat_score=80)
        topics = [
            _make_topic("MERGE_T", heat=92, url=SEED_URL, keywords=["GEO", "AI", "OpenAI"]),
            _make_topic("SKIP_T", heat=90, url=SEED_URL),
            _make_topic("FILTER_T", heat=40, url="http://b.com"),
            _make_topic("REAL_INSERT_1", heat=80, url="http://new.com/1"),
            _make_topic("REAL_INSERT_2", heat=80, url="http://new.com/2"),
        ]

        def fake_find(conn, topic_dict):
            url = topic_dict.get("source_url") or ""
            title = topic_dict.get("title") or ""
            if url == SEED_URL:
                if title == "MERGE_T":
                    return self._seed_row_dict(seed_id, "source_url_exact", 1.0, SEED_URL)
                return self._seed_row_dict(seed_id, "unknown", 0.0, SEED_URL)
            return None

        d = self._structured(topics, target_new=2, find_side_effect=fake_find)
        self.assertEqual(len(d["inserted_topics"]), 2)
        titles = {t["title"] for t in d["inserted_topics"]}
        self.assertEqual(titles, {"REAL_INSERT_1", "REAL_INSERT_2"})
        self.assertNotIn("MERGE_T", titles)
        self.assertNotIn("SKIP_T", titles)

    # ════════════════════════════════════════════════════════════
    # 场景 8: P0（事件冲突拒绝混合）与 P1.2（同事件归并）防线依然生效
    # ════════════════════════════════════════════════════════════
    def test_p0_p12_guards_active_in_target_mode(self):
        seed_id = self._insert_seed(heat_score=80)  # 种子事件主体 = OpenAI

        # T1: 与种子同 URL，但显式事件冲突（Anthropic 发布 Claude）-> 应拒绝混合，走 skip
        t1 = _make_topic("竞品发布", heat=90, url=SEED_URL,
                         event={"event_subject": "Anthropic", "event_object": "Claude",
                                "event_action": "发布"})
        # T2: 全新独立选题
        t2 = _make_topic("全新选题", heat=80, url="http://new.com/a")
        # T3 / T4: 同一事件（Meta 发布 Llama），应被 P1.2 同批归并 -> 1 个候选
        t3 = _make_topic("Meta 发布 Llama-1", heat=85, url="http://meta.com/1",
                         event={"event_subject": "Meta", "event_object": "Llama",
                                "event_action": "发布"})
        t4 = _make_topic("Meta 推出 Llama-2", heat=85, url="http://meta.com/2",
                         event={"event_subject": "Meta", "event_object": "Llama",
                                "event_action": "发布"})

        def fake_find(conn, topic_dict):
            url = topic_dict.get("source_url") or ""
            if url == SEED_URL:
                # 高可信 event_key_exact，但两侧显式事件冲突 -> events_compatible 返回 False
                return self._seed_row_dict(seed_id, "event_key_exact", 1.0, SEED_URL)
            return None

        d = self._structured([t1, t2, t3, t4], target_new=2, find_side_effect=fake_find)

        # T1 未合并（P0 防线）：merged=0，seed 字段未被污染
        self.assertEqual(d["merged"], 0, "事件冲突不应合并（P0 防线生效）")
        self.assertEqual(d["skipped"], 1, "冲突项应走到 skip（同 URL fallback）")
        self.assertEqual(d["inserted"], 2, "T2 + (T3/T4 归并后一条) = 2 条实际 INSERT")
        self.assertTrue(d["target_reached"])
        # 种子记录未被合并/混合：heat 仍为 80（未被 T1 的 90 覆盖），且未被写入 Anthropic
        seed = self._get_row(seed_id)
        self.assertEqual(seed["heat_score"], 80)
        self.assertNotEqual(seed["event_subject"], "Anthropic",
                            "P0 防线应拒绝混合，种子不应被写入冲突方事件")
        # 总记录：种子(1) + T2(1) + T3/T4 归并(1) = 3，绝不出现 4 条
        self.assertEqual(self._count_rows(), 3)
        self.assertFalse(any(r["event_subject"] == "Anthropic"
                             for r in (self._get_row(i + 1) for i in range(self._count_rows()))
                             if r), "不应存在被混合的 Anthropic 记录")

    # ════════════════════════════════════════════════════════════
    # 场景 9: 非法 target_new 值 -> ValueError（内部守卫）
    # ════════════════════════════════════════════════════════════
    def test_illegal_target_new_raises(self):
        topics = [_make_topic("X", heat=80, url="http://z.com/1")]
        for bad in (0, -1, -5, True, False):
            with self.assertRaises(ValueError, msg=f"target_new={bad!r} 应抛 ValueError"):
                gt._save_topics_structured(topics, self.fetched, self.today,
                                           db_path=self.db_path, target_new=bad)
        # 合法正整数不抛
        gt._save_topics_structured(topics, self.fetched, self.today,
                                   db_path=self.db_path, target_new=1)


# ════════════════════════════════════════════════════════════════
# 场景 4 / 5 / 6 / 9(main 边界): run_pipeline_core + main() 退出码
# ════════════════════════════════════════════════════════════════
def _canned(status, target_new, strict_target, target_reached, inserted):
    archive = {
        "config": {"shift": "morning", "date": "2026-07-09", "batch_size": 15,
                   "max_workers": 5, "model": "x", "input_file": None,
                   "total_candidates": 0, "num_batches": 0},
        "batches": [],
        "summary": {
            "total_batches": 0, "success_batches": 1, "failed_batches": None,
            "merge_before": 0, "dedup_after": 0, "p1_event_merge_count": 0,
            "final_count": inserted, "same_batch_merge_log": [], "save_stats": None,
            "track1_count": inserted, "track2_count": 0,
            "target_new": target_new, "strict_target": strict_target,
            "target_reached": target_reached, "shortfall": target_new - inserted,
            "candidate_pool_count": inserted, "processed_topics_count": inserted,
            "remaining_unprocessed": 0,
        },
    }
    save_stats = {
        "inserted": inserted, "merged": 0, "skipped": 0, "errors": 0, "filtered": 0,
        "processed": inserted, "remaining_unprocessed": 0, "target_new": target_new,
        "target_reached": target_reached, "outcomes": [], "inserted_topics": [],
    }
    return {
        "status": status, "final_count": inserted, "archive": archive,
        "save_stats": save_stats, "success_batches": 1, "failed_batches": 0,
        "target_new": target_new, "target_reached": target_reached,
        "strict_target": strict_target, "shortfall": target_new - inserted,
        "candidate_pool_count": inserted, "processed_topics_count": inserted,
        "remaining_unprocessed": 0,
    }


class SystemATargetNewExitCodeTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.input_file = Path(self.tmpdir) / "search_raw_stub.json"
        self.input_file.write_text(json.dumps({"raw_results": []}), encoding="utf-8")

    def tearDown(self):
        import shutil
        if os.path.isdir(self.tmpdir):
            shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _argv(self, *extra):
        # 注意：generate_topics.py 的 shift 是可选参数（--shift），不是位置参数
        return ["generate_topics.py", "--shift", "morning", "--date", "2026-07-09",
                "--input", str(self.input_file)] + list(extra)

    def _run_main_capture(self, argv, canned=None):
        """运行 gt.main()，捕获退出码（None 表示正常返回=退出码 0）。"""
        patch_kwargs = dict()
        with mock.patch.object(gt, "count_today", return_value=0), \
             mock.patch("builtins.print"), \
             mock.patch.object(sys, "argv", argv):
            if canned is not None:
                with mock.patch.object(gt, "run_pipeline_core", return_value=canned), \
                     mock.patch.object(gt, "run_pipeline_target_aware", return_value=canned):
                    return self._call_main()
            else:
                # 校验失败类测试不会到达 pipeline；用哨兵防止误触真实 DB
                with mock.patch.object(gt, "run_pipeline_core",
                                       side_effect=RuntimeError("不应到达 run_pipeline_core")), \
                     mock.patch.object(gt, "run_pipeline_target_aware",
                                       side_effect=RuntimeError("不应到达 run_pipeline_target_aware")):
                    return self._call_main()

    def _call_main(self):
        try:
            gt.main()
            return None
        except SystemExit as e:
            return e.code

    def test_scenario4_insufficient_default_partial_exit0(self):
        """候选不足（非严格）：run_status=partial，退出码 0。"""
        canned = _canned("partial", target_new=10, strict_target=False,
                         target_reached=False, inserted=3)
        code = self._run_main_capture(self._argv("--target-new", "10"), canned)
        self.assertIn(code, (None, 0), "非严格不足应退出码 0（正常返回）")

    def test_scenario5_strict_shortfall_exit2(self):
        """候选不足（--strict-target）：退出码 2，且不应伪装成技术错误（status=partial）。"""
        canned = _canned("partial", target_new=10, strict_target=True,
                         target_reached=False, inserted=3)
        code = self._run_main_capture(self._argv("--target-new", "10", "--strict-target"), canned)
        self.assertEqual(code, 2)

    def test_scenario6_target_reached_exit0(self):
        """达到目标：退出码 0，status=success。"""
        canned = _canned("success", target_new=5, strict_target=True,
                         target_reached=True, inserted=5)
        code = self._run_main_capture(self._argv("--target-new", "5", "--strict-target"), canned)
        self.assertIn(code, (None, 0), "达标应退出码 0（正常返回）")

    def test_scenario9_main_target_new_zero_exit1(self):
        code = self._run_main_capture(self._argv("--target-new", "0"))
        self.assertEqual(code, 1)

    def test_scenario9_main_strict_without_target_exit1(self):
        code = self._run_main_capture(self._argv("--strict-target"))
        self.assertEqual(code, 1)

    def test_scenario9_main_no_save_strict_exit1(self):
        code = self._run_main_capture(self._argv("--no-save", "--strict-target"))
        self.assertEqual(code, 1)

    def test_scenario9_main_target_new_nonint_exit2(self):
        """argparse 拒绝非整数 --target-new：退出码 2。"""
        code = self._run_main_capture(self._argv("--target-new", "abc"))
        self.assertEqual(code, 2)

    def test_scenario9_main_valid_target_no_validation_exit(self):
        """合法 --target-new：不触发校验退出，进入流水线（此处被 patch 返回达标）。"""
        canned = _canned("success", target_new=3, strict_target=False,
                         target_reached=True, inserted=3)
        code = self._run_main_capture(self._argv("--target-new", "3"), canned)
        self.assertIn(code, (None, 0), "合法 target_new 不应触发校验退出")


# ════════════════════════════════════════════════════════════════
# 场景 10: run_pipeline.py 透传 --target-new / --strict-target
# ════════════════════════════════════════════════════════════════
def _load_run_pipeline():
    spec = importlib.util.spec_from_file_location(
        "run_pipeline_target_test", str(ROOT / "scripts" / "run_pipeline.py"))
    rp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rp)
    return rp


class SystemATargetNewPipelinePassthroughTest(unittest.TestCase):
    def setUp(self):
        self.rp = _load_run_pipeline()

    def test_passthrough_target_new_and_strict(self):
        with mock.patch("subprocess.run") as mrun, \
             mock.patch("builtins.print"):
            sys.argv = ["run_pipeline.py", "morning", "--target-new", "5", "--strict-target"]
            self.rp.main()
        cmds = [c.args[0] for c in mrun.call_args_list]
        gen_cmd = next(c for c in cmds if any("generate_topics.py" in p for p in c))
        search_cmd = next(c for c in cmds if any("hot_topic_search.py" in p for p in c))
        self.assertIn("--target-new", gen_cmd)
        self.assertIn("5", gen_cmd)
        self.assertIn("--strict-target", gen_cmd)
        # 默认 wsa-profile 透传
        self.assertIn("--wsa-profile", search_cmd)
        self.assertIn("standard", search_cmd)

    def test_passthrough_default_no_target_args(self):
        with mock.patch("subprocess.run") as mrun, \
             mock.patch("builtins.print"):
            sys.argv = ["run_pipeline.py", "morning"]
            self.rp.main()
        cmds = [c.args[0] for c in mrun.call_args_list]
        gen_cmd = next(c for c in cmds if any("generate_topics.py" in p for p in c))
        self.assertNotIn("--target-new", gen_cmd)
        self.assertNotIn("--strict-target", gen_cmd)

    def test_passthrough_strict_without_target_exit1(self):
        with mock.patch("subprocess.run") as mrun, \
             mock.patch("builtins.print"):
            sys.argv = ["run_pipeline.py", "morning", "--strict-target"]
            with self.assertRaises(SystemExit) as cm:
                self.rp.main()
        self.assertEqual(cm.exception.code, 1)


class SystemAPipelineExitCodeTest(unittest.TestCase):
    """P1.3-1：run_pipeline.py 必须原样传播子进程退出码，且失败时不打印 completed。"""

    def setUp(self):
        self.rp = _load_run_pipeline()

    def _run(self, argv, run_side_effect):
        printed = []

        def fake_print(*a, **k):
            if a:
                printed.append(" ".join(str(x) for x in a))

        with mock.patch.object(self.rp.subprocess, "run", side_effect=run_side_effect), \
             mock.patch("builtins.print", side_effect=fake_print):
            saved = sys.argv
            sys.argv = argv
            code = 0
            try:
                self.rp.main()
            except SystemExit as e:
                code = e.code
            finally:
                sys.argv = saved
        return code, "\n".join(printed)

    def _joined(self, cmd):
        return " ".join(str(p) for p in cmd)

    def test_strict_shortfall_propagates_exit2_and_no_completed(self):
        def fail_gen(cmd, *a, **k):
            if "generate_topics.py" in self._joined(cmd):
                raise self.rp.subprocess.CalledProcessError(2, cmd)
            return None
        code, out = self._run(
            ["run_pipeline.py", "morning", "--target-new", "5", "--strict-target"], fail_gen)
        self.assertEqual(code, 2, "strict shortfall 必须原样传播子进程 exit 2")
        self.assertNotIn("[pipeline] completed", out, "失败时不得打印 [pipeline] completed")

    def test_search_step_failure_propagates_exit1(self):
        def fail_search(cmd, *a, **k):
            if "hot_topic_search.py" in self._joined(cmd):
                raise self.rp.subprocess.CalledProcessError(1, cmd)
            return None
        code, out = self._run(["run_pipeline.py", "morning"], fail_search)
        self.assertEqual(code, 1, "搜索步骤失败应传播 exit 1")
        self.assertNotIn("[pipeline] completed", out)

    def test_success_prints_completed_exit0(self):
        def ok(cmd, *a, **k):
            return None
        code, out = self._run(["run_pipeline.py", "morning"], ok)
        self.assertEqual(code, 0, "成功应 exit 0")
        self.assertIn("[pipeline] completed", out, "成功应打印 [pipeline] completed")


class SystemAArchiveRunStatusTest(unittest.TestCase):
    """P1.3-2：archive 必须显式写入 run_status（success/partial/no_topics/failed）。"""

    def _core(self, items, call_fn, target_new=None, strict_target=False, do_save=False,
              mock_save=None):
        tmp = tempfile.mkdtemp()
        args_ns = _types.SimpleNamespace(shift="morning", date="2026-07-09",
                                         batch_size=15, max_workers=1, input=None)
        epath = Path(tmp) / "eval.json"
        with mock.patch("builtins.print"):
            if mock_save is not None:
                with mock.patch.object(gt, "_save_topics_structured", return_value=mock_save):
                    return gt.run_pipeline_core(
                        items, args_ns, "SYS", call_fn=call_fn, do_save=do_save,
                        target_new=target_new, strict_target=strict_target,
                        llm_raw_dir=tmp, eval_result_path=str(epath))
            return gt.run_pipeline_core(
                items, args_ns, "SYS", call_fn=call_fn, do_save=do_save,
                target_new=target_new, strict_target=strict_target,
                llm_raw_dir=tmp, eval_result_path=str(epath))

    def _topics_factory(self, n=4):
        return [_make_topic(f"选题{i}", heat=80, url=f"http://c.com/{i}") for i in range(n)]

    def _call_ok(self, n=4):
        def call_fn(system_prompt, user_prompt, max_tokens):
            return {"content": json.dumps({"topics": self._topics_factory(n)}),
                    "finish_reason": "stop", "error": None}
        return call_fn

    def _call_fail(self):
        def call_fn(system_prompt, user_prompt, max_tokens):
            return {"content": "", "finish_reason": "error", "error": "boom"}
        return call_fn

    def _canned_save(self, target_reached):
        ins = 5 if target_reached else 1
        # inserted_topics 必须非空：run_pipeline_core 在 target_new 模式会把
        # final_topics = inserted_topics，若为空则 final 为空 -> status 落到
        # "partial" 分支（elif not final），无法验证 "success" 映射。
        return {
            "inserted": ins, "merged": 0, "skipped": 0, "errors": 0, "filtered": 0,
            "processed": ins, "same_batch_merged": 0, "input_total": 5,
            "remaining_unprocessed": 0 if target_reached else 4,
            "target_new": 5, "target_reached": target_reached,
            "outcomes": [],
            "inserted_topics": [{"title": f"T{i}", "track": "track1"} for i in range(ins)],
        }

    def test_default_run_status_success(self):
        result = self._core([{"title": f"候选{i}", "url": f"http://c.com/{i}",
                               "_source_type": "ddgs", "pub_time": "2026-07-09",
                               "_topic": "geo", "snippet": f"摘要{i}"} for i in range(4)],
                             self._call_ok(), target_new=None)
        self.assertEqual(result["archive"]["run_status"], "success")
        self.assertEqual(result["archive"]["summary"]["run_status"], "success")

    def test_target_reached_run_status_success(self):
        result = self._core([{"title": "x", "url": "http://c.com/0",
                               "_source_type": "ddgs", "pub_time": "2026-07-09",
                               "_topic": "geo", "snippet": "s"}],
                             self._call_ok(), target_new=5, do_save=True,
                             mock_save=self._canned_save(True))
        self.assertEqual(result["archive"]["run_status"], "success")
        self.assertTrue(result["target_reached"])

    def test_target_shortfall_run_status_partial(self):
        # strict shortfall：archive 先落 run_status=partial，再由 main() 退出 2
        result = self._core([{"title": "x", "url": "http://c.com/0",
                               "_source_type": "ddgs", "pub_time": "2026-07-09",
                               "_topic": "geo", "snippet": "s"}],
                             self._call_ok(), target_new=5, strict_target=True, do_save=True,
                             mock_save=self._canned_save(False))
        self.assertEqual(result["archive"]["run_status"], "partial")
        self.assertEqual(result["archive"]["summary"]["run_status"], "partial")
        self.assertTrue(result["strict_target"])
        self.assertFalse(result["target_reached"])

    def test_no_topics_run_status(self):
        result = self._core([], self._call_ok(), target_new=None)
        self.assertEqual(result["archive"]["run_status"], "no_topics")

    def test_all_failed_run_status_failed(self):
        result = self._core([{"title": "x", "url": "http://c.com/0",
                               "_source_type": "ddgs", "pub_time": "2026-07-09",
                               "_topic": "geo", "snippet": "s"}],
                             self._call_fail(), target_new=None)
        self.assertEqual(result["status"], "all_failed")
        self.assertEqual(result["archive"]["run_status"], "failed")
        self.assertEqual(result["archive"]["summary"]["run_status"], "failed")


class SystemASameBatchMergeTest(unittest.TestCase):
    """P1.3-3：same_batch_merged + remaining_unprocessed 防御性语义。"""

    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.db_path = tmp.name
        conn = sqlite3.connect(self.db_path)
        conn.execute(BASE_SCHEMA)
        conn.commit()
        conn.close()
        self.today = datetime(2026, 7, 9)
        self.fetched = "2026-07-09T00:00:00.000000"

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def _structured(self, topics, target_new=None):
        real_connect = sqlite3.connect

        def _fake_connect(path, *a, **k):
            return real_connect(self.db_path, *a, **k)

        with mock.patch.object(gt.sqlite3, "connect", side_effect=_fake_connect), \
             mock.patch("builtins.print"):
            return gt._save_topics_structured(
                topics, self.fetched, self.today, db_path=self.db_path, target_new=target_new)

    def test_same_batch_merged_and_remaining_tail(self):
        # 两条同标题+同显式事件指纹（同批内存去重合并）+ 10 条不同 INSERT 候选；target 提前停止
        # 注意：_save_topics_structured 的同批去重走 deduplicate_topics，
        # 仅当 normalized_events_mergeable 命中（显式 event_* 一致）才会合并，而非仅同 URL。
        dup_url = "http://dup.example.com/x"
        _ev = {"event_subject": "DupOrg", "event_object": "DupModel", "event_action": "发布"}
        topics = [
            _make_topic("DUP_A", heat=80, url=dup_url, event=dict(_ev)),
            _make_topic("DUP_A", heat=80, url=dup_url, event=dict(_ev)),
        ] + [_make_topic(f"INS_{i}", heat=80, url=f"http://ins.example.com/{i}")
             for i in range(10)]
        d = self._structured(topics, target_new=3)

        self.assertGreaterEqual(d["same_batch_merged"], 1,
                                "同 URL 候选应在本层同批内存去重中被合并")
        # 不变式：processed == inserted+merged+skipped+filtered+errors
        self.assertEqual(
            d["processed"],
            d["inserted"] + d["merged"] + d["skipped"] + d["filtered"] + d["errors"])
        # remaining_unprocessed = 去重后未被 DB 循环处理的尾部（= len(deduped)-db_processed）
        deduped_count = len(topics) - d["same_batch_merged"]  # flat_list 等长（均有效）
        self.assertEqual(d["remaining_unprocessed"], deduped_count - d["processed"])
        # 与错误公式（输入数 - processed）相比必须不同
        wrong = len(topics) - d["processed"]
        self.assertNotEqual(d["remaining_unprocessed"], wrong,
                            "remaining_unprocessed 不能用 输入数-processed 误算")
        self.assertEqual(d["inserted"], 3)
        self.assertTrue(d["target_reached"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
