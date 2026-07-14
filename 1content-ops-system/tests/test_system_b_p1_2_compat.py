#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""System B 对共享 topic_dedup.py P1/P1.2 改动的兼容性门禁测试
====================================================================

覆盖 System B 特有场景：
  1. 无完整 event_* 的 System B topic 不进入 normalized_events_mergeable
  2. 同 URL 精确匹配仍可信合并 (source_url_exact + confidence=1.0)
  3. 无 event_* 的旧式合并路径不抛异常
  4. target_new 统计在混合 INSERT/MERGE/SKIP 场景保持不变

所有测试使用临时数据库，无真实 API / content_ops.db 写入。
"""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent  # 1content-ops-system/
sys.path.insert(0, str(ROOT / "scripts"))

import topic_dedup
import save_topics as st


# ── 最小 schema（与 save_topics 兼容）──
_MINIMAL_SCHEMA = """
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
    search_date TEXT,
    duplicate_of INTEGER
);
"""


def _make_tmp_db():
    """创建临时 SQLite 数据库。"""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    conn = sqlite3.connect(tmp.name)
    conn.executescript(_MINIMAL_SCHEMA)
    conn.commit()
    conn.close()
    return tmp.name


def _insert_seed(conn, **kwargs):
    """插入一条种子记录。"""
    defaults = {
        "title": "种子选题",
        "source": "种子来源",
        "source_url": "http://seed.example.com/article/1",
        "heat_score": 80,
        "level": "A",
        "summary": "种子摘要",
        "keywords": json.dumps(["AI", "GEO"]),
        "category": "市场热点",
        "published_at": "2026-07-09",
        "supporting_sources": "[]",
        "event_key": "",
        "event_subject": "",
        "event_object": "",
        "event_action": "",
        "event_delta": "",
        "event_stage": "",
        "canonical_title": "",
        "dedup_confidence": None,
        "dedup_reason": None,
    }
    defaults.update(kwargs)
    cols = ", ".join(defaults.keys())
    placeholders = ", ".join("?" for _ in defaults)
    cur = conn.execute(
        f"INSERT INTO hot_topics ({cols}) VALUES ({placeholders})",
        list(defaults.values()),
    )
    conn.commit()
    return cur.lastrowid


# ═══════════════════════════════════════════════════════════════
# 场景 1: System B topic 不含完整 event_* → 不触发 norm_event
# ═══════════════════════════════════════════════════════════════

class TestSystemBNoExplicitEventGuard(unittest.TestCase):
    """验证：无完整 event_subject/object/action 的 System B topic
    不会进入 normalized_events_mergeable 路径。"""

    def test_has_explicit_event_empty_all_returns_false(self):
        """event_subject/object/action 全为空 → _has_explicit_event = False。"""
        t = {"event_subject": "", "event_object": "", "event_action": ""}
        self.assertFalse(topic_dedup._has_explicit_event(t))

    def test_has_explicit_event_partial_returns_false(self):
        """仅 event_subject 非空，缺 object/action → _has_explicit_event = False。"""
        # System B 常见场景：regex 抽到了 actor 但无完整的 event_structure
        t = {"event_subject": "OpenAI", "event_object": "", "event_action": ""}
        self.assertFalse(topic_dedup._has_explicit_event(t))

    def test_has_explicit_event_only_subject_and_object_returns_false(self):
        """有 subject + object 但缺 action → _has_explicit_event = False。"""
        t = {"event_subject": "OpenAI", "event_object": "ChatGPT", "event_action": ""}
        self.assertFalse(topic_dedup._has_explicit_event(t))

    def test_has_explicit_event_all_non_empty_returns_true(self):
        """三者全有 → _has_explicit_event = True。"""
        t = {"event_subject": "OpenAI", "event_object": "ChatGPT", "event_action": "launch"}
        self.assertTrue(topic_dedup._has_explicit_event(t))

    def test_normalized_events_mergeable_rejects_when_one_side_no_explicit(self):
        """一侧无完整 event_* → normalized_events_mergeable 返回 (False, ..., 0.0)。"""
        existing = {
            "title": "OpenAI 发布 GPT-5",
            "summary": "OpenAI 正式发布 GPT-5 模型",
            "event_subject": "OpenAI", "event_object": "ChatGPT", "event_action": "launch",
            "event_date": "2026-07-09",
        }
        incoming_sys_b = {
            "title": "OpenAI 发布 GPT-5 新版本",
            "summary": "OpenAI GPT-5 正式上线",
            "event_subject": "", "event_object": "", "event_action": "",
            "event_date": "2026-07-09",
        }
        ok, reason, conf = topic_dedup.normalized_events_mergeable(existing, incoming_sys_b)
        self.assertFalse(ok, "System B 无显式 event_* 不应触发规范化合并")
        self.assertIn("缺乏显式 event_*", reason)
        self.assertEqual(conf, 0.0)

    def test_normalized_events_mergeable_rejects_when_both_no_explicit(self):
        """两侧都无完整 event_* → normalized_events_mergeable 返回 False。"""
        a = {
            "title": "某选题A",
            "summary": "摘要A",
            "event_subject": "OpenAI", "event_object": "", "event_action": "",
            "event_date": "2026-07-09",
        }
        b = {
            "title": "某选题B",
            "summary": "摘要B",
            "event_subject": "OpenAI", "event_object": "", "event_action": "",
            "event_date": "2026-07-09",
        }
        ok, reason, conf = topic_dedup.normalized_events_mergeable(a, b)
        self.assertFalse(ok, "两侧均无显式 event_* 不应自动规范化合并")
        self.assertIn("缺乏显式 event_*", reason)
        self.assertEqual(conf, 0.0)

    def test_normalized_events_mergeable_allows_when_both_explicit_and_compatible(self):
        """两侧均有完整 event_* 且一致 → 可以合并（对照组）。"""
        a = {
            "title": "OpenAI 发布 GPT-5",
            "summary": "OpenAI 正式发布 GPT-5",
            "event_subject": "OpenAI", "event_object": "ChatGPT", "event_action": "launch",
            "event_delta": "GPT-5 发布",
            "event_date": "2026-07-09",
        }
        b = {
            "title": "OpenAI 官方发布 GPT-5 模型",
            "summary": "OpenAI GPT-5 上线",
            "event_subject": "OpenAI", "event_object": "ChatGPT", "event_action": "launch",
            "event_delta": "GPT-5 正式发布",
            "event_date": "2026-07-09",
        }
        ok, reason, conf = topic_dedup.normalized_events_mergeable(a, b)
        self.assertTrue(ok, "双方均有完整 event_* → 应可合并")


# ═══════════════════════════════════════════════════════════════
# 场景 2: source_url_exact 仍可信合并
# ═══════════════════════════════════════════════════════════════

class TestSystemBSourceUrlExact(unittest.TestCase):
    """验证：source_url_exact match_method + confidence=1.0 保持正常。"""

    def setUp(self):
        self.db_path = _make_tmp_db()
        self.conn = sqlite3.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        os.unlink(self.db_path)

    def test_url_exact_match_with_sys_b_topic_returns_method_and_confidence(self):
        """System B topic（无 event_*）通过 URL 匹配 → method=source_url_exact, conf=1.0。"""
        url = "http://sys-b.example.com/news/1"
        _insert_seed(self.conn, source_url=url, title="已存在新闻")

        # System B topic: 无 event_* 字段，但有 source_url
        topic = {
            "title": "同一新闻不同标题",
            "source_url": url,
            "summary": "摘要内容",
            "source": "来源",
            "event_date": "2026-07-09",
            # 无 event_subject/object/action — 典型 System B
        }
        result = topic_dedup.find_existing_event(self.conn, topic)
        self.assertIsNotNone(result, "URL 匹配应能找到已存在记录")
        self.assertEqual(result.get("_match_method"), "source_url_exact")
        self.assertEqual(result.get("_confidence"), 1.0)

    def test_url_exact_merge_with_sys_b_topic_works(self):
        """System B topic 通过 URL merge 成功后 dedup_confidence > 0。"""
        url = "http://sys-b-merge.example.com/1"
        seed_id = _insert_seed(
            self.conn,
            source_url=url,
            title="原始标题",
            heat_score=70,
            event_subject="OpenAI",
            event_object="ChatGPT",
            event_action="launch",
            summary="原始摘要",
        )

        # 使用真实 save_topics 调用（重定向到临时 DB）
        real_connect = sqlite3.connect

        def fake_connect(path, *a, **k):
            return real_connect(self.db_path, *a, **k)

        topic = {
            "title": "更新后标题",
            "source_url": url,
            "heat_score": 92,
            "level": "A",
            "category": "市场热点",
            "event_date": "2026-07-09",
            "source": "新来源",
            "summary": "更新摘要",
            "topic_reason": "理由",
            "angles": [],
            "keywords": [],
            "pain_point": "",
            # 无显式 event_* — System B 特征
        }
        with mock.patch.object(st.sqlite3, "connect",
                               side_effect=fake_connect), \
             mock.patch("builtins.print"):
            json_str = json.dumps({"topics": [topic]}, ensure_ascii=False)
            stats = st.save_topics(json_str)

        self.assertEqual(stats["merged"], 1, "同 URL → MERGE")
        self.assertEqual(stats["inserted"], 0)

        # 验证数据库
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM hot_topics WHERE id = ?", (seed_id,)
        ).fetchone()
        conn.close()

        self.assertEqual(row["heat_score"], 92, "heat_score 应更新")
        self.assertGreater(row["dedup_confidence"] or 0, 0,
                          "dedup_confidence 应被设置 (>0)")
        self.assertIn("source_url_exact", row["dedup_reason"] or "",
                      "dedup_reason 应包含 source_url_exact")


# ═══════════════════════════════════════════════════════════════
# 场景 3: 无 event_* 的旧式合并路径不抛异常
# ═══════════════════════════════════════════════════════════════

class TestSystemBOldPathNoException(unittest.TestCase):
    """验证：无 event_* 的 topic 走旧式 should_merge_topics / title_similarity
    路径时不抛异常，不因 P1/P1.2 改动破损。"""

    def setUp(self):
        self.db_path = _make_tmp_db()
        self.conn = sqlite3.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        os.unlink(self.db_path)

    def test_should_merge_topics_no_event_fields_no_exception(self):
        """should_merge_topics 两侧均无 event_* → 不抛异常，返回正常结果。"""
        a = {
            "title": "AI 行业最新动态报告",
            "source_url": "http://a.com/1",
            "summary": "AI 行业摘要",
            # 无 event_* 字段
        }
        b = {
            "title": "AI 行业深度分析",
            "source_url": "http://b.com/2",
            "summary": "AI 深度分析摘要",
            # 无 event_* 字段
        }
        try:
            ok, reason, conf = topic_dedup.should_merge_topics(a, b)
        except Exception as e:
            self.fail(f"should_merge_topics 在无 event_* 时不应抛异常: {e}")

        # 无 event_* 时 extract_event_fingerprint 通过 regex 回退抽取，
        # 可能抽到部分字段也可能抽不到，不应崩溃
        self.assertIsInstance(ok, bool)
        self.assertIsInstance(reason, str)

    def test_extract_event_fingerprint_no_event_fields_returns_defaults(self):
        """extract_event_fingerprint 无任何 event_* → 返回合理默认值，不抛异常。"""
        topic = {
            "title": "某新闻标题",
            "source_url": "http://example.com/1",
            "summary": "新闻摘要",
            # 无 event_* / published_at / event_date
        }
        try:
            fp = topic_dedup.extract_event_fingerprint(topic)
        except Exception as e:
            self.fail(f"extract_event_fingerprint 在无字段时不应抛异常: {e}")

        self.assertIn("event_subject", fp)
        self.assertIn("event_object", fp)
        self.assertIn("event_action", fp)
        self.assertIn("event_date", fp)
        # 至少返回 dict，值可以是空字符串

    def test_merge_topic_fields_sys_b_topics_no_exception(self):
        """merge_topic_fields 两侧均无完整 event_* → 不抛异常，保留 existing。"""
        existing = {
            "id": 1,
            "title": "已存在记录",
            "source_url": "http://old.com/1",
            "heat_score": 70,
            "level": "A",
            "summary": "旧摘要",
            "keywords": ["AI"],
            "angles": ["角度1"],
            "source": "旧来源",
            "topic_reason": "",
            "supporting_sources": "[]",
            # 无 event_* 字段
        }
        incoming = {
            "title": "新版本标题",
            "source_url": "http://new.com/1",
            "heat_score": 85,
            "level": "A",
            "summary": "新摘要",
            "keywords": ["AI", "GEO"],
            "angles": ["新角度"],
            "source": "新来源",
            "topic_reason": "",
            "supporting_sources": "[]",
            # 无 event_* 字段
        }
        try:
            merged = topic_dedup.merge_topic_fields(
                existing, incoming,
                match_method="title_similarity", confidence=0.70,
            )
        except Exception as e:
            self.fail(f"merge_topic_fields 在无 event_* 时不应抛异常: {e}")

        # 应返回有效的合并结果
        self.assertIn("title", merged)
        self.assertIn("heat_score", merged)
        self.assertIn("supporting_sources", merged)

    def test_find_existing_event_no_event_fields_no_exception(self):
        """find_existing_event 对无 event_* 的 topic 不抛异常。"""
        topic = {
            "title": "全新新闻标题",
            "source_url": "http://unique.example.com/999",
            "summary": "摘要",
            # 无 event_* 字段
        }
        try:
            result = topic_dedup.find_existing_event(self.conn, topic)
        except Exception as e:
            self.fail(f"find_existing_event 在无 event_* 时不应抛异常: {e}")

        # 无匹配时返回 None
        self.assertIsNone(result)

    def test_deduplicate_topics_mixed_explicit_and_non_explicit(self):
        """deduplicate_topics 混合显式/非显式 topic → 不抛异常，显式单独合并。"""
        topics = [
            {
                "title": "OpenAI 发布 GPT-5",
                "source_url": "http://a.com/1",
                "summary": "OpenAI 正式发布 GPT-5",
                "event_subject": "OpenAI", "event_object": "ChatGPT",
                "event_action": "launch", "event_date": "2026-07-09",
            },
            {
                "title": "OpenAI 官方宣布 GPT-5 上线",
                "source_url": "http://a.com/2",
                "summary": "OpenAI GPT-5 正式发布",
                "event_subject": "OpenAI", "event_object": "ChatGPT",
                "event_action": "launch", "event_date": "2026-07-09",
            },
            # 这条没有 event_* — System B 风格
            {
                "title": "AI 行业周报",
                "source_url": "http://b.com/1",
                "summary": "行业周报摘要",
                # 无 event_*
            },
            {
                "title": "某独立选题",
                "source_url": "http://c.com/1",
                "summary": "独立选题摘要",
                # 无 event_*
            },
        ]
        try:
            deduped, log = topic_dedup.deduplicate_topics(topics)
        except Exception as e:
            self.fail(f"deduplicate_topics 混合显式/非显式时不应抛异常: {e}")

        # 前两条显式 topic 应被合并 → 1 条
        # 后两条非显式 topic 各自独立 → 各 1 条
        # 共 3 条
        self.assertEqual(len(deduped), 3,
                         f"2显式合并+2非显式独立 = 3 条，实际 {len(deduped)}")
        # 验证合并日志：应有 1 条 merge（前两条）
        merges = [m for m in log if m["action"] == "merged"]
        self.assertEqual(len(merges), 1, "应只有显式 topic 被合并")


# ═══════════════════════════════════════════════════════════════
# 场景 4: target_new 统计在混合 INSERT/MERGE/SKIP 场景不变
# ═══════════════════════════════════════════════════════════════

class TestSystemBTargetNewMixedStats(unittest.TestCase):
    """验证：target_new 在 System B 混合场景下的统计语义不变。

    target_new 只计 INSERT；merge/skip/reject 不计入目标。
    """

    def setUp(self):
        self.db_path = _make_tmp_db()
        self._real_connect = sqlite3.connect

        def _redirect_connect(path, *a, **k):
            return self._real_connect(self.db_path, *a, **k)

        self._connect_patcher = mock.patch.object(
            st.sqlite3, "connect", side_effect=_redirect_connect
        )
        self._connect_patcher.start()

    def tearDown(self):
        self._connect_patcher.stop()
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def _save(self, topics, target_new=None):
        """调用 save_topics，返回 stats。"""
        json_str = json.dumps({"topics": topics}, ensure_ascii=False)
        with mock.patch("builtins.print"):
            return st.save_topics(json_str, target_new=target_new)

    def _db_count(self):
        conn = self._real_connect(self.db_path)
        total = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        conn.close()
        return total

    def _db_titles(self):
        conn = self._real_connect(self.db_path)
        rows = conn.execute("SELECT title FROM hot_topics ORDER BY id").fetchall()
        conn.close()
        return [r[0] for r in rows]

    def test_insert_only_all_count_to_target(self):
        """纯 INSERT 场景：每条 INSERT 计数到 target_new。"""
        topics = [
            {"title": f"选题{i}", "source_url": f"http://new.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""}
            for i in range(10)
        ]
        stats = self._save(topics, target_new=5)
        self.assertEqual(stats["inserted"], 5, "达到 target 后停止 INSERT")
        self.assertTrue(stats["target_reached"])
        self.assertEqual(stats["merged"], 0)
        self.assertEqual(stats["skipped"], 0)
        self.assertEqual(stats["rejected"], 0)
        self.assertEqual(self._db_count(), 5)

    def test_merge_does_not_count_toward_target(self):
        """先 INSERT 种子，后续同 URL 的 MERGE 不计入 target_new。"""
        # 预写种子
        seed_url = "http://seed-merge.example.com/1"
        conn = self._real_connect(self.db_path)
        _insert_seed(conn, title="种子记录", source_url=seed_url, heat_score=70)
        conn.close()

        # 7 条 topics: 1 MERGE + 6 INSERT, target_new=4
        topics = [
            # MERGE（同 URL）
            {"title": "MERGE 选题", "source_url": seed_url,
             "heat_score": 85, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
        ] + [
            # INSERT x6
            {"title": f"新选题{i}", "source_url": f"http://new.example.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""}
            for i in range(6)
        ]

        stats = self._save(topics, target_new=4)
        self.assertEqual(stats["merged"], 1, "第 1 条应 MERGE")
        self.assertEqual(stats["inserted"], 4, "MERGE 不计入 → INSERT 4 条后停止")
        self.assertEqual(stats["processed"], 5,
                         "1 MERGE + 4 INSERT = 5 条已处理")
        self.assertEqual(stats["remaining_unprocessed"], 2,
                         "尾部 2 条 INSERT 未处理")
        self.assertTrue(stats["target_reached"])

    def test_skip_does_not_count_toward_target(self):
        """URL fallback SKIP 不计入 target_new。"""
        seed_url = "http://seed-skip.example.com/1"
        conn = self._real_connect(self.db_path)
        skip_seed_id = _insert_seed(conn, title="种子",
                                     source_url=seed_url, heat_score=70)
        conn.close()

        # 仅对 seed_url 返回不可信匹配，其他 URL 走真实 find_existing_event
        real_find = st.find_existing_event

        def mock_find(conn, topic):
            url = topic.get("source_url", "")
            if url == seed_url:
                return {
                    "id": skip_seed_id,
                    "title": "种子",
                    "source_url": seed_url,
                    "_match_method": "",
                    "_confidence": 0.0,
                }
            return real_find(conn, topic)

        topics = [
            # SKIP（同 URL + untrusted）
            {"title": "SKIP 选题", "source_url": seed_url,
             "heat_score": 85, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
        ] + [
            # INSERT x5
            {"title": f"新选题{i}", "source_url": f"http://new.example.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""}
            for i in range(5)
        ]

        with mock.patch.object(st, "find_existing_event",
                               side_effect=mock_find):
            stats = self._save(topics, target_new=3)

        self.assertEqual(stats["untrusted"], 1)
        self.assertEqual(stats["skipped"], 1, "同 URL 应 SKIP")
        self.assertEqual(stats["inserted"], 3, "SKIP 不计入 → INSERT 3")
        # processed = 1 skip + 3 INSERT = 4
        self.assertEqual(stats["processed"], 4)

    def test_reject_does_not_count_toward_target(self):
        """REJECT-OWN 不计入 target_new。"""
        topics = [
            # REJECT（自家账号）
            {"title": "模力指数最新发布",
             "source_url": "http://reject.example.com/1",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "模力指数",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
        ] + [
            # INSERT x5
            {"title": f"新选题{i}", "source_url": f"http://new.example.com/{i}",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""}
            for i in range(5)
        ]

        stats = self._save(topics, target_new=3)
        self.assertEqual(stats["rejected"], 1, "第 1 条应 REJECT")
        self.assertEqual(stats["inserted"], 3, "REJECT 不计入 → INSERT 3")
        self.assertEqual(stats["processed"], 4)
        self.assertTrue(stats["target_reached"])

    def test_mixed_all_four_counters_no_sys_b_regression(self):
        """全场景混合：MERGE + SKIP + REJECT + INSERT×N。
        target_new 完全由 INSERT 驱动，其他终态不计入。"""
        # 预写种子（用于 MERGE 和 SKIP）
        seed_merge_url = "http://seed-merge.mixed.com/1"
        seed_skip_url = "http://seed-skip.mixed.com/1"
        conn = self._real_connect(self.db_path)
        merge_seed_id = _insert_seed(conn, title="合并种子",
                                     source_url=seed_merge_url, heat_score=70)
        skip_seed_id = _insert_seed(conn, title="跳过种子",
                                    source_url=seed_skip_url, heat_score=70)
        conn.close()

        # Mock find_existing_event：seed_skip_url → untrusted
        real_find = st.find_existing_event

        def mock_find(conn, topic):
            url = topic.get("source_url", "")
            if url == seed_skip_url:
                return {
                    "id": skip_seed_id,
                    "title": "跳过种子",
                    "source_url": seed_skip_url,
                    "_match_method": "",
                    "_confidence": 0,
                }
            return real_find(conn, topic)

        topics = [
            # 1) MERGE
            {"title": "合并选题-新版", "source_url": seed_merge_url,
             "heat_score": 85, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
            # 2) SKIP（untrusted + 同 URL）
            {"title": "跳过选题-新版", "source_url": seed_skip_url,
             "heat_score": 85, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
            # 3) REJECT
            {"title": "GEO优化实战派最新文章",
             "source_url": "http://reject.mixed.com/1",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "GEO优化实战派",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
            # 4-8) INSERT ×5
            {"title": "新选题Alpha", "source_url": "http://new.mixed.com/alpha",
             "heat_score": 90, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
            {"title": "新选题Beta", "source_url": "http://new.mixed.com/beta",
             "heat_score": 85, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
            {"title": "新选题Gamma", "source_url": "http://new.mixed.com/gamma",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
            {"title": "新选题Delta", "source_url": "http://new.mixed.com/delta",
             "heat_score": 80, "level": "A", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
            # 尾部（不应入库）
            {"title": "尾部候选不应入库",
             "source_url": "http://tail.mixed.com/1",
             "heat_score": 70, "level": "B", "category": "市场热点",
             "event_date": "2026-07-09", "source": "test",
             "summary": "s", "topic_reason": "r", "angles": [],
             "keywords": [], "pain_point": ""},
        ]

        with mock.patch.object(st, "find_existing_event", side_effect=mock_find):
            stats = self._save(topics, target_new=3)

        # ═══ 核心断言 ═══
        self.assertEqual(stats["target_new"], 3)
        self.assertTrue(stats["target_reached"])
        self.assertEqual(stats["inserted"], 3,
                         "INSERT=3: MERGE/SKIP/REJECT 不计入目标")
        self.assertEqual(stats["merged"], 1)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(stats["rejected"], 1)
        self.assertEqual(stats["untrusted"], 1)
        self.assertEqual(stats["processed"], 6,
                         "1 MERGE + 1 SKIP + 1 REJECT + 3 INSERT = 6")
        self.assertEqual(stats["remaining_unprocessed"], 2,
                         "第 7 条未处理 + 第 8 条未处理(因第 7 条被跳过) = 2")

        # ── 不变量 ──
        self.assertEqual(
            stats["processed"],
            stats["inserted"] + stats["merged"] + stats["skipped"] + stats["rejected"],
            "processed 必须等于四个互斥终态之和"
        )

        # 验证尾部不在 DB
        tail_titles = self._db_titles()
        self.assertNotIn("尾部候选不应入库", tail_titles,
                        "尾部候选不应存在于数据库中")

        # 验证总记录数：2 种子 + 3 INSERT = 5
        self.assertEqual(self._db_count(), 5,
                         "2 种子 + 3 INSERT = 5 条总记录")


# ═══════════════════════════════════════════════════════════════
# 场景 5: merge_topic_fields 字段契约验证
# ═══════════════════════════════════════════════════════════════

class TestSystemBMergeFieldsContract(unittest.TestCase):
    """验证 merge_topic_fields 不改变 System B 的字段契约。"""

    def test_merge_preserves_sys_b_required_fields(self):
        """合并后仍包含 save_topics INSERT 所需的所有字段。"""
        existing = {
            "id": 1, "title": "旧标题", "source_url": "http://old.com/1",
            "source": "旧来源", "heat_score": 70, "level": "A",
            "summary": "旧摘要", "keywords": ["k1"], "angles": ["a1"],
            "topic_reason": "旧理由", "supporting_sources": "[]",
            "event_key": "old|key", "category": "市场热点",
            "published_at": "2026-07-08", "event_date": "2026-07-08",
            "event_subject": "旧主体", "event_object": "旧客体",
            "event_action": "旧动作",
        }
        incoming = {
            "title": "新标题", "source_url": "http://new.com/1",
            "source": "新来源", "heat_score": 85, "level": "S",
            "summary": "新摘要", "keywords": ["k2"], "angles": ["a2"],
            "topic_reason": "新理由", "supporting_sources": "[]",
            "event_key": "new|key", "category": "国家政策",
            "published_at": "2026-07-09", "event_date": "2026-07-09",
            "event_subject": "新主体", "event_object": "新客体",
            "event_action": "新动作",
        }
        merged = topic_dedup.merge_topic_fields(
            existing, incoming,
            match_method="title_similarity", confidence=0.70,
        )

        # save_topics INSERT 使用的字段在合并后仍然存在
        required = [
            "title", "source", "source_url", "heat_score", "summary",
            "level", "topic_reason", "angles", "keywords", "category",
            "published_at", "supporting_sources",
        ]
        for field in required:
            self.assertIn(field, merged,
                         f"合并后必须保留字段 '{field}'")

    def test_merge_incompatible_events_keeps_existing_identity(self):
        """不兼容事件合并 → 保留 existing 身份字段，仅 append 来源。"""
        existing = {
            "id": 1, "title": "OpenAI 发布 GPT-5",
            "source_url": "http://a.com/gpt5",
            "source": "来源A", "heat_score": 80, "level": "A",
            "summary": "OpenAI GPT-5 发布", "keywords": ["GPT-5"],
            "angles": ["角度A"], "topic_reason": "理由A",
            "supporting_sources": json.dumps(["http://a.com/gpt5"]),
            "event_subject": "OpenAI", "event_object": "ChatGPT",
            "event_action": "launch",
        }
        incoming = {
            "title": "OpenAI 被罚款",
            "source_url": "http://b.com/penalty",
            "source": "来源B", "heat_score": 90, "level": "A",  # 更高热度
            "summary": "OpenAI 被欧盟罚款",
            "keywords": ["OpenAI", "罚款"],
            "angles": ["角度B"], "topic_reason": "理由B",
            "supporting_sources": json.dumps(["http://b.com/penalty"]),
            "event_subject": "OpenAI", "event_object": "ChatGPT",
            "event_action": "penalty",  # launch vs penalty → 动作互斥
        }
        merged = topic_dedup.merge_topic_fields(
            existing, incoming,
            match_method="norm_event", confidence=0.45,
        )

        # 兼容性防线：身份字段应保留 existing
        self.assertEqual(merged["title"], "OpenAI 发布 GPT-5",
                        "不兼容合并应保留 existing title")
        self.assertEqual(merged["heat_score"], 80,  # 不应取 incoming 更高的热度
                        "不兼容合并不应更新 heat_score")
        self.assertEqual(merged["source"], "来源A",
                        "不兼容合并应保留 existing source")

        # supporting_sources 应聚合双方
        sources = json.loads(merged.get("supporting_sources", "[]"))
        self.assertIn("http://a.com/gpt5", sources)
        self.assertIn("http://b.com/penalty", sources)


if __name__ == "__main__":
    unittest.main(verbosity=2)
