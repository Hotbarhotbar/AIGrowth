#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""System B 评估容量参数化测试 — 验证 per_batch_min/max、final_limit、尾批边界收缩。

测试范围：
  - _evaluate_single_batch() prompt 参数化 + 尾批边界收缩
  - _merge_batch_results() final_limit 截断
  - evaluate_candidates() 参数透传、单批次路径修复、多批尾批收缩
  - evaluate_candidates() 参数校验

所有测试无真实 API 调用，无数据库写入。
"""

import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent  # 1content-ops-system/
sys.path.insert(0, str(ROOT.parent / "scripts"))  # repo-root/scripts/
sys.path.insert(0, str(ROOT / "scripts"))  # 1content-ops-system/scripts/

import run_full_pipeline as rfp
import save_topics as st

# ── 相对基准日期（防止 date.today() 漂移导致严重超龄 reject）──
# 市场热点 max_age=3d。用 2 天前的日期，保证 age_days=2 < 3（永不过龄）。
# 国家政策 max_age=30d，更不受影响。
# 不再使用硬编码的 2026-07-05，避免运行日>7天触发 severe-reject（age>max_age*2）。
_D2 = (dt.date.today() - dt.timedelta(days=2)).isoformat()
_D1 = (dt.date.today() - dt.timedelta(days=1)).isoformat()
_D0 = dt.date.today().isoformat()


# ═══════════════════════════════════════════════════════════════
# 测试辅助函数
# ═══════════════════════════════════════════════════════════════

def _make_candidate(title, url="", snippet=""):
    """构造一个最小候选 dict，包含 _build_candidates_text 需要的全部字段。"""
    return {
        "title": title,
        "url": url or f"http://example.com/{title}",
        "snippet": snippet or f"这是 {title} 的摘要。",
        "_event_date": _D2,
        "_date_confidence": "from_api",
        "_date_suspicious": False,
        "_source_tier": 1,
        "_source_type": "news",
        "_topic": "AI",
        "_content_type": "event",
        "_is_repost_platform": False,
        "_freshness_signals": True,
    }


def _make_topic(title, source_url="", heat_score=80, level="A"):
    """构造一个最小 topic dict，模拟 LLM 返回的选题。"""
    if not source_url:
        source_url = f"http://example.com/{title}"
    return {
        "title": title,
        "source_url": source_url,
        "heat_score": heat_score,
        "level": level,
        "category": "市场热点",
        "summary": f"这是关于{title}的一篇内容足够长的测试摘要用于确保通过质量门禁检查。",
        "keywords": [title, "AI"],
        "event_date": _D2,
        "source": "示例来源",
        "topic_reason": "热门话题",
        "angles": ["角度1"],
        "score_detail": {"virality": 20, "timeliness": 25, "topic_heat": 15,
                         "industry_impact": 15, "commercial_value": 10,
                         "big_tech_relevance": 10, "actionability": 3, "exclusivity": 2},
    }


def _make_mock_client(response_topics=None, capture_list=None):
    """构造 mock DeepSeekClient，chat() 返回 JSON 字符串并可选捕获 messages。

    Args:
        response_topics: 模拟 LLM 返回的 topics 列表
        capture_list: 传入一个 list，每次 chat() 调用会 append messages

    Returns:
        mock.MagicMock with chat side_effect
    """
    if response_topics is None:
        response_topics = []

    def fake_chat(messages, max_tokens=16384):
        if capture_list is not None:
            capture_list.append(messages)
        return json.dumps({"topics": response_topics}, ensure_ascii=False)

    client = mock.MagicMock()
    client.chat = fake_chat
    return client


# ═══════════════════════════════════════════════════════════════
# 测试类 A: _evaluate_single_batch prompt 参数化
# ═══════════════════════════════════════════════════════════════

class TestEvaluateSingleBatchPrompt(unittest.TestCase):
    """验证 _evaluate_single_batch() 的 prompt 使用了参数化的 per_batch_min/max。"""

    def _get_user_prompt(self, per_batch_min=3, per_batch_max=5, num_candidates=5):
        """调用 _evaluate_single_batch 并捕获 user prompt 文本。"""
        candidates = [_make_candidate(f"候选选题{i}") for i in range(num_candidates)]
        captured = []

        mock_client = _make_mock_client(
            response_topics=[], capture_list=captured
        )

        with mock.patch.object(rfp, "EVAL_USER_TEMPLATE", ""):
            rfp._evaluate_single_batch(
                mock_client, candidates, _D0,
                per_batch_min=per_batch_min, per_batch_max=per_batch_max,
            )

        # messages 是 [{"role":"system",...}, {"role":"user",...}]
        user_msg = captured[0][1]["content"]
        return user_msg

    def test_default_prompt_contains_3_dash_5(self):
        """默认参数时 prompt 应包含 '3-5'。"""
        prompt = self._get_user_prompt()
        self.assertIn("3-5", prompt, "默认 prompt 应包含 '3-5'")

    def test_custom_8_to_10_prompt_contains_8_dash_10(self):
        """15 个候选、请求 8-10 → prompt 应为 '8-10'（无收缩）。"""
        prompt = self._get_user_prompt(per_batch_min=8, per_batch_max=10,
                                       num_candidates=15)
        self.assertIn("8-10", prompt, "完整 15 候选时 prompt 应包含 '8-10'")

    def test_8_candidates_8_to_10_contracts_to_8_dash_8(self):
        """8 个候选、请求 8-10 → prompt 应收缩为 '8-8'。"""
        prompt = self._get_user_prompt(per_batch_min=8, per_batch_max=10,
                                       num_candidates=8)
        self.assertIn("8-8", prompt, "8 候选不足时应收缩为 8-8")
        self.assertNotIn("8-10", prompt, "8 候选不足时不应出现原始 8-10")

    def test_default_3_dash_5_tail_batch_1_contracts_to_1_dash_1(self):
        """默认 3-5、尾批 1 个候选 → prompt 应收缩为 '1-1'。"""
        prompt = self._get_user_prompt(per_batch_min=3, per_batch_max=5,
                                       num_candidates=1)
        self.assertIn("1-1", prompt, "尾批 1 候选时应收缩为 1-1")
        self.assertNotIn("3-5", prompt, "尾批 1 候选时不应出现原始 3-5")

    def test_15_candidates_8_to_10_no_contraction(self):
        """15 个候选、请求 8-10 → prompt 保持 '8-10'（未收缩）。"""
        prompt = self._get_user_prompt(per_batch_min=8, per_batch_max=10,
                                       num_candidates=15)
        self.assertIn("8-10", prompt, "完整 15 候选时 prompt 应为 8-10")
        self.assertNotIn("8-15", prompt, "不应出现请求数外的范围")


# ═══════════════════════════════════════════════════════════════
# 测试类 B: _merge_batch_results final_limit 参数化
# ═══════════════════════════════════════════════════════════════

class TestMergeBatchResultsLimit(unittest.TestCase):
    """验证 _merge_batch_results() 的 final_limit 截断行为。"""

    def test_default_final_limit_caps_at_20(self):
        """25 条互不重复的 topic，默认 final_limit=20 应只保留 20 条。"""
        topics = [
            _make_topic(f"__{i}__", source_url=f"http://u.com/{i}", heat_score=100 - i)
            for i in range(25)
        ]
        result = rfp._merge_batch_results(topics, 25)
        self.assertEqual(len(result["topics"]), 20,
                         "默认 final_limit=20，应只保留 20 条")
        self.assertEqual(result["final_selected"], 20,
                         "final_selected 应为 20")

    def test_final_limit_70_returns_up_to_70(self):
        """100 条 topic，final_limit=70 应返回最多 70 条。"""
        topics = [
            _make_topic(f"__{i}__", source_url=f"http://u.com/{i}", heat_score=100 - i)
            for i in range(100)
        ]
        result = rfp._merge_batch_results(topics, 100, final_limit=70)
        self.assertEqual(len(result["topics"]), 70,
                         "final_limit=70 时应返回 70 条")

    def test_final_selected_matches_actual_topics_length(self):
        """final_selected 必须等于实际返回 topics 数量。"""
        topics = [
            _make_topic(f"__{i}__", source_url=f"http://u.com/{i}", heat_score=100 - i)
            for i in range(15)
        ]
        result = rfp._merge_batch_results(topics, 15)
        self.assertEqual(result["final_selected"], len(result["topics"]),
                         "final_selected 应等于 topics 实际长度")


# ═══════════════════════════════════════════════════════════════
# 测试类 C: evaluate_candidates 参数透传 + 单批次修复
# ═══════════════════════════════════════════════════════════════

class TestEvaluateCandidatesPassthrough(unittest.TestCase):
    """验证 evaluate_candidates() 的参数透传、单批次路径修复、尾批边界收缩。"""

    def _eval_and_capture(self, num_candidates, batch_size=15,
                          per_batch_min=8, per_batch_max=10):
        """Run evaluate_candidates, return captured prompts list."""
        candidates = [_make_candidate(f"候选选题{i}") for i in range(num_candidates)]
        captured = []

        mock_client = _make_mock_client(
            response_topics=[_make_topic("选题1", source_url="http://a.com/1")],
            capture_list=captured,
        )

        with mock.patch.object(rfp, "EVAL_USER_TEMPLATE", ""):
            rfp.evaluate_candidates(
                mock_client, candidates, _D0,
                batch_size=batch_size, max_workers=2,
                per_batch_min=per_batch_min, per_batch_max=per_batch_max,
            )

        return [msg[1]["content"] for msg in captured]

    def test_multi_batch_passes_8_10_through_to_prompt(self):
        """30 候选 → 2 批各 15，请求 8-10 → 每批 prompt 都应包含 '8-10'。"""
        prompts = self._eval_and_capture(30, batch_size=15,
                                         per_batch_min=8, per_batch_max=10)
        self.assertEqual(len(prompts), 2,
                         "30 候选 batch_size=15 应产生 2 批")
        for i, prompt in enumerate(prompts, 1):
            self.assertIn("8-10", prompt,
                          f"批次 {i} prompt 应包含 '8-10'（15 候选无收缩）")

    def test_tail_batch_contracts_17_candidates(self):
        """17 候选、batch_size=15、请求 8-10：
        第一批 15 个 → '8-10'，尾批 2 个 → '2-2'。"""
        prompts = self._eval_and_capture(17, batch_size=15,
                                         per_batch_min=8, per_batch_max=10)
        self.assertEqual(len(prompts), 2,
                         "17 候选 batch_size=15 应产生 2 批")

        # 第一批：完整 15 个候选
        self.assertIn("8-10", prompts[0],
                      "第一批（15 候选）prompt 应包含 '8-10'")
        self.assertNotIn("2-2", prompts[0],
                         "第一批不应出现尾批的 '2-2'")

        # 尾批：仅 2 个候选
        self.assertIn("2-2", prompts[1],
                      "尾批（2 候选）prompt 应收缩为 '2-2'")
        self.assertNotIn("8-10", prompts[1],
                         "尾批不应出现原始 '8-10'")

    def test_single_batch_dedup_and_final_limit_applied(self):
        """单批次路径也应经过 merge/dedup/final_limit 截断。"""
        candidates = [_make_candidate(f"候选选题{i}") for i in range(8)]

        # mock 返回 5 条选题，但 final_limit=2
        response_topics = [
            _make_topic(f"__{i}__", source_url=f"http://u.com/{i}", heat_score=100 - i)
            for i in range(5)
        ]
        mock_client = _make_mock_client(response_topics=response_topics)

        with mock.patch.object(rfp, "EVAL_USER_TEMPLATE", ""):
            result = rfp.evaluate_candidates(
                mock_client, candidates, _D0,
                batch_size=15, final_limit=2,
            )

        self.assertEqual(len(result["topics"]), 2,
                         "单批次路径 final_limit=2 应只保留 2 条")
        self.assertEqual(result["final_selected"], 2,
                         "单批次路径 final_selected 应为 2")

    def test_single_batch_prompt_contracts_8_candidates(self):
        """8 候选（单批次路径）、请求 8-10 → prompt 应为 '8-8' 且结果经 final_limit。"""
        candidates = [_make_candidate(f"候选选题{i}") for i in range(8)]
        captured = []

        response_topics = [
            _make_topic(f"__{i}__", source_url=f"http://u.com/{i}", heat_score=100 - i)
            for i in range(5)
        ]
        mock_client = _make_mock_client(
            response_topics=response_topics, capture_list=captured,
        )

        with mock.patch.object(rfp, "EVAL_USER_TEMPLATE", ""):
            result = rfp.evaluate_candidates(
                mock_client, candidates, _D0,
                batch_size=15, per_batch_min=8, per_batch_max=10,
                final_limit=3,
            )

        # prompt 应收缩为 8-8
        user_prompt = captured[0][1]["content"]
        self.assertIn("8-8", user_prompt,
                      "8 候选不足时单批次 prompt 应收缩为 8-8")
        self.assertNotIn("8-10", user_prompt,
                         "8 候选不足时不应出现原始 8-10")

        # 也应执行 final_limit
        self.assertEqual(len(result["topics"]), 3,
                         "单批次路径 final_limit=3 应只保留 3 条")
        self.assertEqual(result["final_selected"], 3,
                         "单批次路径 final_selected 应为 3")


# ═══════════════════════════════════════════════════════════════
# 测试类 D: evaluate_candidates 参数校验
# ═══════════════════════════════════════════════════════════════

class TestEvaluateCandidatesValidation(unittest.TestCase):
    """验证 evaluate_candidates() 对非法参数的 ValueError 拒绝。"""

    def setUp(self):
        """构造一个最小合法候选用于触发校验路径。"""
        self.candidate = _make_candidate("测试候选")
        self.client = mock.MagicMock()
        self.today = _D0

    def test_batch_size_zero_raises_valueerror(self):
        """batch_size=0 应抛出 ValueError。"""
        with self.assertRaises(ValueError) as ctx:
            rfp.evaluate_candidates(
                self.client, [self.candidate], self.today,
                batch_size=0,
            )
        self.assertIn("batch_size", str(ctx.exception))

    def test_max_workers_zero_raises_valueerror(self):
        """max_workers=0 应抛出 ValueError。"""
        with self.assertRaises(ValueError) as ctx:
            rfp.evaluate_candidates(
                self.client, [self.candidate], self.today,
                max_workers=0,
            )
        self.assertIn("max_workers", str(ctx.exception))

    def test_per_batch_min_zero_raises_valueerror(self):
        """per_batch_min=0 应抛出 ValueError。"""
        with self.assertRaises(ValueError) as ctx:
            rfp.evaluate_candidates(
                self.client, [self.candidate], self.today,
                per_batch_min=0,
            )
        self.assertIn("per_batch_min", str(ctx.exception))

    def test_per_batch_max_less_than_min_raises_valueerror(self):
        """per_batch_max < per_batch_min 应抛出 ValueError。"""
        with self.assertRaises(ValueError) as ctx:
            rfp.evaluate_candidates(
                self.client, [self.candidate], self.today,
                per_batch_min=5, per_batch_max=2,
            )
        self.assertIn("per_batch_max", str(ctx.exception))

    def test_final_limit_zero_raises_valueerror(self):
        """final_limit=0 应抛出 ValueError。"""
        with self.assertRaises(ValueError) as ctx:
            rfp.evaluate_candidates(
                self.client, [self.candidate], self.today,
                final_limit=0,
            )
        self.assertIn("final_limit", str(ctx.exception))


# ═══════════════════════════════════════════════════════════════
# 测试类 E: save_topics target_new 提前停止
# ═══════════════════════════════════════════════════════════════

# 最小 schema（与 save_topics 的 ensure_dedup_schema 兼容）
_TARGET_NEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS hot_topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT,
    source TEXT,
    source_url TEXT,
    heat_score REAL,
    score_detail TEXT,
    topic_reason TEXT,
    angles TEXT,
    keywords TEXT,
    category TEXT,
    published_at TEXT,
    summary TEXT,
    level TEXT,
    pain_point TEXT,
    fetched_at TEXT,
    event_key TEXT,
    event_subject TEXT,
    event_object TEXT,
    event_action TEXT,
    event_delta TEXT,
    event_stage TEXT,
    canonical_title TEXT,
    dedup_confidence REAL,
    dedup_reason TEXT,
    supporting_sources TEXT,
    search_date TEXT
);
"""


def _make_tmp_db():
    """创建临时 SQLite 数据库（含 hot_topics 表）。"""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    conn = sqlite3.connect(tmp.name)
    conn.executescript(_TARGET_NEW_SCHEMA)
    conn.commit()
    conn.close()
    return tmp.name


class TestTargetNewSave(unittest.TestCase):
    """验证 save_topics.save_topics(target_new=...) 的提前停止和统计语义。"""

    def setUp(self):
        self.db_path = _make_tmp_db()
        # 重定向 sqlite3.connect → 临时 DB
        real_connect = sqlite3.connect
        self._connect_patcher = mock.patch.object(
            st.sqlite3, "connect",
            side_effect=lambda path, *a, **k: real_connect(self.db_path, *a, **k)
        )
        self._connect_patcher.start()

    def tearDown(self):
        self._connect_patcher.stop()
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def _save(self, topics, target_new=None):
        """调用 save_topics.save_topics，返回 stats。"""
        json_str = json.dumps({"topics": topics}, ensure_ascii=False)
        with mock.patch("builtins.print"):
            return st.save_topics(json_str, target_new=target_new)

    def _db_count(self):
        """查询临时数据库中的记录总数。"""
        conn = sqlite3.connect(self.db_path)
        total = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        conn.close()
        return total

    # ── 基础行为 ──

    def test_default_target_new_none_processes_all(self):
        """target_new=None 时应处理全部 topic。"""
        topics = [
            {"title": f"全新选题{i}", "source_url": f"http://new.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": _D2}
            for i in range(5)
        ]
        stats = self._save(topics)
        self.assertEqual(stats["input_total"], 5)
        self.assertEqual(stats["processed"], 5)
        self.assertEqual(stats["remaining_unprocessed"], 0)
        self.assertEqual(stats["inserted"], 5)
        self.assertIsNone(stats["target_reached"])
        self.assertEqual(stats["target_new"], None)
        self.assertEqual(self._db_count(), 5)

    def test_target_new_3_stops_at_inserted_3(self):
        """target_new=3 时应在 inserted=3 后停止，后续不处理。"""
        # 10 条全新 topic（全部会 INSERT），但 target_new=3 只应入 3 条
        topics = [
            {"title": f"全新选题{i}", "source_url": f"http://new.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": _D2}
            for i in range(10)
        ]
        stats = self._save(topics, target_new=3)
        self.assertEqual(stats["input_total"], 10)
        self.assertEqual(stats["processed"], 3)
        self.assertEqual(stats["remaining_unprocessed"], 7)
        self.assertEqual(stats["inserted"], 3)
        self.assertEqual(stats["target_new"], 3)
        self.assertTrue(stats["target_reached"])
        self.assertEqual(self._db_count(), 3,
                         "达到目标后不应写入剩余候选")

    def test_target_new_tail_not_processed(self):
        """达到目标后，尾部候选不应被写入数据库。"""
        topics = [
            {"title": f"选题{i}", "source_url": f"http://new.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": _D2}
            for i in range(10)
        ]
        self._save(topics, target_new=3)
        # 数据库中只应有前 3 条
        conn = sqlite3.connect(self.db_path)
        rows = conn.execute("SELECT title FROM hot_topics ORDER BY id").fetchall()
        conn.close()
        titles = [r[0] for r in rows]
        self.assertEqual(titles, [f"选题{i}" for i in range(3)],
                         "只应写入前 3 条，尾部 7 条不应存在于数据库")

    def test_target_new_merges_dont_count_toward_target(self):
        """merge 不计入 target_new，继续处理直到 inserted=N。（skip/reject 同理，见 test_mixed_end_state_all_counters。）"""
        # 先通过 save_topics 入库一条种子记录
        seed_topic = {
            "title": "已存在选题", "source": "test", "source_url": "http://old.com/1",
            "heat_score": 70, "level": "A", "category": "国家政策",
            "event_date": _D1, "summary": "旧摘要",
        }
        self._save([seed_topic])  # INSERT 种子
        self.assertEqual(self._db_count(), 1, "种子应已入库")

        # 再次提交：第 1 条同 URL → merge，其余 4 条全新 → target_new=3
        topics = [seed_topic] + [
            {"title": f"新选题{i}", "source_url": f"http://new.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": _D2}
            for i in range(4)
        ]
        stats = self._save(topics, target_new=3)
        self.assertEqual(stats["merged"], 1, "第 1 条应被 merge")
        self.assertEqual(stats["inserted"], 3, "应 INSERT 3 条后停止")
        self.assertEqual(stats["processed"], 4,
                         "merge(1) + inserted(3) = 4 条已处理")
        self.assertEqual(stats["remaining_unprocessed"], 1,
                         "最后 1 条新选题未处理")
        self.assertTrue(stats["target_reached"])

    def test_target_new_insufficient_pool_target_reached_false(self):
        """候选不足时全部处理，target_reached=False。"""
        topics = [
            {"title": f"选题{i}", "source_url": f"http://new.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": _D2}
            for i in range(2)
        ]
        stats = self._save(topics, target_new=5)
        self.assertEqual(stats["input_total"], 2)
        self.assertEqual(stats["processed"], 2)
        self.assertEqual(stats["remaining_unprocessed"], 0)
        self.assertEqual(stats["inserted"], 2)
        self.assertFalse(stats["target_reached"])
        self.assertEqual(stats["target_new"], 5)

    def test_target_new_exact_match_target_reached_true(self):
        """inserted 恰好等于 target_new 时 target_reached=True。"""
        topics = [
            {"title": f"选题{i}", "source_url": f"http://new.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": _D2}
            for i in range(3)
        ]
        stats = self._save(topics, target_new=3)
        self.assertEqual(stats["inserted"], 3)
        self.assertTrue(stats["target_reached"])

    # ── 空输入 ──

    def test_empty_topics_with_target_new(self):
        """空 topics + target_new=3 → zero stats, target_reached=False。"""
        stats = self._save([], target_new=3)
        self.assertEqual(stats["input_total"], 0)
        self.assertEqual(stats["processed"], 0)
        self.assertEqual(stats["remaining_unprocessed"], 0)
        self.assertEqual(stats["target_new"], 3)
        self.assertFalse(stats["target_reached"])
        self.assertEqual(self._db_count(), 0, "空输入不应写库")

    def test_empty_topics_without_target_new(self):
        """空 topics + target_new=None → zero stats, target_reached=None。"""
        stats = self._save([], target_new=None)
        self.assertEqual(stats["input_total"], 0)
        self.assertIsNone(stats["target_reached"])

    # ── 参数校验 ──

    def test_target_new_zero_raises_valueerror(self):
        """target_new=0 应抛出 ValueError。"""
        with self.assertRaises(ValueError) as ctx:
            self._save([{"title": "t"}], target_new=0)
        self.assertIn("target_new", str(ctx.exception))

    def test_target_new_negative_raises_valueerror(self):
        """target_new=-1 应抛出 ValueError。"""
        with self.assertRaises(ValueError) as ctx:
            self._save([{"title": "t"}], target_new=-1)
        self.assertIn("target_new", str(ctx.exception))

    def test_target_new_bool_raises_valueerror(self):
        """target_new=True 应抛出 ValueError。"""
        with self.assertRaises(ValueError) as ctx:
            self._save([{"title": "t"}], target_new=True)
        self.assertIn("target_new", str(ctx.exception))

    def test_target_new_string_raises_valueerror(self):
        """target_new="3" 应抛出 ValueError。"""
        with self.assertRaises(ValueError) as ctx:
            self._save([{"title": "t"}], target_new="3")
        self.assertIn("target_new", str(ctx.exception))

    # ── 混合终态 ──

    def test_mixed_end_state_all_counters(self):
        """混合终态：trusted-merge + untrusted-skip + repost-reject + 3 INSERT + 尾部不处理。

        target_new=3，按序构造 7 条：
          1. trusted merge (同 seed URL)            → merged=1
          2. untrusted + 同 seed URL (fallback skip) → untrusted=1, skipped=1
          3. 转载平台 (csdn.net)                    → rejected=1
          4-6. 三条全新                             → inserted=3 （触发 break）
          7. 尾部候选                               → 不处理

        终态断言：
          target_new=3, target_reached=True,
          inserted=3, merged=1, skipped=1, rejected=1, untrusted=1,
          processed=6, remaining_unprocessed=1,
          processed == inserted+merged+skipped+rejected,
          尾部候选不在 DB 中。
        """
        # ── 种子 ──
        seed_merge = {
            "title": "种子选题-合并目标", "source_url": "http://seed-merge.example.com/1",
            "heat_score": 70, "level": "A", "category": "国家政策",
            "event_date": _D1, "source": "种子来源",
            "summary": "种子摘要", "topic_reason": "种子理由",
            "angles": [], "keywords": [],
        }
        seed_skip = {
            "title": "种子选题-跳过目标", "source_url": "http://seed-skip.example.com/1",
            "heat_score": 70, "level": "A", "category": "国家政策",
            "event_date": _D1, "source": "种子来源2",
            "summary": "种子摘要2", "topic_reason": "种子理由2",
            "angles": [], "keywords": [],
        }
        self._save([seed_merge, seed_skip])

        # 获取 seed_skip 的实际 DB id（mock untrusted 返回时使用）
        conn = sqlite3.connect(self.db_path)
        skip_row = conn.execute(
            "SELECT * FROM hot_topics WHERE source_url = ?",
            ("http://seed-skip.example.com/1",),
        ).fetchone()
        conn.close()
        seed_skip_id = skip_row[0]

        # ── 7 条测试 topics ──
        topics = [
            # 1) trusted merge — 与 seed_merge 同 URL
            {
                "title": "种子选题-合并目标-新版标题更新测试",
                "source_url": "http://seed-merge.example.com/1",
                "heat_score": 80, "level": "A", "category": "国家政策",
                "event_date": _D1, "source": "种子来源",
                "summary": "更新摘要", "topic_reason": "更新理由",
                "angles": [], "keywords": [],
            },
            # 2) untrusted + 同 seed URL → skip
            {
                "title": "不可信匹配选题",
                "source_url": "http://seed-skip.example.com/1",
                "heat_score": 60, "level": "B", "category": "国家政策",
                "event_date": _D0, "source": "测试来源",
                "summary": "不可信摘要", "topic_reason": "理由",
                "angles": [], "keywords": [],
                "_untrusted_mock": True,
            },
            # 3) 转载/聚合平台 → rejected
            {
                "title": "转载平台选题",
                "source_url": "https://blog.csdn.net/article/deepseek-update",
                "heat_score": 75, "level": "B", "category": "国家政策",
                "event_date": _D0, "source": "CSDN博客",
                "summary": "转载摘要", "topic_reason": "转载理由",
                "angles": [], "keywords": [], "track": "track2",
            },
            # 4-6) 三条全新 → INSERT (第3条触发 target_new=3 stop)
            {
                "title": "全新选题Alpha", "source_url": "http://new-alpha.example.com/1",
                "heat_score": 90, "level": "A", "category": "国家政策",
                "event_date": _D0, "source": "新来源A",
                "summary": "摘要A", "topic_reason": "理由A",
                "angles": [], "keywords": [],
            },
            {
                "title": "全新选题Beta", "source_url": "http://new-beta.example.com/1",
                "heat_score": 85, "level": "A", "category": "国家政策",
                "event_date": _D0, "source": "新来源B",
                "summary": "摘要B", "topic_reason": "理由B",
                "angles": [], "keywords": [],
            },
            {
                "title": "全新选题Gamma", "source_url": "http://new-gamma.example.com/1",
                "heat_score": 80, "level": "A", "category": "国家政策",
                "event_date": _D0, "source": "新来源C",
                "summary": "摘要C", "topic_reason": "理由C",
                "angles": [], "keywords": [],
            },
            # 7) 尾部候选 — 不得处理
            {
                "title": "尾部候选不得入库",
                "source_url": "http://tail-should-not-exist.example.com/1",
                "heat_score": 70, "level": "B", "category": "国家政策",
                "event_date": _D0, "source": "尾部来源",
                "summary": "尾部摘要", "topic_reason": "尾部理由",
                "angles": [], "keywords": [],
            },
        ]

        # ── Mock find_existing_event：拦截 _untrusted_mock 标记的 topic ──
        real_find_existing = st.find_existing_event

        def mock_find_existing(conn, topic):
            if topic.get("_untrusted_mock"):
                # 返回不可信元数据的假匹配
                return {
                    "id": seed_skip_id,
                    "title": "种子选题-跳过目标",
                    "source_url": "http://seed-skip.example.com/1",
                    "_match_method": "",       # empty → untrusted
                    "_confidence": 0,           # 0 → untrusted
                }
            return real_find_existing(conn, topic)

        with mock.patch.object(st, "find_existing_event",
                               side_effect=mock_find_existing):
            stats = self._save(topics, target_new=3)

        # ═══ 核心断言 ═══
        self.assertEqual(stats["target_new"], 3)
        self.assertTrue(stats["target_reached"], "target_new=3 应达成")
        self.assertEqual(stats["inserted"], 3)
        self.assertEqual(stats["merged"], 1)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(stats["rejected"], 1)
        self.assertEqual(stats["untrusted"], 1)
        self.assertEqual(stats["processed"], 6)
        self.assertEqual(stats["remaining_unprocessed"], 1)

        # ── 不变量 ──
        self.assertEqual(
            stats["processed"],
            stats["inserted"] + stats["merged"] + stats["skipped"] + stats["rejected"],
            "processed 必须等于四个互斥终态之和"
        )

        # ── 尾部候选不在 DB ──
        conn = sqlite3.connect(self.db_path)
        tail = conn.execute(
            "SELECT id FROM hot_topics WHERE source_url = ?",
            ("http://tail-should-not-exist.example.com/1",),
        ).fetchone()
        conn.close()
        self.assertIsNone(tail, "尾部候选不应存在于数据库中")

        # ── merged 记录确认：dedup_confidence 已被 UPDATE 设置 ──
        conn = sqlite3.connect(self.db_path)
        merged_row = conn.execute(
            "SELECT dedup_confidence FROM hot_topics WHERE source_url = ?",
            ("http://seed-merge.example.com/1",),
        ).fetchone()
        conn.close()
        self.assertIsNotNone(merged_row, "被合并的种子记录应仍存在")
        self.assertGreater(merged_row[0] or 0, 0,
                           "合并后 dedup_confidence 应被设置（>0）")

    # ── 不变量 ──

    def test_processed_invariant_holds(self):
        """processed == inserted + merged + skipped + rejected（merge 场景）。"""
        # 构造包含 merge 的 topics
        seed_url = "http://dup.com/1"
        topics = [
            # 第1条：全新 → INSERT
            {"title": "首次", "source_url": seed_url, "heat_score": 80,
             "level": "A", "category": "市场热点", "event_date": _D2},
            # 第2条：同 URL → find_existing_event URL 匹配 → MERGE
            {"title": "同URL", "source_url": seed_url, "heat_score": 70,
             "level": "B", "category": "市场热点", "event_date": _D2},
            # 第3条：不同 URL，但标题与第2条相似度可能触发 dedup
            # 使用完全不同标题确保 INSERT
            {"title": "__unique_third__", "source_url": "http://new.com/unique",
             "heat_score": 90, "level": "A", "category": "市场热点",
             "event_date": _D2},
        ]
        stats = self._save(topics)
        self.assertEqual(stats["inserted"], 2, "第1和第3条应 INSERT")
        self.assertEqual(stats["merged"], 1, "第2条同 URL 应 MERGE")
        self.assertEqual(stats["processed"], 3)
        self.assertEqual(
            stats["processed"],
            stats["inserted"] + stats["merged"] + stats["skipped"] + stats["rejected"],
            "processed 应等于四个互斥终态之和"
        )


# ═══════════════════════════════════════════════════════════════
# 测试类 F: _save_to_database target_new 透传与契约
# ═══════════════════════════════════════════════════════════════

class TestSaveToDatabaseTargetNew(unittest.TestCase):
    """验证 _save_to_database() 对 target_new 的透传和契约校验。"""

    def setUp(self):
        """构造一个可以使用的 rfp 实例，设置临时 DB 路径。"""
        self.db_path = _make_tmp_db()
        # Mock save_topics 的 sqlite3.connect → 临时 DB
        real_connect = sqlite3.connect
        self._connect_patcher = mock.patch.object(
            st.sqlite3, "connect",
            side_effect=lambda path, *a, **k: real_connect(self.db_path, *a, **k)
        )
        self._connect_patcher.start()

    def tearDown(self):
        self._connect_patcher.stop()
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def test_save_to_database_passes_target_new_through(self):
        """target_new=2 应透传到 save_topics，DB 中仅 2 条。"""
        topics = [
            {"title": f"选题{i}", "source_url": f"http://new.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": _D2, "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [], "keywords": [],
             "pain_point": ""}
            for i in range(5)
        ]
        eval_result = {"topics": topics, "today": _D0}
        with mock.patch("builtins.print"):
            stats = rfp._save_to_database(eval_result, target_new=2)

        self.assertEqual(stats["target_new"], 2)
        self.assertEqual(stats["inserted"], 2)
        self.assertTrue(stats["target_reached"])
        self.assertEqual(stats["input_total"], 5)
        self.assertEqual(stats["processed"], 2)
        self.assertEqual(stats["remaining_unprocessed"], 3)

        # 验证 DB
        conn = sqlite3.connect(self.db_path)
        total = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        conn.close()
        self.assertEqual(total, 2)

    def test_save_to_database_default_no_target_new(self):
        """不传 target_new 时全部处理，target_reached=None。"""
        topics = [
            {"title": f"选题{i}", "source_url": f"http://new.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": _D2, "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [], "keywords": [],
             "pain_point": ""}
            for i in range(3)
        ]
        eval_result = {"topics": topics, "today": _D0}
        with mock.patch("builtins.print"):
            stats = rfp._save_to_database(eval_result)

        self.assertIsNone(stats["target_reached"])
        self.assertEqual(stats["inserted"], 3)
        self.assertEqual(stats["input_total"], 3)
        self.assertEqual(stats["processed"], 3)

    def test_save_to_database_missing_new_keys_raises_runtime_error(self):
        """save_topics 返回缺少新字段的 dict 时应抛 RuntimeError。"""
        eval_result = {"topics": [
            {"title": "t", "source_url": "http://x.com/1", "heat_score": 80,
             "level": "A", "category": "市场热点", "event_date": _D2,
             "source": "test", "summary": "s", "topic_reason": "r",
             "angles": [], "keywords": [], "pain_point": ""}
        ], "today": _D0}

        # Mock save_topics.save_topics 返回旧格式 dict（缺少新字段）
        old_format_stats = {
            "processed": 1, "inserted": 1, "merged": 0,
            "skipped": 0, "warned": 0, "rejected": 0, "untrusted": 0,
        }
        with mock.patch.object(st, "save_topics", return_value=old_format_stats), \
             mock.patch("builtins.print"):
            with self.assertRaises(RuntimeError) as ctx:
                rfp._save_to_database(eval_result)
            self.assertIn("missing required keys", str(ctx.exception))

    def test_save_to_database_target_new_invalid_raises_before_write(self):
        """target_new 非法时应在写库前抛 ValueError。"""
        eval_result = {"topics": [
            {"title": "t", "source_url": "http://x.com/1", "heat_score": 80,
             "level": "A", "category": "市场热点", "event_date": _D2,
             "source": "test", "summary": "s", "topic_reason": "r",
             "angles": [], "keywords": [], "pain_point": ""}
        ], "today": _D0}
        with self.assertRaises(ValueError) as ctx:
            rfp._save_to_database(eval_result, target_new=0)
        self.assertIn("target_new", str(ctx.exception))

    def test_save_to_database_empty_topics_returns_zero_stats(self):
        """空 topics → zero stats，不写库。"""
        eval_result = {"topics": [], "today": _D0}
        with mock.patch("builtins.print"):
            stats = rfp._save_to_database(eval_result, target_new=5)
        self.assertEqual(stats["input_total"], 0)
        self.assertEqual(stats["target_new"], 5)
        self.assertFalse(stats["target_reached"])
        self.assertEqual(self._db_count_tmp(), 0)

    def _db_count_tmp(self):
        conn = sqlite3.connect(self.db_path)
        total = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        conn.close()
        return total


if __name__ == "__main__":
    unittest.main(verbosity=2)
