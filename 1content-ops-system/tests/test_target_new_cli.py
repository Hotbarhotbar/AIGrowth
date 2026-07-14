#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""System B --target-new CLI 接线与退出状态测试。

覆盖:
  1. resolve_capacity() 纯函数 — 普通默认、target 比例、显式覆盖
  2. main() 容量接线 — capacity 传入 prefilter/evaluate
  3. main() target_new 接线 — 透传 _save_to_database
  4. 退出码 — 达标 0、默认 shortfall 0、strict shortfall 2、topics=0 1
  5. CLI 组合校验 — search-only+target、strict-target 无 target
  6. 审计持久化 — eval JSON 含 capacity_profile + save_stats、morning/evening 命名

全部使用 mock 和临时目录，无真实搜索 / LLM / DB 写入。
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent  # 1content-ops-system/
sys.path.insert(0, str(ROOT.parent / "scripts"))  # repo-root/scripts/
sys.path.insert(0, str(ROOT / "scripts"))

import run_full_pipeline as rfp
import save_topics as st


# ═══════════════════════════════════════════════════════════════
# helpers
# ═══════════════════════════════════════════════════════════════

def _make_topic(title="测试选题", source_url=None, heat_score=80, level="A"):
    if source_url is None:
        source_url = f"http://example.com/{title}"
    return {
        "title": title, "source_url": source_url,
        "heat_score": heat_score, "level": level,
        "category": "国家政策", "summary": f"这是关于{title}的一篇内容足够长的测试摘要用于确保通过质量门禁检查。",
        "keywords": [title], "event_date": "2026-07-09",
        "source": "测试来源", "topic_reason": "测试理由",
        "angles": [], "pain_point": "",
        "score_detail": {"virality": 20, "timeliness": 25, "topic_heat": 15,
                         "industry_impact": 15, "commercial_value": 10,
                         "big_tech_relevance": 10, "actionability": 3, "exclusivity": 2},
    }


def _make_save_stats(**overrides):
    """Return a valid save_topics stats dict with optional overrides."""
    base = {
        "input_total": 1, "processed": 1, "remaining_unprocessed": 0,
        "target_new": None, "target_reached": None,
        "inserted": 1, "merged": 0, "skipped": 0,
        "warned": 0, "rejected": 0, "untrusted": 0,
    }
    base.update(overrides)
    return base


_TODAY = date.today().isoformat()


# ═══════════════════════════════════════════════════════════════
# A: resolve_capacity() 纯函数
# ═══════════════════════════════════════════════════════════════

class TestResolveCapacity(unittest.TestCase):
    """resolve_capacity() 纯函数 — 无 mock，无副作用。"""

    def test_normal_default_80_3_dash_5_20(self):
        """普通模式（无 target_new，无显式 max_candidates）→ 80/3-5/20。"""
        c = rfp.resolve_capacity(None, None)
        self.assertEqual(c["max_candidates"], 80)
        self.assertEqual(c["per_batch_min"], 3)
        self.assertEqual(c["per_batch_max"], 5)
        self.assertEqual(c["final_limit"], 20)

    def test_target_50_yields_150_8_dash_10_70(self):
        """target_new=50 → 150/8-10/70。"""
        c = rfp.resolve_capacity(50, None)
        self.assertEqual(c["max_candidates"], 150)
        self.assertEqual(c["per_batch_min"], 8)
        self.assertEqual(c["per_batch_max"], 10)
        self.assertEqual(c["final_limit"], 70)

    def test_target_5_buffer_floor_20_yields_80_8_dash_10_25(self):
        """target_new=5 → buffer 不低于 20 → 80/8-10/25。"""
        c = rfp.resolve_capacity(5, None)
        self.assertEqual(c["max_candidates"], 80,
                         "target_new=5: max(80, 5*3)=80")
        self.assertEqual(c["final_limit"], 25,
                         "5 + max(20, ceil(5*0.4)) = 5 + 20 = 25")

    def test_target_100_buffer_40_yields_300_8_dash_10_140(self):
        """target_new=100 → buffer=40 → 300/8-10/140。"""
        c = rfp.resolve_capacity(100, None)
        self.assertEqual(c["max_candidates"], 300,
                         "target_new=100: max(80, 100*3)=300")
        self.assertEqual(c["final_limit"], 140,
                         "100 + max(20, ceil(100*0.4)) = 100 + 40 = 140")

    def test_explicit_max_candidates_overrides_target(self):
        """显式 --max-candidates 100，target_new=50 → max_candidates=100 优先。"""
        c = rfp.resolve_capacity(50, 100)
        self.assertEqual(c["max_candidates"], 100)
        self.assertEqual(c["per_batch_min"], 8)
        self.assertEqual(c["final_limit"], 70)

    def test_explicit_max_candidates_overrides_normal(self):
        """显式 --max-candidates 40，普通模式 → max_candidates=40。"""
        c = rfp.resolve_capacity(None, 40)
        self.assertEqual(c["max_candidates"], 40)
        self.assertEqual(c["per_batch_min"], 3)
        self.assertEqual(c["final_limit"], 20)


# ═══════════════════════════════════════════════════════════════
# B: CLI 组合校验
# ═══════════════════════════════════════════════════════════════

class TestCLIValidation(unittest.TestCase):
    """CLI 组合校验 — 在搜索前拒绝非法参数组合。"""

    def _run_main(self, argv):
        """Run rfp.main() with given argv, return exit code."""
        with mock.patch.object(sys, "argv", ["run_full_pipeline.py"] + argv):
            try:
                return rfp.main()
            except SystemExit as e:
                return e.code

    def test_search_only_with_target_rejected(self):
        """--search-only + --target-new → 退出码 1（搜索前拒绝）。"""
        # 不需要 mock 搜索，因为校验在搜索之前
        with mock.patch.object(sys, "argv", [
            "run_full_pipeline.py", "--search-only", "--target-new", "5",
        ]):
            with mock.patch("builtins.print"):
                exit_code = rfp.main()
        self.assertEqual(exit_code, 1,
                         "--search-only 与 --target-new 不可同时使用")

    def test_strict_target_without_target_rejected(self):
        """--strict-target 无 --target-new → 退出码 1（搜索前拒绝）。"""
        with mock.patch.object(sys, "argv", [
            "run_full_pipeline.py", "--strict-target",
        ]):
            with mock.patch("builtins.print"):
                exit_code = rfp.main()
        self.assertEqual(exit_code, 1,
                         "--strict-target 需要 --target-new")

    def _run_and_assert_no_search(self, argv, desc):
        """Run main() with given argv, assert exit code 1 and run_all_searches NOT called."""
        with mock.patch.object(sys, "argv", ["run_full_pipeline.py"] + argv):
            with mock.patch("builtins.print"):
                with mock.patch.object(rfp, "run_all_searches") as mock_search:
                    exit_code = rfp.main()
        self.assertEqual(exit_code, 1,
                         f"{desc} → 应在搜索前返回 1")
        mock_search.assert_not_called()

    def test_target_new_zero_rejected_before_search(self):
        """--target-new 0 → 退出码 1，不调用 run_all_searches。"""
        self._run_and_assert_no_search(
            ["--target-new", "0"],
            "--target-new 0",
        )

    def test_target_new_negative_rejected_before_search(self):
        """--target-new -1 → 退出码 1，不调用 run_all_searches。"""
        self._run_and_assert_no_search(
            ["--target-new", "-1"],
            "--target-new -1",
        )

    def test_max_candidates_zero_rejected_before_search(self):
        """--max-candidates 0 → 退出码 1，不调用 run_all_searches。"""
        self._run_and_assert_no_search(
            ["--max-candidates", "0"],
            "--max-candidates 0",
        )

    def test_batch_size_zero_rejected_before_search(self):
        """--batch-size 0 → 退出码 1，不调用 run_all_searches。"""
        self._run_and_assert_no_search(
            ["--batch-size", "0"],
            "--batch-size 0",
        )


# ═══════════════════════════════════════════════════════════════
# C0: prefilter_candidates 接线测试
# ═══════════════════════════════════════════════════════════════

class TestPrefilterWiring(unittest.TestCase):
    """验证 main() 把 capacity 透传到 prefilter_candidates 的第二个参数。"""

    def setUp(self):
        self.tmpdir_obj = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmpdir_obj.name)
        (self.tmpdir / "outputs").mkdir()
        (self.tmpdir / "data").mkdir()

    def tearDown(self):
        self.tmpdir_obj.cleanup()

    def _run_and_capture_prefilter_call(self, argv):
        """Run main() and return the (args, kwargs) of prefilter_candidates call."""
        search_results = [
            {"title": f"候选{i}", "url": f"http://a.com/{i}",
             "snippet": "摘要", "_event_date": "2026-07-05",
             "_date_confidence": "high", "_date_suspicious": False,
             "_source_tier": 1, "_source_type": "news",
             "_topic": "AI", "_content_type": "event",
             "_is_repost_platform": False, "_freshness_signals": True}
            for i in range(5)
        ]

        captured_call = {}

        with mock.patch.object(sys, "argv", ["run_full_pipeline.py"] + argv):
            with mock.patch.object(rfp, "OUTPUT_DIR", self.tmpdir / "outputs"):
                with mock.patch.object(rfp, "DATA_DIR", self.tmpdir / "data"):
                    with mock.patch.object(rfp, "DEEPSEEK_KEY", "test-key", create=True):
                        with mock.patch.object(rfp, "run_all_searches",
                                               return_value={
                                                   "raw_results": search_results,
                                                   "total_raw_results": len(search_results),
                                                   "rounds_summary": [],
                                               }):
                            with mock.patch.object(rfp, "prefilter_candidates",
                                                   return_value=search_results) as mock_pf:
                                with mock.patch.object(rfp, "evaluate_candidates") as mock_eval:
                                    mock_eval.return_value = {
                                        "topics": [_make_topic("topic1")],
                                        "final_selected": 1,
                                    }
                                    with mock.patch.object(rfp, "_save_to_database") as mock_save:
                                        mock_save.return_value = _make_save_stats()
                                        with mock.patch("builtins.print"):
                                            rfp.main()

        captured_call["args"] = mock_pf.call_args[0] if mock_pf.call_args else ()
        captured_call["kwargs"] = mock_pf.call_args.kwargs if mock_pf.call_args else {}
        return captured_call

    def test_normal_default_passes_80_to_prefilter(self):
        """普通默认模式 → prefilter_candidates 收到 max_candidates=80。"""
        cap = self._run_and_capture_prefilter_call([])
        # prefilter_candidates(raw_results, capacity["max_candidates"]) — positional
        self.assertEqual(cap["args"][1], 80,
                         "普通模式 capacity.max_candidates=80 应作为第二位置参数传入 prefilter_candidates")

    def test_target_50_passes_150_to_prefilter(self):
        """--target-new 50 → prefilter_candidates 收到 max_candidates=150。"""
        cap = self._run_and_capture_prefilter_call(["--target-new", "50"])
        self.assertEqual(cap["args"][1], 150,
                         "target_new=50 → max(80, 50*3)=150 应作为第二位置参数传入 prefilter_candidates")

    def test_target_50_with_explicit_max_100_passes_100_to_prefilter(self):
        """--target-new 50 --max-candidates 100 → prefilter_candidates 收到 100。"""
        cap = self._run_and_capture_prefilter_call(
            ["--target-new", "50", "--max-candidates", "100"])
        self.assertEqual(cap["args"][1], 100,
                         "显式 max_candidates=100 覆盖 target 模式，应作为第二位置参数传入 prefilter_candidates")


# ═══════════════════════════════════════════════════════════════
# C: main() 接线测试
# ═══════════════════════════════════════════════════════════════

class TestMainCapacityWiring(unittest.TestCase):
    """验证 main() 把 capacity 和 target_new 透传到各组件。"""

    def setUp(self):
        self.tmpdir_obj = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmpdir_obj.name)
        (self.tmpdir / "outputs").mkdir()
        (self.tmpdir / "data").mkdir()

    def tearDown(self):
        self.tmpdir_obj.cleanup()

    def _run_with_mocks(self, argv, *, eval_topics=None, save_stats=None,
                        search_results=None):
        """Run main() with mocked dependencies, return captured call info.

        Returns: dict with keys:
          prefilter_kwargs, evaluate_kwargs, save_kwargs,
          exit_code, eval_jsons
        """
        eval_topics = eval_topics or [_make_topic("topic1")]
        save_stats = save_stats or _make_save_stats()
        search_results = search_results or [
            {"title": "候选1", "url": "http://a.com/1",
             "snippet": "摘要", "_event_date": "2026-07-05",
             "_date_confidence": "high", "_date_suspicious": False,
             "_source_tier": 1, "_source_type": "news",
             "_topic": "AI", "_content_type": "event",
             "_is_repost_platform": False, "_freshness_signals": True},
        ]

        captured = {}

        with mock.patch.object(sys, "argv", ["run_full_pipeline.py"] + argv):
            with mock.patch.object(rfp, "OUTPUT_DIR", self.tmpdir / "outputs"):
                with mock.patch.object(rfp, "DATA_DIR", self.tmpdir / "data"):
                    with mock.patch.object(rfp, "DEEPSEEK_KEY", "test-key", create=True):
                        with mock.patch.object(rfp, "run_all_searches",
                                               return_value={
                                                   "raw_results": search_results,
                                                   "total_raw_results": len(search_results),
                                                   "rounds_summary": [],
                                               }):
                            with mock.patch.object(rfp, "evaluate_candidates") as mock_eval:
                                mock_eval.return_value = {
                                    "topics": eval_topics,
                                    "final_selected": len(eval_topics),
                                }

                                with mock.patch.object(rfp, "_save_to_database") as mock_save:
                                    mock_save.return_value = save_stats

                                    with mock.patch("builtins.print"):
                                        exit_code = rfp.main()

        captured["exit_code"] = exit_code
        captured["evaluate_kwargs"] = mock_eval.call_args.kwargs if mock_eval.call_args else {}
        captured["save_kwargs"] = mock_save.call_args.kwargs if mock_save.call_args else {}
        captured["eval_jsons"] = list(
            (self.tmpdir / "outputs").glob("eval_result_*.json")
        )
        return captured

    def test_capacity_passed_to_evaluate_with_target_50(self):
        """--target-new 50 → evaluate_candidates 收到 8-10 和 final_limit=70。"""
        cap = self._run_with_mocks(["--target-new", "50"])
        kwargs = cap["evaluate_kwargs"]
        self.assertEqual(kwargs.get("per_batch_min"), 8)
        self.assertEqual(kwargs.get("per_batch_max"), 10)
        self.assertEqual(kwargs.get("final_limit"), 70)

    def test_capacity_passed_to_evaluate_without_target(self):
        """无 --target-new → evaluate_candidates 收到默认 3-5/20。"""
        cap = self._run_with_mocks([])
        kwargs = cap["evaluate_kwargs"]
        self.assertEqual(kwargs.get("per_batch_min"), 3)
        self.assertEqual(kwargs.get("per_batch_max"), 5)
        self.assertEqual(kwargs.get("final_limit"), 20)

    def test_target_new_passed_to_save_to_database(self):
        """--target-new 5 → _save_to_database 收到 target_new=5。"""
        cap = self._run_with_mocks(["--target-new", "5"])
        self.assertEqual(cap["save_kwargs"].get("target_new"), 5)

    def test_no_target_new_passes_none_to_save(self):
        """无 --target-new → _save_to_database 收到 target_new=None。"""
        cap = self._run_with_mocks([])
        self.assertIsNone(cap["save_kwargs"].get("target_new"))

    def test_eval_only_also_passes_capacity_and_target(self):
        """--eval-only --target-new 5 → 同样透传 capacity 和 target_new。"""
        # 先创建搜索文件供 eval-only 加载
        search_file = self.tmpdir / "data" / f"search_raw_{_TODAY}.json"
        search_file.write_text(json.dumps({
            "raw_results": [
                {"title": "c1", "url": "http://a.com/1",
                 "snippet": "s", "_event_date": "2026-07-05",
                 "_date_confidence": "high", "_date_suspicious": False,
                 "_source_tier": 1, "_source_type": "news",
                 "_topic": "AI", "_content_type": "event",
                 "_is_repost_platform": False, "_freshness_signals": True},
            ],
            "total_raw_results": 1,
        }, ensure_ascii=False))

        cap = self._run_with_mocks(["--eval-only", "--target-new", "5"])
        kwargs = cap["evaluate_kwargs"]
        self.assertEqual(kwargs.get("per_batch_min"), 8,
                         "eval-only 也应使用 target 容量")
        self.assertEqual(cap["save_kwargs"].get("target_new"), 5,
                         "eval-only 也应透传 target_new")


# ═══════════════════════════════════════════════════════════════
# D: 退出码测试
# ═══════════════════════════════════════════════════════════════

class TestMainExitCodes(unittest.TestCase):
    """验证不同场景下 main() 的退出码。"""

    def setUp(self):
        self.tmpdir_obj = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmpdir_obj.name)
        (self.tmpdir / "outputs").mkdir()
        (self.tmpdir / "data").mkdir()

    def tearDown(self):
        self.tmpdir_obj.cleanup()

    def _run_main_scenario(self, argv, *, eval_topics=None, save_stats=None,
                           search_results=None, eval_only=False):
        """Run main() with fully mocked pipeline. Returns exit_code."""
        eval_topics = eval_topics if eval_topics is not None else [_make_topic("topic1")]
        save_stats = save_stats or _make_save_stats()
        search_results = search_results or [
            {"title": "候选1", "url": "http://a.com/1",
             "snippet": "摘要", "_event_date": "2026-07-05",
             "_date_confidence": "high", "_date_suspicious": False,
             "_source_tier": 1, "_source_type": "news",
             "_topic": "AI", "_content_type": "event",
             "_is_repost_platform": False, "_freshness_signals": True},
        ]

        # Mock prefilter candidates
        mock_candidates = [
            {"title": f"_pf_candidate_{i}", "url": f"http://pf.com/{i}",
             "snippet": "s", "_event_date": "2026-07-05",
             "_date_confidence": "from_api", "_date_suspicious": False,
             "_source_tier": 1, "_source_type": "news",
             "_topic": "AI", "_content_type": "event",
             "_is_repost_platform": False, "_freshness_signals": True}
            for i in range(5)
        ]

        if eval_only:
            search_file = self.tmpdir / "data" / f"search_raw_{_TODAY}.json"
            search_file.write_text(json.dumps({
                "raw_results": search_results,
                "total_raw_results": len(search_results),
            }, ensure_ascii=False), encoding="utf-8")

        with mock.patch.object(sys, "argv", ["run_full_pipeline.py"] + argv):
            with mock.patch.object(rfp, "OUTPUT_DIR", self.tmpdir / "outputs"):
                with mock.patch.object(rfp, "DATA_DIR", self.tmpdir / "data"):
                    with mock.patch.object(rfp, "DEEPSEEK_KEY", "test-key", create=True):
                        with mock.patch.object(rfp, "run_all_searches",
                                               return_value={
                                                   "raw_results": search_results,
                                                   "total_raw_results": len(search_results),
                                                   "rounds_summary": [],
                                               }):
                            with mock.patch.object(rfp, "prefilter_candidates",
                                                   return_value=mock_candidates):
                                with mock.patch.object(rfp, "DeepSeekClient") as mock_ds_cls:
                                    mock_ds_cls.return_value = mock.MagicMock()
                                    with mock.patch.object(rfp, "evaluate_candidates") as mock_eval:
                                        mock_eval.return_value = {
                                            "topics": eval_topics,
                                            "final_selected": len(eval_topics),
                                        }
                                        with mock.patch.object(rfp, "_save_to_database") as mock_save:
                                            mock_save.return_value = save_stats
                                            with mock.patch("builtins.print"):
                                                return rfp.main()

    def test_target_reached_exit_0(self):
        """--target-new 3, inserted=3 → 退出码 0。"""
        exit_code = self._run_main_scenario(
            ["--target-new", "3"],
            save_stats=_make_save_stats(
                target_new=3, target_reached=True, inserted=3,
                input_total=3, processed=3,
            ),
        )
        self.assertEqual(exit_code, 0)

    def test_default_shortfall_exit_0(self):
        """--target-new 5, inserted=2 → 默认退出码 0。"""
        exit_code = self._run_main_scenario(
            ["--target-new", "5"],
            save_stats=_make_save_stats(
                target_new=5, target_reached=False, inserted=2,
                input_total=2, processed=2, remaining_unprocessed=0,
            ),
        )
        self.assertEqual(exit_code, 0,
                         "默认 shortfall 不改变退出码")

    def test_strict_shortfall_exit_2(self):
        """--target-new 5 --strict-target, inserted=2 → 退出码 2。"""
        exit_code = self._run_main_scenario(
            ["--target-new", "5", "--strict-target"],
            save_stats=_make_save_stats(
                target_new=5, target_reached=False, inserted=2,
                input_total=2, processed=2, remaining_unprocessed=0,
            ),
        )
        self.assertEqual(exit_code, 2,
                         "--strict-target + shortfall → 退出码 2")

    def test_strict_target_reached_exit_0(self):
        """--target-new 3 --strict-target, inserted=3 → 退出码 0（达标）。"""
        exit_code = self._run_main_scenario(
            ["--target-new", "3", "--strict-target"],
            save_stats=_make_save_stats(
                target_new=3, target_reached=True, inserted=3,
                input_total=3, processed=3,
            ),
        )
        self.assertEqual(exit_code, 0)

    def test_full_mode_topics_zero_exit_1(self):
        """完整模式 LLM 返回 0 条选题 → 退出码 1（技术失败）。"""
        exit_code = self._run_main_scenario(
            ["--target-new", "5"],
            eval_topics=[],
        )
        self.assertEqual(exit_code, 1,
                         "topics=0 必须返回 1，不得降级为 partial")

    def test_eval_only_topics_zero_exit_1(self):
        """eval-only LLM 返回 0 条选题 → 退出码 1。"""
        exit_code = self._run_main_scenario(
            ["--eval-only", "--target-new", "5"],
            eval_topics=[],
            eval_only=True,
        )
        self.assertEqual(exit_code, 1,
                         "eval-only topics=0 也为技术失败")


# ═══════════════════════════════════════════════════════════════
# E: 审计持久化
# ═══════════════════════════════════════════════════════════════

class TestAuditPersistence(unittest.TestCase):
    """验证 eval JSON 文件内容及命名。"""

    def setUp(self):
        self.tmpdir_obj = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmpdir_obj.name)
        (self.tmpdir / "outputs").mkdir()
        (self.tmpdir / "data").mkdir()

    def tearDown(self):
        self.tmpdir_obj.cleanup()

    def _run_and_get_eval(self, argv, *, eval_topics=None, save_stats=None,
                          shift="morning"):
        """Run main() and return the parsed eval JSON content."""
        eval_topics = eval_topics or [_make_topic("topic1")]
        save_stats = save_stats or _make_save_stats(
            target_new=5, target_reached=True, inserted=5,
            input_total=5, processed=5,
        )
        search_results = [
            {"title": "候选1", "url": "http://a.com/1",
             "snippet": "摘要", "_event_date": "2026-07-05",
             "_date_confidence": "high", "_date_suspicious": False,
             "_source_tier": 1, "_source_type": "news",
             "_topic": "AI", "_content_type": "event",
             "_is_repost_platform": False, "_freshness_signals": True},
        ]

        full_argv = argv + (["--shift", shift] if shift != "morning" else [])

        with mock.patch.object(sys, "argv", ["run_full_pipeline.py"] + full_argv):
            with mock.patch.object(rfp, "OUTPUT_DIR", self.tmpdir / "outputs"):
                with mock.patch.object(rfp, "DATA_DIR", self.tmpdir / "data"):
                    with mock.patch.object(rfp, "DEEPSEEK_KEY", "test-key", create=True):
                        with mock.patch.object(rfp, "run_all_searches",
                                               return_value={
                                                   "raw_results": search_results,
                                                   "total_raw_results": len(search_results),
                                                   "rounds_summary": [],
                                               }):
                            with mock.patch.object(rfp, "evaluate_candidates") as mock_eval:
                                mock_eval.return_value = {
                                    "topics": eval_topics,
                                    "final_selected": len(eval_topics),
                                }
                                with mock.patch.object(rfp, "_save_to_database") as mock_save:
                                    mock_save.return_value = save_stats
                                    with mock.patch("builtins.print"):
                                        rfp.main()

        eval_jsons = list((self.tmpdir / "outputs").glob("eval_result_*.json"))
        self.assertTrue(eval_jsons, "应至少写出一个 eval JSON")
        return json.loads(eval_jsons[0].read_text(encoding="utf-8")), eval_jsons[0].name

    def test_eval_json_contains_capacity_profile_and_save_stats(self):
        """eval JSON 须包含 capacity_profile 和 save_stats 字段。"""
        content, _ = self._run_and_get_eval(["--target-new", "5"])
        self.assertIn("capacity_profile", content,
                      "eval JSON 须有 capacity_profile")
        self.assertIn("save_stats", content,
                      "eval JSON 须有 save_stats")
        self.assertEqual(content["capacity_profile"]["max_candidates"], 80)
        # Note: max(80, 5*3) = 80
        self.assertEqual(content["capacity_profile"]["per_batch_min"], 8)
        self.assertEqual(content["capacity_profile"]["final_limit"], 25)
        self.assertIsNotNone(content["save_stats"])

    def test_eval_json_contains_audit_fields(self):
        """eval JSON 须包含 run_status / target / inserted / shortfall / strict_target。"""
        content, _ = self._run_and_get_eval(
            ["--target-new", "5"],
            save_stats=_make_save_stats(
                target_new=5, target_reached=True, inserted=5,
                input_total=5, processed=5,
            ),
        )
        self.assertEqual(content.get("run_status"), "success")
        self.assertEqual(content.get("target"), 5)
        self.assertEqual(content.get("inserted"), 5)
        self.assertEqual(content.get("shortfall"), 0)
        self.assertFalse(content.get("strict_target"))

    def test_morning_filename_no_evening_suffix(self):
        """早班 (default) → eval_result_YYYY-MM-DD.json。"""
        _, fname = self._run_and_get_eval(["--target-new", "5"])
        self.assertEqual(fname, f"eval_result_{_TODAY}.json",
                         "早班文件名不应含 _evening 后缀")

    def test_evening_filename_has_suffix(self):
        """晚班 → eval_result_YYYY-MM-DD_evening.json。"""
        _, fname = self._run_and_get_eval(
            ["--target-new", "5"], shift="evening",
        )
        self.assertEqual(fname, f"eval_result_{_TODAY}_evening.json",
                         "晚班文件名应含 _evening 后缀")

    def test_eval_only_also_writes_audit_json(self):
        """eval-only 也应写出完整的审计 JSON。"""
        # 准备搜索文件
        search_file = self.tmpdir / "data" / f"search_raw_{_TODAY}.json"
        search_file.write_text(json.dumps({
            "raw_results": [
                {"title": "c1", "url": "http://a.com/1",
                 "snippet": "s", "_event_date": "2026-07-05",
                 "_date_confidence": "high", "_date_suspicious": False,
                 "_source_tier": 1, "_source_type": "news",
                 "_topic": "AI", "_content_type": "event",
                 "_is_repost_platform": False, "_freshness_signals": True},
            ],
            "total_raw_results": 1,
        }, ensure_ascii=False))

        content, _ = self._run_and_get_eval(["--eval-only", "--target-new", "3"])
        self.assertIn("capacity_profile", content)
        self.assertIn("save_stats", content)
        self.assertEqual(content.get("run_status"), "success")


# ═══════════════════════════════════════════════════════════════
# F: 审计字段 via _inject_audit_fields 纯逻辑
# ═══════════════════════════════════════════════════════════════

class TestInjectAuditFields(unittest.TestCase):
    """_inject_audit_fields() 纯逻辑 — 无 mock。"""

    def test_target_reached_yields_success(self):
        """target_new=3, inserted=3 → run_status='success'。"""
        er = {}
        stats = _make_save_stats(
            target_new=3, target_reached=True, inserted=3,
        )
        status = rfp._inject_audit_fields(er, stats, False)
        self.assertEqual(status, "success")
        self.assertEqual(er["shortfall"], 0)

    def test_target_shortfall_yields_partial(self):
        """target_new=5, inserted=2 → run_status='partial'。"""
        er = {}
        stats = _make_save_stats(
            target_new=5, target_reached=False, inserted=2,
        )
        status = rfp._inject_audit_fields(er, stats, True)
        self.assertEqual(status, "partial")
        self.assertEqual(er["shortfall"], 3)
        self.assertTrue(er["strict_target"])

    def test_no_target_yields_success_with_none_shortfall(self):
        """target_new=None → run_status='success', shortfall=None。"""
        er = {}
        stats = _make_save_stats()
        status = rfp._inject_audit_fields(er, stats, False)
        self.assertEqual(status, "success")
        self.assertIsNone(er["shortfall"])
        self.assertIsNone(er["target"])


# ═══════════════════════════════════════════════════════════════
# G: render_report 输出语义测试
# ═══════════════════════════════════════════════════════════════

class TestReportOutput(unittest.TestCase):
    """验证 render_report() 输出的语义准确性 — 纯数据，无 mock。"""

    def _make_mock_topics(self, count: int) -> list[dict]:
        """Generate `count` mock topic dicts with minimal but valid fields."""
        topics = []
        for i in range(count):
            # Alternate between S and A level
            level = "S" if i % 3 == 0 else "A"
            topics.append({
                "title": f"测试选题{i+1}",
                "source_url": f"http://example.com/topic{i+1}",
                "heat_score": 90 - (i % 20),
                "level": level,
                "category": "国家政策" if i % 2 == 0 else "行业动态",
                "summary": f"这是测试选题{i+1}的摘要。",
                "keywords": [f"关键词{i+1}"],
                "event_date": "2026-07-09",
                "source": "测试来源",
                "topic_reason": "测试理由",
                "angles": [],
                "pain_point": "获客难" if i % 3 == 0 else "效果归因",
            })
        return topics

    def _make_search_data(self, raw_count: int = 200, deduped_count: int = 150) -> dict:
        """Minimal valid search_data dict."""
        return {
            "total_raw_results": raw_count,
            "total_deduped": deduped_count,
            "rounds_summary": [],
        }

    def test_report_with_save_stats_shows_accurate_summary(self):
        """report 包含准确的入库摘要数字，不包含误导性的'已写入数据库'。"""
        topics = self._make_mock_topics(70)
        search_data = self._make_search_data()

        eval_result = {
            "today": "2026-07-09",
            "topics": topics,
            "final_selected": 70,
            "categories_covered": ["国家政策", "行业动态"],
            "save_stats": {
                "input_total": 70,
                "processed": 60,
                "remaining_unprocessed": 10,
                "target_new": 50,
                "target_reached": True,
                "inserted": 50,
                "merged": 5,
                "skipped": 3,
                "rejected": 2,
                "warned": 0,
                "untrusted": 0,
            },
            "run_status": "success",
        }

        report = rfp.render_report(eval_result, search_data, "morning")

        # ── 不应包含误导性措辞 ──
        self.assertNotIn("已写入数据库", report,
                         "report 不应声称所有 topics 都已入库")

        # ── 应使用"评估候选池"而非"采集" ──
        self.assertIn("早班评估候选池", report,
                      "应使用'评估候选池'而非'采集'")
        self.assertIn("早班评估候选池（70条）", report,
                      "应标注评估池总数")

        # ── 入库执行摘要应存在且数字准确 ──
        self.assertIn("## 三、入库执行摘要", report,
                      "应有入库执行摘要章节")
        self.assertIn("评估池 | 70", report)
        self.assertIn("实际处理 | 60", report)
        self.assertIn("新增 | 50", report)
        self.assertIn("合并 | 5", report)
        self.assertIn("跳过 | 3", report)
        self.assertIn("拒绝 | 2", report)
        self.assertIn("未处理备用 | 10", report)
        self.assertIn("目标 | 50", report)
        self.assertIn("✅ 达标", report)

        # ── 底部 footer 语义准确 ──
        self.assertIn("已入库", report,
                      "有 save_stats 且 success 时 footer 应显示'已入库'")

    def test_report_without_save_stats_shows_not_executed(self):
        """没有 save_stats 时报告不应声称已入库。"""
        topics = self._make_mock_topics(5)
        search_data = self._make_search_data()
        eval_result = {
            "today": "2026-07-09",
            "topics": topics,
            "final_selected": 5,
            "categories_covered": ["国家政策"],
            # 故意不包含 save_stats
        }

        report = rfp.render_report(eval_result, search_data, "morning")

        # ── 不应包含已入库声明 ──
        self.assertNotIn("已写入数据库", report)
        self.assertNotIn("已入库", report)
        self.assertIn("尚未执行入库", report,
                      "缺少 save_stats 时应显示'尚未执行入库'")

        # ── 不应出现入库摘要章节 ──
        self.assertNotIn("## 三、入库执行摘要", report,
                         "无 save_stats 时不应生成入库摘要")

    def test_report_with_partial_status_shows_partial(self):
        """run_status=partial 时 footer 应显示'部分入库'。"""
        topics = self._make_mock_topics(10)
        search_data = self._make_search_data()
        eval_result = {
            "today": "2026-07-09",
            "topics": topics,
            "final_selected": 10,
            "categories_covered": ["国家政策"],
            "save_stats": {
                "input_total": 10, "processed": 10,
                "remaining_unprocessed": 0,
                "target_new": 10, "target_reached": False,
                "inserted": 5, "merged": 2, "skipped": 1,
                "rejected": 2, "warned": 0, "untrusted": 0,
            },
            "run_status": "partial",
        }

        report = rfp.render_report(eval_result, search_data, "evening")

        self.assertIn("晚班评估候选池", report)
        self.assertIn("⚠️ 部分达标", report)
        self.assertIn("部分入库", report,
                      "partial 状态 footer 应显示'部分入库'")
        self.assertNotIn("已写入数据库", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
