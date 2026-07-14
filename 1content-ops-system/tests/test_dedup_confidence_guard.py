#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_dedup_confidence_guard.py — 零置信度自动合并缺陷修复验证
============================================================
覆盖:
  1. source_url 精确匹配返回 source_url_exact / 1.0
  2. unknown + 0 不会 UPDATE
  3. 已知 method 但 confidence=0 不会 UPDATE
  4. method=unknown 但 confidence>0 不会 UPDATE
  5. 合法 method 且 confidence>0 仍正常 UPDATE
  6. 不可信匹配且 URL 相同会跳过，不会插入重复 URL
  7. 不可信匹配且 URL 不同会进入 INSERT，而不是丢失数据

所有测试使用临时数据库，不修改真实 content_ops.db。
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import topic_dedup
import save_topics as st

# ── 完整 hot_topics 表 schema（覆盖 save_topics + topic_dedup 所需字段）──
FULL_SCHEMA = """
CREATE TABLE hot_topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT,
    source TEXT,
    source_url TEXT,
    heat_score INTEGER,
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
    supporting_sources TEXT,
    duplicate_of INTEGER,
    dedup_confidence REAL,
    dedup_reason TEXT
)
"""


def _make_tmp_db():
    """创建临时数据库并建表。"""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    conn = sqlite3.connect(tmp.name)
    conn.execute(FULL_SCHEMA)
    conn.commit()
    conn.close()
    return tmp.name


def _insert_seed(conn, **kwargs):
    """插入一条种子记录，返回 id。"""
    defaults = {
        "title": "种子标题",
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


def _make_topic(title="新选题", source_url="http://new.example.com/article/2",
                source="新来源", summary="这是一个内容足够长的测试摘要用于确保通过质量门禁检查", heat_score=85, level="A",
                keywords=None, event_date="2026-07-09", category="市场热点",
                **kwargs):
    """构造一条标准 topic dict。"""
    t = {
        "title": title,
        "source_url": source_url,
        "source": source,
        "summary": summary,
        "heat_score": heat_score,
        "level": level,
        "keywords": keywords or ["AI", "GEO"],
        "event_date": event_date,
        "published_at": event_date,
        "category": category,
        "topic_reason": "测试理由",
        "angles": ["角度1"],
        "score_detail": {"virality": 20, "timeliness": 25, "topic_heat": 15,
                         "industry_impact": 15, "commercial_value": 10,
                         "big_tech_relevance": 10, "actionability": 3, "exclusivity": 2},
    }
    t.update(kwargs)
    return t


# ══════════════════════════════════════════════════════════════
# Part A: find_existing_event() 单元测试
# ══════════════════════════════════════════════════════════════
class TestFindExistingEventMetadata(unittest.TestCase):
    """验证 find_existing_event() 在 source_url 精确匹配时附加元数据。"""

    def setUp(self):
        self.db_path = _make_tmp_db()
        self.conn = sqlite3.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        os.unlink(self.db_path)

    def test_url_exact_match_returns_source_url_exact_and_confidence_1(self):
        """source_url 精确匹配 → _match_method='source_url_exact', _confidence=1.0"""
        url = "http://seed.example.com/article/1"
        _insert_seed(self.conn, source_url=url, title="已存在的事件")

        topic = _make_topic(title="同一事件不同标题", source_url=url)
        result = topic_dedup.find_existing_event(self.conn, topic)

        self.assertIsNotNone(result, "应匹配到已存在记录")
        self.assertEqual(result.get("_match_method"), "source_url_exact",
                         "source_url 精确匹配应返回 source_url_exact")
        self.assertEqual(result.get("_confidence"), 1.0,
                         "source_url 精确匹配置信度应为 1.0")

    def test_no_match_returns_none(self):
        """无匹配时返回 None。"""
        topic = _make_topic(title="全新选题", source_url="http://no-match.example.com/x")
        result = topic_dedup.find_existing_event(self.conn, topic)
        self.assertIsNone(result)

    def test_url_match_returns_all_original_fields(self):
        """URL 匹配返回的 dict 应包含所有原始字段（含 id、title 等）。"""
        url = "http://seed.example.com/article/1"
        seed_id = _insert_seed(self.conn, source_url=url, title="已存在的事件")

        topic = _make_topic(title="同一事件", source_url=url)
        result = topic_dedup.find_existing_event(self.conn, topic)

        self.assertEqual(result.get("id"), seed_id)
        self.assertEqual(result.get("title"), "已存在的事件")
        self.assertEqual(result.get("source_url"), url)


# ══════════════════════════════════════════════════════════════
# Part B: save_topics() 写库防线集成测试
# ══════════════════════════════════════════════════════════════
class TestSaveTopicsGuard(unittest.TestCase):
    """验证 save_topics() 在匹配元数据不可信时拒绝 UPDATE。"""

    def setUp(self):
        self.db_path = _make_tmp_db()
        # 在临时库中插入种子
        conn = sqlite3.connect(self.db_path)
        self.seed_id = _insert_seed(
            conn,
            title="OpenAI 发布 GPT-5",
            source_url="http://seed.example.com/gpt5",
            heat_score=80,
            level="A",
            summary="OpenAI 正式发布 GPT-5 模型",
            keywords=json.dumps(["AI", "OpenAI", "GPT-5"]),
        )
        self.seed_url = "http://seed.example.com/gpt5"
        conn.close()

    def tearDown(self):
        os.unlink(self.db_path)

    def _call_save_topics(self, topics):
        """用临时库替代真实 DB_PATH 调用 save_topics，返回 (stats, mock_print)。"""
        real_connect = sqlite3.connect

        def _fake_connect(path, *args, **kwargs):
            return real_connect(self.db_path, *args, **kwargs)

        # 捕获 print 输出
        with mock.patch.object(st.sqlite3, "connect",
                               side_effect=_fake_connect), \
             mock.patch("builtins.print") as mock_print:
            # 构造 JSON 输入
            json_str = json.dumps({"topics": topics}, ensure_ascii=False)
            stats = st.save_topics(json_str)
            return stats, mock_print

    def _get_db_counts(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        total = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        row = conn.execute(
            "SELECT * FROM hot_topics WHERE id = ?", (self.seed_id,)
        ).fetchone()
        conn.close()
        return total, dict(row) if row else None

    # ── 场景 1: 合法 match_method + confidence>0 → 正常 UPDATE ──
    def test_trusted_match_allows_update(self):
        """合法 source_url_exact + 1.0 → 应执行 UPDATE（通过真实 find_existing_event）。"""
        topic = _make_topic(
            title="OpenAI 发布 GPT-5（更新版）",
            source_url=self.seed_url,  # 与种子相同 URL
            heat_score=92,
            summary="OpenAI GPT-5 正式发布，性能大幅提升",
        )
        self._call_save_topics([topic])

        total, row = self._get_db_counts()
        self.assertEqual(total, 1, "应只有 1 条记录（合并，非新增）")
        self.assertEqual(row["heat_score"], 92, "heat_score 应被更新为 92")
        self.assertIn("source_url_exact", row["dedup_reason"] or "",
                      "dedup_reason 应包含 source_url_exact")

    # ── 场景 2: unknown + 0 → 不 UPDATE ──
    def test_unknown_method_zero_confidence_no_update(self):
        """模拟 find_existing_event 返回 unknown/0.0 → 不应执行 UPDATE。"""
        seed_row = {
            "id": self.seed_id,
            "title": "种子标题",
            "source_url": self.seed_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
            "supporting_sources": "[]",
            "event_key": "",
            "event_subject": "OpenAI",
            "event_object": "",
            "event_action": "",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            # 未设置 _match_method, _confidence → 默认值会被 pop
        }

        topic = _make_topic(
            title="新选题",
            source_url="http://different.example.com/other",  # 不同 URL
            heat_score=90,
        )

        with mock.patch.object(
            st, "find_existing_event", return_value=seed_row
        ):
            _, prints = self._call_save_topics([topic])

        total, row = self._get_db_counts()
        # 因为 URL 不同 + 不可信 → 新记录 INSERT
        self.assertEqual(total, 2, "不可信匹配 + URL 不同 → 应 INSERT 新记录")
        # 种子记录 heat_score 不应被修改
        self.assertEqual(row["heat_score"], 80, "种子记录的 heat_score 不应被修改")

        # 验证 [DEDUP-UNTRUSTED] 日志
        untrusted_logs = [
            c for c in prints.call_args_list
            if "DEDUP-UNTRUSTED" in str(c)
        ]
        self.assertTrue(len(untrusted_logs) > 0,
                        "应输出 [DEDUP-UNTRUSTED] 警告日志")

    # ── 场景 3: 已知 method 但 confidence=0 → 不 UPDATE ──
    def test_known_method_zero_confidence_no_update(self):
        """match_method='event_key_exact' 但 confidence=0.0 → 不应执行 UPDATE。"""
        seed_row = {
            "id": self.seed_id,
            "title": "种子标题",
            "source_url": self.seed_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
            "supporting_sources": "[]",
            "event_key": "",
            "event_subject": "OpenAI",
            "event_object": "",
            "event_action": "",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            "_match_method": "event_key_exact",
            "_confidence": 0.0,
        }

        topic = _make_topic(
            title="新选题",
            source_url="http://different.example.com/other",
            heat_score=90,
        )

        with mock.patch.object(
            st, "find_existing_event", return_value=seed_row
        ):
            self._call_save_topics([topic])

        total, row = self._get_db_counts()
        self.assertEqual(total, 2, "known method 但 confidence=0 → INSERT 新记录")
        self.assertEqual(row["heat_score"], 80, "种子记录 heat_score 不应被修改")

    # ── 场景 4: method=unknown 但 confidence>0 → 不 UPDATE ──
    def test_unknown_method_positive_confidence_no_update(self):
        """match_method='unknown' 但 confidence=0.95 → 不应执行 UPDATE（method 不可信）。"""
        seed_row = {
            "id": self.seed_id,
            "title": "种子标题",
            "source_url": self.seed_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
            "supporting_sources": "[]",
            "event_key": "",
            "event_subject": "OpenAI",
            "event_object": "",
            "event_action": "",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            "_match_method": "unknown",
            "_confidence": 0.95,
        }

        topic = _make_topic(
            title="新选题",
            source_url="http://different.example.com/other",
            heat_score=90,
        )

        with mock.patch.object(
            st, "find_existing_event", return_value=seed_row
        ):
            self._call_save_topics([topic])

        total, row = self._get_db_counts()
        self.assertEqual(total, 2, "unknown method 即使 confidence>0 → INSERT 新记录")
        self.assertEqual(row["heat_score"], 80, "种子记录 heat_score 不应被修改")

    # ── 场景 5: 合法 method + confidence>0 → 正常 UPDATE（与场景1互补）──
    def test_legit_method_positive_confidence_update(self):
        """match_method='actor_object_action_date' + confidence=0.85 → 应正常 UPDATE。"""
        seed_row = {
            "id": self.seed_id,
            "title": "种子标题",
            "source_url": "http://old.example.com/x",  # 不同 URL
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
            "supporting_sources": "[]",
            "event_key": "",
            "event_subject": "OpenAI",
            "event_object": "",
            "event_action": "",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            "_match_method": "actor_object_action_date",
            "_confidence": 0.85,
        }

        topic = _make_topic(
            title="新选题",
            source_url="http://new.example.com/y",  # 不同 URL
            heat_score=92,
        )

        with mock.patch.object(
            st, "find_existing_event", return_value=seed_row
        ):
            self._call_save_topics([topic])

        total, row = self._get_db_counts()
        self.assertEqual(total, 1, "合法匹配应合并而非新增")
        self.assertEqual(row["heat_score"], 92, "heat_score 应被更新")
        self.assertIn("actor_object_action_date", row["dedup_reason"] or "",
                      "dedup_reason 应包含匹配方法")

    # ── 场景 6: 不可信匹配 + URL 相同 → 跳过（不重复插入）──
    def test_untrusted_same_url_skips_no_duplicate(self):
        """不可信匹配 + 同 URL → 被 URL fallback 跳过，不插入重复记录。"""
        seed_row = {
            "id": self.seed_id,
            "title": "种子标题",
            "source_url": self.seed_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
            "supporting_sources": "[]",
            "event_key": "",
            "event_subject": "OpenAI",
            "event_object": "",
            "event_action": "",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            "_match_method": "unknown",
            "_confidence": 0.0,
        }

        topic = _make_topic(
            title="新选题",
            source_url=self.seed_url,  # 相同 URL！
            heat_score=92,
        )

        with mock.patch.object(
            st, "find_existing_event", return_value=seed_row
        ):
            self._call_save_topics([topic])

        total, row = self._get_db_counts()
        self.assertEqual(total, 1, "同 URL 不应插入重复记录")
        self.assertEqual(row["heat_score"], 80, "种子 heat_score 不变（未 UPDATE）")

    # ── 场景 7: 不可信匹配 + URL 不同 → INSERT，不丢数据 ──
    def test_untrusted_different_url_inserts_new_record(self):
        """不可信匹配 + URL 不同 → 新记录正常 INSERT，不丢数据。"""
        seed_row = {
            "id": self.seed_id,
            "title": "种子标题",
            "source_url": self.seed_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
            "supporting_sources": "[]",
            "event_key": "",
            "event_subject": "OpenAI",
            "event_object": "",
            "event_action": "",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            "_match_method": "unknown",
            "_confidence": 0.0,
        }

        new_url = "http://completely-different.example.com/z"
        topic = _make_topic(
            title="全新独立选题",
            source_url=new_url,
            heat_score=88,
            summary="这是一条完全不同的选题",
        )

        with mock.patch.object(
            st, "find_existing_event", return_value=seed_row
        ):
            self._call_save_topics([topic])

        total, row = self._get_db_counts()
        self.assertEqual(total, 2, "不同 URL + 不可信匹配 → INSERT 新记录")

        # 验证新记录
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        new_row = conn.execute(
            "SELECT * FROM hot_topics WHERE source_url = ?", (new_url,)
        ).fetchone()
        conn.close()

        self.assertIsNotNone(new_row, "新记录应存在")
        self.assertEqual(new_row["title"], "全新独立选题")
        self.assertEqual(new_row["heat_score"], 88)
        self.assertEqual(new_row["summary"], "这是一条完全不同的选题")

    # ── 场景 8: method 为空字符串 → 不 UPDATE ──
    def test_empty_method_no_update(self):
        """match_method='' → 视为 unknown，不 UPDATE。"""
        seed_row = {
            "id": self.seed_id,
            "title": "种子标题",
            "source_url": self.seed_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
            "supporting_sources": "[]",
            "event_key": "",
            "event_subject": "OpenAI",
            "event_object": "",
            "event_action": "",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            "_match_method": "",
            "_confidence": 0.85,
        }

        topic = _make_topic(
            title="新选题",
            source_url="http://different.example.com/other",
            heat_score=90,
        )

        with mock.patch.object(
            st, "find_existing_event", return_value=seed_row
        ):
            self._call_save_topics([topic])

        total, row = self._get_db_counts()
        self.assertEqual(total, 2, "空 method → INSERT 新记录")
        self.assertEqual(row["heat_score"], 80, "种子记录 heat_score 不应被修改")

    # ── 场景 9: confidence 为 None → 不 UPDATE ──
    def test_none_confidence_no_update(self):
        """confidence=None → 不 UPDATE。"""
        seed_row = {
            "id": self.seed_id,
            "title": "种子标题",
            "source_url": self.seed_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
            "supporting_sources": "[]",
            "event_key": "",
            "event_subject": "OpenAI",
            "event_object": "",
            "event_action": "",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            "_match_method": "event_key_exact",
            "_confidence": None,
        }

        topic = _make_topic(
            title="新选题",
            source_url="http://different.example.com/other",
            heat_score=90,
        )

        with mock.patch.object(
            st, "find_existing_event", return_value=seed_row
        ):
            self._call_save_topics([topic])

        total, row = self._get_db_counts()
        self.assertEqual(total, 2, "confidence=None → INSERT 新记录")


# ══════════════════════════════════════════════════════════════
# Part C: 回归测试 — 多条混合场景
# ══════════════════════════════════════════════════════════════
class TestMixedBatch(unittest.TestCase):
    """混合场景：同一批次中既有可信又有不可信匹配。"""

    def setUp(self):
        self.db_path = _make_tmp_db()
        conn = sqlite3.connect(self.db_path)
        self.seed_id_1 = _insert_seed(
            conn,
            title="GPT-5 发布",
            source_url="http://a.com/gpt5",
            heat_score=80,
            level="A",
            keywords=json.dumps(["GPT-5", "OpenAI"]),
        )
        self.seed_id_2 = _insert_seed(
            conn,
            title="Gemini 更新",
            source_url="http://a.com/gemini",
            heat_score=75,
            level="A",
            keywords=json.dumps(["Gemini", "Google"]),
        )
        conn.close()

    def tearDown(self):
        os.unlink(self.db_path)

    def test_mixed_trusted_and_untrusted(self):
        """同批次：可信匹配 MERGE + 不可信不同 URL INSERT + 不可信同 URL SKIP。"""
        # 模拟 find_existing_event 的行为：
        # - 选题1: 同 URL → trusted (source_url_exact)
        # - 选题2: 不同 URL → untrusted (unknown/0.0)
        # - 选题3: 同 URL → untrusted (unknown/0.0) → 被 URL fallback 跳过

        def fake_find(conn, topic):
            url = topic.get("source_url", "")
            if url == "http://a.com/gpt5":
                # 同 URL → 返回种子1（让它走真实路径也行，这里手动设元数据模拟正常返回）
                return {
                    "id": self.seed_id_1,
                    "title": "GPT-5 发布",
                    "source_url": "http://a.com/gpt5",
                    "heat_score": 80,
                    "level": "A",
                    "summary": "",
                    "keywords": json.dumps(["GPT-5"]),
                    "angles": json.dumps(["a1"]),
                    "topic_reason": "x",
                    "supporting_sources": "[]",
                    "event_key": "",
                    "event_subject": "OpenAI",
                    "event_object": "",
                    "event_action": "",
                    "event_delta": "",
                    "event_stage": "",
                    "canonical_title": "",
                    "dedup_confidence": None,
                    "dedup_reason": None,
                    "_match_method": "source_url_exact",
                    "_confidence": 1.0,
                }
            elif url == "http://new.com/other":
                # 不同 URL → untrusted 匹配
                return {
                    "id": self.seed_id_1,
                    "title": "GPT-5 发布",
                    "source_url": "http://a.com/gpt5",
                    "heat_score": 80,
                    "level": "A",
                    "summary": "",
                    "keywords": json.dumps(["GPT-5"]),
                    "angles": json.dumps(["a1"]),
                    "topic_reason": "x",
                    "supporting_sources": "[]",
                    "event_key": "",
                    "event_subject": "OpenAI",
                    "event_object": "",
                    "event_action": "",
                    "event_delta": "",
                    "event_stage": "",
                    "canonical_title": "",
                    "dedup_confidence": None,
                    "dedup_reason": None,
                    "_match_method": "unknown",
                    "_confidence": 0.0,
                }
            elif url == "http://a.com/gemini":
                # 同 URL → untrusted 匹配
                return {
                    "id": self.seed_id_2,
                    "title": "Gemini 更新",
                    "source_url": "http://a.com/gemini",
                    "heat_score": 75,
                    "level": "A",
                    "summary": "",
                    "keywords": json.dumps(["Gemini"]),
                    "angles": json.dumps(["a1"]),
                    "topic_reason": "x",
                    "supporting_sources": "[]",
                    "event_key": "",
                    "event_subject": "Google",
                    "event_object": "",
                    "event_action": "",
                    "event_delta": "",
                    "event_stage": "",
                    "canonical_title": "",
                    "dedup_confidence": None,
                    "dedup_reason": None,
                    "_match_method": "unknown",
                    "_confidence": 0.0,
                }
            return None

        topics = [
            _make_topic(title="GPT-5 更新版", source_url="http://a.com/gpt5", heat_score=92),
            _make_topic(title="全新选题", source_url="http://new.com/other", heat_score=88),
            _make_topic(title="Gemini 更新版", source_url="http://a.com/gemini", heat_score=82),
        ]

        with mock.patch.object(
            st, "find_existing_event", side_effect=fake_find
        ):
            json_str = json.dumps({"topics": topics}, ensure_ascii=False)
            real_connect = sqlite3.connect
            with mock.patch.object(
                st.sqlite3, "connect",
                side_effect=lambda path, *a, **k: real_connect(self.db_path)
            ):
                st.save_topics(json_str)

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        total = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]

        # 验证 seed_1: heat_score 应被更新为 92（可信匹配合并）
        row1 = conn.execute(
            "SELECT * FROM hot_topics WHERE id = ?", (self.seed_id_1,)
        ).fetchone()
        # 验证 seed_2: heat_score 不应变（不可信匹配，同 URL 跳过）
        row2 = conn.execute(
            "SELECT * FROM hot_topics WHERE id = ?", (self.seed_id_2,)
        ).fetchone()
        # 验证新记录
        new_row = conn.execute(
            "SELECT * FROM hot_topics WHERE source_url = ?", ("http://new.com/other",)
        ).fetchone()
        conn.close()

        self.assertEqual(total, 3, "应共 3 条：1 合并 + 1 新增 + 1 跳过")
        self.assertEqual(row1["heat_score"], 92, "seed_1 应被可信匹配合并")
        self.assertEqual(row2["heat_score"], 75, "seed_2 不应被不可信匹配合并")
        self.assertIsNotNone(new_row, "不同 URL 的新选题应正常入库")
        self.assertEqual(new_row["title"], "全新选题")


# ══════════════════════════════════════════════════════════════
# Part D: save_topics() 结构化统计验证
# ══════════════════════════════════════════════════════════════
class TestSaveTopicsStats(unittest.TestCase):
    """验证 save_topics() 返回结构化统计 dict。"""

    ZERO_STATS = {
        "input_total": 0, "processed": 0, "remaining_unprocessed": 0,
        "target_new": None, "target_reached": None,
        "inserted": 0, "merged": 0,
        "skipped": 0, "warned": 0, "rejected": 0, "untrusted": 0,
    }

    def setUp(self):
        self.db_path = _make_tmp_db()
        conn = sqlite3.connect(self.db_path)
        self.seed_url = "http://seed.example.com/article/1"
        self.seed_id = _insert_seed(
            conn,
            title="种子记录",
            source_url=self.seed_url,
            heat_score=80,
            level="A",
            summary="种子摘要",
            keywords=json.dumps(["AI", "GEO"]),
        )
        conn.close()

    def tearDown(self):
        os.unlink(self.db_path)

    def _run(self, topics):
        """Run save_topics with temp DB, return stats dict."""
        real_connect = sqlite3.connect

        def _fake_connect(path, *args, **kwargs):
            return real_connect(self.db_path, *args, **kwargs)

        with mock.patch.object(st.sqlite3, "connect",
                               side_effect=_fake_connect), \
             mock.patch("builtins.print"):
            json_str = json.dumps({"topics": topics}, ensure_ascii=False)
            return st.save_topics(json_str)

    # ── 场景 1: 空 topics 返回完整零统计 ──
    def test_empty_topics_returns_zero_stats(self):
        stats = self._run([])
        self.assertEqual(stats, self.ZERO_STATS)

    def test_empty_json_returns_zero_stats(self):
        real_connect = sqlite3.connect
        with mock.patch.object(st.sqlite3, "connect",
                               side_effect=lambda *a, **k: real_connect(self.db_path)), \
             mock.patch("builtins.print"):
            stats = st.save_topics(json.dumps({}))
        self.assertEqual(stats["processed"], 0)
        self.assertEqual(stats["inserted"], 0)
        self.assertEqual(stats["merged"], 0)

    # ── 场景 2: 全新记录返回 inserted=1 ──
    def test_new_record_inserted_one(self):
        topic = _make_topic(
            title="全新选题",
            source_url="http://new.example.com/1",
            heat_score=88,
        )
        stats = self._run([topic])
        self.assertEqual(stats["inserted"], 1)
        self.assertEqual(stats["processed"], 1)
        self.assertEqual(stats["merged"], 0)
        self.assertEqual(stats["skipped"], 0)

    # ── 场景 3: 可信匹配返回 merged=1 ──
    def test_trusted_match_merged_one(self):
        topic = _make_topic(
            title="更新版标题",
            source_url=self.seed_url,
            heat_score=92,
        )
        stats = self._run([topic])
        self.assertEqual(stats["merged"], 1)
        self.assertEqual(stats["inserted"], 0)
        self.assertEqual(stats["processed"], 1)

    # ── 场景 4: URL fallback 返回 skipped=1 ──
    def test_url_fallback_skipped_one(self):
        # 同 URL 但通过不可信匹配 fallback → URL fallback 拦截
        seed_row = {
            "id": self.seed_id,
            "title": "种子记录",
            "source_url": self.seed_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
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
            "_match_method": "unknown",
            "_confidence": 0.0,
        }
        topic = _make_topic(
            title="同URL新标题",
            source_url=self.seed_url,
            heat_score=90,
        )
        with mock.patch.object(
            st, "find_existing_event", return_value=seed_row
        ):
            stats = self._run([topic])
        self.assertEqual(stats["untrusted"], 1, "应触发 untrusted")
        self.assertEqual(stats["skipped"], 1, "同 URL 应被 URL fallback 跳过")
        self.assertEqual(stats["inserted"], 0, "不应 INSERT")
        self.assertEqual(stats["merged"], 0, "不应 MERGE")

    # ── 场景 5: 不可信且不同 URL → inserted=1, untrusted=1 ──
    def test_untrusted_diff_url_inserted(self):
        seed_row = {
            "id": self.seed_id,
            "title": "种子记录",
            "source_url": self.seed_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["角度1"]),
            "topic_reason": "x",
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
            "_match_method": "unknown",
            "_confidence": 0.0,
        }
        topic = _make_topic(
            title="全新不同URL选题",
            source_url="http://different.example.com/z",
            heat_score=88,
        )
        with mock.patch.object(
            st, "find_existing_event", return_value=seed_row
        ):
            stats = self._run([topic])
        self.assertEqual(stats["untrusted"], 1, "应触发 untrusted")
        self.assertEqual(stats["inserted"], 1, "不同 URL 应 INSERT")
        self.assertEqual(stats["merged"], 0)
        self.assertEqual(stats["skipped"], 0)

    # ── 场景 6: rejected 统计正确 ──
    def test_own_account_rejected(self):
        topic = _make_topic(
            title="模力指数最新发布",
            source_url="http://own.example.com/1",
            source="模力指数",
        )
        stats = self._run([topic])
        self.assertEqual(stats["rejected"], 1)
        self.assertEqual(stats["inserted"], 0)

    def test_repost_platform_rejected(self):
        topic = _make_topic(
            title="某转载文章",
            source_url="http://csdn.net/article/123",
            source="CSDN",
            track="track2",
        )
        stats = self._run([topic])
        self.assertEqual(stats["rejected"], 1)

    def test_severe_overage_rejected(self):
        topic = _make_topic(
            title="旧新闻",
            source_url="http://old.example.com/1",
            event_date="2020-01-01",
            category="市场热点",
        )
        stats = self._run([topic])
        self.assertEqual(stats["rejected"], 1)
        self.assertEqual(stats["warned"], 1, "超龄告警应计数")

    # ── 场景 7: 混合批统计正确 ──
    def test_mixed_batch_stats(self):
        # 4 条：1 新增 + 1 可信合并(同URL) + 1 不可信同URL跳过 + 1 拒绝
        seed_row_trusted = {
            "id": self.seed_id,
            "title": "种子记录",
            "source_url": self.seed_url,
            "heat_score": 80,
            "level": "A",
            "summary": "种子摘要",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["a1"]),
            "topic_reason": "x",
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
            "_match_method": "source_url_exact",
            "_confidence": 1.0,
        }

        def fake_find(conn, topic):
            url = topic.get("source_url", "")
            if url == self.seed_url:
                return dict(seed_row_trusted)
            # For the "same URL untrusted" case we need a DIFFERENT seed URL
            return None

        # We also need a second seed for the untrusted+same-URL test
        conn = sqlite3.connect(self.db_path)
        seed2_url = "http://seed2.example.com/b"
        _insert_seed(conn, title="种子2", source_url=seed2_url, heat_score=70,
                     level="B", summary="s2", keywords=json.dumps(["AI"]))
        conn.close()

        seed_row_untrusted = {
            "id": self.seed_id + 1,  # second seed
            "title": "种子2",
            "source_url": seed2_url,
            "heat_score": 70,
            "level": "B",
            "summary": "s2",
            "keywords": json.dumps(["AI"]),
            "angles": json.dumps(["a1"]),
            "topic_reason": "x",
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
            "_match_method": "unknown",
            "_confidence": 0.0,
        }

        def fake_find2(conn, topic):
            url = topic.get("source_url", "")
            if url == self.seed_url:
                return dict(seed_row_trusted)
            if url == seed2_url:
                return dict(seed_row_untrusted)
            return None

        topics = [
            _make_topic(title="全新选题", source_url="http://new.example.com/x", heat_score=88),
            _make_topic(title="可信合并", source_url=self.seed_url, heat_score=92),
            _make_topic(title="不可信同URL", source_url=seed2_url, heat_score=82),
            _make_topic(title="模力指数最新", source_url="http://own.example.com/o", source="模力指数"),
        ]

        with mock.patch.object(
            st, "find_existing_event", side_effect=fake_find2
        ):
            stats = self._run(topics)

        self.assertEqual(stats["processed"], 4)
        self.assertEqual(stats["inserted"], 1, "全新选题应 INSERT")
        self.assertEqual(stats["merged"], 1, "可信同URL应 MERGE")
        self.assertEqual(stats["untrusted"], 1, "不可信匹配应计数")
        self.assertEqual(stats["skipped"], 1, "不可信同URL应被 URL fallback 跳过")
        self.assertEqual(stats["rejected"], 1, "自家账号应被拒绝")


# ══════════════════════════════════════════════════════════════
# Part E: _save_to_database() 真实集成测试
# ══════════════════════════════════════════════════════════════
class TestSaveToDatabase(unittest.TestCase):
    """验证 run_full_pipeline._save_to_database() 真实调用链路。

    每个测试真实导入并调用 _save_to_database()，
    通过 mock st.sqlite3.connect 将 save_topics 模块重定向到临时数据库。
    """

    def setUp(self):
        self.db_path = _make_tmp_db()
        conn = sqlite3.connect(self.db_path)
        self.seed_url = "http://seed.example.com/1"
        self.seed_id = _insert_seed(conn, title="种子记录",
                                    source_url=self.seed_url,
                                    heat_score=80, level="A", summary="种子摘要",
                                    keywords=json.dumps(["AI", "GEO"]))
        conn.close()

        # 导入 run_full_pipeline（已验证可干净导入）
        rfp_scripts = str(ROOT.parent / "scripts")
        sys.path.insert(0, rfp_scripts)
        import run_full_pipeline as _rfp
        self.rfp = _rfp

    def tearDown(self):
        os.unlink(self.db_path)

    def _mock_db_connect(self):
        """返回一个 context manager，将 save_topics 的 sqlite3.connect
        重定向到临时数据库。"""
        real_connect = sqlite3.connect
        return mock.patch.object(
            st.sqlite3, "connect",
            side_effect=lambda path, *a, **k: real_connect(self.db_path, *a, **k)
        )

    def _count_rows(self):
        conn = sqlite3.connect(self.db_path)
        total = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        conn.close()
        return total

    def _get_seed_row(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM hot_topics WHERE id = ?", (self.seed_id,)
        ).fetchone()
        conn.close()
        return dict(row) if row else None

    # ── 场景 1: 1 INSERT + 1 MERGE → 真实调用 _save_to_database ──
    def test_real_call_insert_and_merge(self):
        """真实 _save_to_database 调用：1 INSERT + 1 可信 MERGE。"""
        eval_result = {
            "topics": [
                {"title": "全新选题", "source_url": "http://new.example.com/x",
                 "heat_score": 88, "source": "s", "summary": "sum",
                 "topic_reason": "r", "angles": ["a"], "keywords": ["k"],
                 "category": "市场热点", "event_date": "2026-07-09",
                 "level": "A", "pain_point": "", "score_detail": {}},
                {"title": "同URL更新版", "source_url": self.seed_url,
                 "heat_score": 92, "source": "s", "summary": "sum",
                 "topic_reason": "r", "angles": ["a"], "keywords": ["k"],
                 "category": "市场热点", "event_date": "2026-07-09",
                 "level": "A", "pain_point": "", "score_detail": {}},
            ],
            "today": "2026-07-09",
        }

        with self._mock_db_connect(), mock.patch("builtins.print"):
            stats = self.rfp._save_to_database(eval_result)

        # ── 返回契约检查 ──
        self.assertIsInstance(stats, dict, "必须返回 dict")
        self.assertEqual(stats["processed"], 2)
        self.assertEqual(stats["inserted"], 1, "全新选题 → INSERT")
        self.assertEqual(stats["merged"], 1, "同 URL → MERGE")
        self.assertEqual(stats["skipped"], 0)
        self.assertNotEqual(stats["inserted"], 2,
                            "不应返回 len(topics)=2")

        # ── 数据库最终状态检查 ──
        self.assertEqual(self._count_rows(), 2, "应共 2 条记录")
        seed = self._get_seed_row()
        self.assertEqual(seed["heat_score"], 92,
                         "种子记录 heat_score 应被 MERGE 更新为 92")

        # 验证新记录存在
        conn = sqlite3.connect(self.db_path)
        new_row = conn.execute(
            "SELECT * FROM hot_topics WHERE source_url = ?",
            ("http://new.example.com/x",)
        ).fetchone()
        conn.close()
        self.assertIsNotNone(new_row, "新记录应存在")
        self.assertEqual(new_row[1], "全新选题")  # title is column 1

    # ── 场景 2: 空 topics → 全零统计，不写库 ──
    def test_empty_topics_zero_stats_no_db_write(self):
        """_save_to_database({"topics": []}) 返回完整零统计，不执行 DB 写入。"""
        initial_count = self._count_rows()
        self.assertEqual(initial_count, 1, "setup 后应只有种子 1 条")

        with self._mock_db_connect(), mock.patch("builtins.print"):
            stats = self.rfp._save_to_database({"topics": []})

        self.assertEqual(stats["input_total"], 0)
        self.assertEqual(stats["processed"], 0)
        self.assertEqual(stats["remaining_unprocessed"], 0)
        self.assertIsNone(stats["target_reached"])
        self.assertEqual(stats["inserted"], 0)
        self.assertEqual(stats["merged"], 0)
        self.assertEqual(self._count_rows(), initial_count,
                         "空 topics 不应写入任何记录")


# ══════════════════════════════════════════════════════════════
# Part F: _save_to_database() 返回契约校验
# ══════════════════════════════════════════════════════════════
class TestSaveToDatabaseContract(unittest.TestCase):
    """验证 _save_to_database() 对 save_topics 返回值的契约校验。

    不关心数据库实际写入，只验证契约失败时抛出 RuntimeError。
    """

    def setUp(self):
        rfp_scripts = str(ROOT.parent / "scripts")
        sys.path.insert(0, rfp_scripts)
        import run_full_pipeline as _rfp
        self.rfp = _rfp

    def _make_eval(self):
        """构造一个最小的 eval_result，触发 save_topics 调用。"""
        return {
            "topics": [
                {"title": "某选题", "source_url": "http://x.com/t",
                 "heat_score": 80, "source": "s", "summary": "sum",
                 "topic_reason": "r", "angles": ["a"], "keywords": ["k"],
                 "category": "市场热点", "event_date": "2026-07-09",
                 "level": "A", "pain_point": "", "score_detail": {}},
            ],
            "today": "2026-07-09",
        }

    def test_save_topics_returns_none_raises_runtime_error(self):
        """save_topics 返回 None → RuntimeError，错误信息指出 contract 无效。"""
        with mock.patch.object(st, "save_topics", return_value=None), \
             mock.patch("builtins.print"):
            with self.assertRaises(RuntimeError) as ctx:
                self.rfp._save_to_database(self._make_eval())
        msg = str(ctx.exception)
        self.assertIn("NoneType", msg,
                      "错误信息应指出返回类型")
        self.assertIn("contract", msg.lower(),
                      "错误信息应提及 stats contract")

    def test_save_topics_returns_non_dict_raises_runtime_error(self):
        """save_topics 返回非 dict（如 int）→ RuntimeError。"""
        with mock.patch.object(st, "save_topics", return_value=42), \
             mock.patch("builtins.print"):
            with self.assertRaises(RuntimeError) as ctx:
                self.rfp._save_to_database(self._make_eval())
        msg = str(ctx.exception)
        self.assertIn("int", msg,
                      "错误信息应指出返回类型为 int")

    def test_save_topics_returns_missing_keys_raises_runtime_error(self):
        """save_topics 返回缺字段 dict → RuntimeError，错误信息列出缺失字段。"""
        bad_stats = {"processed": 1, "inserted": 1}  # 缺 5 个字段
        with mock.patch.object(st, "save_topics", return_value=bad_stats), \
             mock.patch("builtins.print"):
            with self.assertRaises(RuntimeError) as ctx:
                self.rfp._save_to_database(self._make_eval())
        msg = str(ctx.exception)
        self.assertIn("missing", msg.lower(),
                      "错误信息应指出缺字段")
        self.assertIn("merged", msg,
                      "错误信息应列出缺失的 merged")
        self.assertIn("skipped", msg,
                      "错误信息应列出缺失的 skipped")

    def test_save_topics_returns_empty_dict_raises_runtime_error(self):
        """save_topics 返回空 dict → RuntimeError（所有字段缺失）。"""
        with mock.patch.object(st, "save_topics", return_value={}), \
             mock.patch("builtins.print"):
            with self.assertRaises(RuntimeError) as ctx:
                self.rfp._save_to_database(self._make_eval())
        msg = str(ctx.exception)
        self.assertIn("missing", msg.lower())

    def test_valid_stats_passes_contract(self):
        """合法 stats dict 应通过契约校验，正常返回。"""
        valid = {
            "input_total": 1, "processed": 1, "remaining_unprocessed": 0,
            "target_new": None, "target_reached": None,
            "inserted": 1, "merged": 0,
            "skipped": 0, "warned": 0, "rejected": 0, "untrusted": 0,
        }
        with mock.patch.object(st, "save_topics", return_value=valid), \
             mock.patch("builtins.print"):
            stats = self.rfp._save_to_database(self._make_eval())
        self.assertEqual(stats, valid)


if __name__ == "__main__":
    unittest.main(verbosity=2)
