#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_generate_topics_save_guard.py — System A 零置信度/unknown 自动合并防线验证
================================================================================
对齐 System B 的 confidence guard 测试（tests/test_dedup_confidence_guard.py），
验证 System A 的 generate_topics.save_topics() 在匹配元数据不可信时拒绝 UPDATE，
并走安全 fallback（skip / insert）。

覆盖场景：
  1. unknown + 0                       → 不 UPDATE，落到全局 URL/标题 fallback
  2. 已知 method + confidence=0        → 不 UPDATE
  3. unknown + positive confidence     → 不 UPDATE
  4. 合法 method + positive confidence → 正常 UPDATE（合并，真实 find_existing_event 路径）
  5. 不可信匹配 + 相同 URL             → 全局 URL fallback skip，不重复插入
  6. 不可信匹配 + 不同 URL/标题        → 正常 INSERT，不丢数据
  6b. find_existing_event 返回 None 但 DB 已有相同 URL → 全局 URL fallback skip
  6c. 不可信记录 A(URL_A) 但 DB 另一条 B 已有 incoming URL → 全局 URL fallback skip
  7. inserted/merged/skipped/errors/filtered 返回统计正确（混合批）

所有测试使用临时数据库，不修改真实 content_ops.db，不调用搜索或 LLM API。
"""
import os
import sys
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from datetime import datetime
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate_topics as gt

# 基础 schema（与 scripts/test_generate_topics_batch.py 的 TestDbSaveIntegration 一致；
# dedup 列由 ensure_dedup_schema 在 save_topics 内自动补齐）。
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


def _make_topic(title, heat=80, track="track1", url="", source="测试来源", level="A",
                summary="", angles=None, keywords=None, topic_reason="x", event_date=""):
    return {
        "title": title,
        "heat_score": heat,
        "level": level,
        "track": track,
        "source_url": url,
        "source": source,
        "summary": summary or ("这是一个内容足够长的测试摘要用于确保通过质量门禁检查 " + title),
        "angles": angles if angles is not None else [f"角度:{title}"],
        "keywords": keywords if keywords is not None else ["GEO", "AI"],
        "topic_reason": topic_reason,
        "event_date": event_date,
        "category": "市场热点" if track == "track1" else "行业选题",
        "score_detail": {"virality": 20, "timeliness": 25, "topic_heat": 15,
                         "industry_impact": 15, "commercial_value": 10,
                         "big_tech_relevance": 10, "actionability": 3, "exclusivity": 2},
    }


class TestGenerateTopicsSaveGuard(unittest.TestCase):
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

    # ── 辅助 ──
    def _insert_seed(self, **kwargs):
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

    def _call_save_topics(self, topics, find_side_effect=None):
        """重定向 sqlite 连接到临时库并（可选）mock find_existing_event。"""
        real_connect = sqlite3.connect

        def _fake_connect(path, *a, **k):
            return real_connect(self.db_path, *a, **k)

        with mock.patch.object(gt.sqlite3, "connect", side_effect=_fake_connect), \
             mock.patch("builtins.print") as mp:
            if find_side_effect is not None:
                with mock.patch.object(gt, "find_existing_event", side_effect=find_side_effect):
                    stats = gt.save_topics(topics, self.fetched, self.today)
            else:
                stats = gt.save_topics(topics, self.fetched, self.today)
            return stats, mp

    def _get_row(self, topic_id):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM hot_topics WHERE id=?", (topic_id,)).fetchone()
        conn.close()
        return dict(row) if row else None

    def _count_rows(self):
        conn = sqlite3.connect(self.db_path)
        n = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        conn.close()
        return n

    def _seed_row_dict(self, seed_id, match_method, confidence, source_url):
        """构造 find_existing_event 应返回的不可信/可信记录 dict。"""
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
            "event_object": "",
            "event_action": "",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            "_match_method": match_method,
            "_confidence": confidence,
        }

    # ════════════════════════════════════════════════════════════
    # 场景 1: 合法 method + positive confidence → 正常 UPDATE（真实路径）
    # ════════════════════════════════════════════════════════════
    def test_trusted_match_allows_update(self):
        """source_url 相同 → find_existing_event 真实返回 source_url_exact/1.0 → UPDATE。"""
        seed_id = self._insert_seed(
            title="OpenAI 发布 GPT-5", source_url="http://a.com/gpt5", heat_score=80)
        topic = _make_topic("OpenAI 发布 GPT-5（更新版）", heat=92,
                            url="http://a.com/gpt5", source="", keywords=["GEO", "AI", "OpenAI"])
        stats, mp = self._call_save_topics([topic])

        self.assertEqual(stats[1], 1, "应走到 UPDATE 合并分支 (merged=1)")
        self.assertEqual(stats[0], 0, "不应新增 (inserted=0)")
        self.assertEqual(self._count_rows(), 1, "应只有 1 条记录（合并，非新增）")
        row = self._get_row(seed_id)
        self.assertEqual(row["heat_score"], 92, "heat_score 应被更新为 92")
        self.assertIn("source_url_exact", row["dedup_reason"] or "",
                      "dedup_reason 应包含 source_url_exact")
        # 信任路径不应有 [DEDUP-UNTRUSTED]
        untrusted = [c for c in mp.call_args_list if "DEDUP-UNTRUSTED" in str(c)]
        self.assertEqual(len(untrusted), 0, "可信匹配不应输出 [DEDUP-UNTRUSTED]")

    # ════════════════════════════════════════════════════════════
    # 场景 2: unknown + 0 → 不 UPDATE
    # ════════════════════════════════════════════════════════════
    def test_unknown_method_zero_confidence_no_update(self):
        seed_id = self._insert_seed(
            title="种子标题", source_url="http://seed.example.com/article/1", heat_score=80)
        topic = _make_topic("新选题", heat=90, url="http://different.example.com/other")

        def fake_find(conn, topic_dict):
            return self._seed_row_dict(seed_id, "unknown", 0.0, "http://seed.example.com/article/1")

        stats, mp = self._call_save_topics([topic], find_side_effect=fake_find)

        # 不可信 + URL 不同（种子 URL 与 topic URL 不同）→ INSERT 新记录
        self.assertEqual(stats[0], 1, "不可信匹配 + URL 不同 → INSERT (inserted=1)")
        self.assertEqual(stats[1], 0, "不应合并 (merged=0)")
        self.assertEqual(self._count_rows(), 2, "应共 2 条（种子 + 新）")
        row = self._get_row(seed_id)
        self.assertEqual(row["heat_score"], 80, "种子记录的 heat_score 不应被修改")
        untrusted = [c for c in mp.call_args_list if "DEDUP-UNTRUSTED" in str(c)]
        self.assertTrue(len(untrusted) > 0, "应输出 [DEDUP-UNTRUSTED] 警告")

    # ════════════════════════════════════════════════════════════
    # 场景 3: 已知 method 但 confidence=0 → 不 UPDATE
    # ════════════════════════════════════════════════════════════
    def test_known_method_zero_confidence_no_update(self):
        seed_id = self._insert_seed(heat_score=80)
        topic = _make_topic("新选题", heat=90, url="http://different.example.com/other")

        def fake_find(conn, topic_dict):
            return self._seed_row_dict(seed_id, "event_key_exact", 0.0, "http://seed.example.com/article/1")

        stats, mp = self._call_save_topics([topic], find_side_effect=fake_find)

        self.assertEqual(stats[0], 1, "known method 但 confidence=0 → INSERT")
        self.assertEqual(stats[1], 0, "不应合并")
        row = self._get_row(seed_id)
        self.assertEqual(row["heat_score"], 80, "种子记录 heat_score 不应被修改")
        untrusted = [c for c in mp.call_args_list if "DEDUP-UNTRUSTED" in str(c)]
        self.assertTrue(len(untrusted) > 0, "应输出 [DEDUP-UNTRUSTED] 警告")

    # ════════════════════════════════════════════════════════════
    # 场景 4: method=unknown 但 confidence>0 → 不 UPDATE
    # ════════════════════════════════════════════════════════════
    def test_unknown_method_positive_confidence_no_update(self):
        seed_id = self._insert_seed(heat_score=80)
        topic = _make_topic("新选题", heat=90, url="http://different.example.com/other")

        def fake_find(conn, topic_dict):
            return self._seed_row_dict(seed_id, "unknown", 0.95, "http://seed.example.com/article/1")

        stats, mp = self._call_save_topics([topic], find_side_effect=fake_find)

        self.assertEqual(stats[0], 1, "unknown method 即使 confidence>0 → INSERT")
        self.assertEqual(stats[1], 0, "不应合并")
        row = self._get_row(seed_id)
        self.assertEqual(row["heat_score"], 80, "种子记录 heat_score 不应被修改")

    # ════════════════════════════════════════════════════════════
    # 场景 5: 不可信匹配 + 相同 URL → skip，不重复插入
    # ════════════════════════════════════════════════════════════
    def test_untrusted_same_url_skips_no_duplicate(self):
        seed_id = self._insert_seed(
            title="种子标题", source_url="http://seed.example.com/article/1", heat_score=80)
        same_url = "http://seed.example.com/article/1"
        topic = _make_topic("新选题", heat=92, url=same_url)

        def fake_find(conn, topic_dict):
            # 返回的 existing 的 source_url == topic 的 url → 触发 skip 分支
            return self._seed_row_dict(seed_id, "unknown", 0.0, same_url)

        stats, mp = self._call_save_topics([topic], find_side_effect=fake_find)

        self.assertEqual(stats[2], 1, "同 URL 不可信匹配 → skipped=1")
        self.assertEqual(stats[0], 0, "不应新增")
        self.assertEqual(stats[1], 0, "不应合并")
        self.assertEqual(self._count_rows(), 1, "不应插入重复记录")
        row = self._get_row(seed_id)
        self.assertEqual(row["heat_score"], 80, "种子 heat_score 不变（未 UPDATE）")

    # ════════════════════════════════════════════════════════════
    # 场景 6: 不可信匹配 + 不同 URL/标题 → 正常 INSERT，不丢数据
    # ════════════════════════════════════════════════════════════
    def test_untrusted_diff_url_inserts_new_record(self):
        seed_id = self._insert_seed(
            title="种子标题", source_url="http://seed.example.com/article/1", heat_score=80)
        new_url = "http://completely-different.example.com/z"
        topic = _make_topic("全新独立选题", heat=88, url=new_url,
                            summary="这是一条完全不同的选题")

        def fake_find(conn, topic_dict):
            # 返回的 existing 的 source_url 与 topic 不同，且 title 也不同 → 落 INSERT
            return self._seed_row_dict(seed_id, "unknown", 0.0, "http://seed.example.com/article/1")

        stats, mp = self._call_save_topics([topic], find_side_effect=fake_find)

        self.assertEqual(stats[0], 1, "不同 URL + 不可信匹配 → INSERT (inserted=1)")
        self.assertEqual(self._count_rows(), 2, "应共 2 条")
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        new_row = conn.execute(
            "SELECT * FROM hot_topics WHERE source_url = ?", (new_url,)).fetchone()
        conn.close()
        self.assertIsNotNone(new_row, "新记录应存在")
        self.assertEqual(new_row["title"], "全新独立选题")
        self.assertEqual(new_row["heat_score"], 88)
        self.assertEqual(new_row["summary"], "这是一条完全不同的选题")

    # ════════════════════════════════════════════════════════════
    # 场景 6b: find_existing_event 返回 None，但数据库已有相同 URL
    # ════════════════════════════════════════════════════════════
    def test_no_match_but_url_exists_skips(self):
        """find_existing_event 返回 None，但数据库已有相同 URL → 全局 URL fallback skip，不 INSERT。"""
        dup_url = "http://dup.example.com/x"
        seed_id = self._insert_seed(title="已有记录", source_url=dup_url, heat_score=80)
        topic = _make_topic("新选题", heat=90, url=dup_url)

        def fake_find(conn, topic_dict):
            return None  # 模拟匹配路径遗漏该 URL

        stats, mp = self._call_save_topics([topic], find_side_effect=fake_find)

        self.assertEqual(stats[2], 1, "无匹配但 URL 已存在 → skipped=1（全局 URL fallback）")
        self.assertEqual(stats[0], 0, "不应新增")
        self.assertEqual(stats[1], 0, "不应合并")
        self.assertEqual(self._count_rows(), 1, "不应插入重复 URL 记录")
        self.assertEqual(self._get_row(seed_id)["heat_score"], 80, "种子 heat_score 不变")

    # ════════════════════════════════════════════════════════════
    # 场景 6c: 不可信匹配记录 A（URL_A），但数据库另一条 B 已有 incoming URL
    # ════════════════════════════════════════════════════════════
    def test_untrusted_record_a_but_url_in_record_b_skips(self):
        """不可信记录 A（URL_A），但数据库另一条 B 已有 incoming URL → 全局 URL fallback skip。"""
        seed_a = self._insert_seed(title="记录A", source_url="http://a.com/a", heat_score=80)
        seed_b = self._insert_seed(title="记录B", source_url="http://b.com/b", heat_score=75)
        incoming_url = "http://b.com/b"
        topic = _make_topic("新选题", heat=90, url=incoming_url)

        def fake_find(conn, topic_dict):
            # 返回不可信记录 A（其 URL 与 incoming 不同），模拟找错匹配对象
            return self._seed_row_dict(seed_a, "unknown", 0.0, "http://a.com/a")

        stats, mp = self._call_save_topics([topic], find_side_effect=fake_find)

        self.assertEqual(stats[2], 1, "不可信记录A + incoming URL 已在记录B → skipped=1")
        self.assertEqual(stats[0], 0, "不应新增")
        self.assertEqual(stats[1], 0, "不应合并")
        self.assertEqual(self._count_rows(), 2, "A、B 均不变，不插入")
        self.assertEqual(self._get_row(seed_a)["heat_score"], 80, "记录A heat_score 不变")
        self.assertEqual(self._get_row(seed_b)["heat_score"], 75, "记录B heat_score 不变")

    # ════════════════════════════════════════════════════════════
    # 场景 7: 混合批 — 统计 inserted/merged/skipped/errors/filtered 正确
    # ════════════════════════════════════════════════════════════
    def test_mixed_batch_stats_correct(self):
        seed_id = self._insert_seed(
            title="种子标题", source_url="http://seed.example.com/article/1", heat_score=80)
        seed_url = "http://seed.example.com/article/1"

        topics = [
            # 1) 可信 + 同 URL → 合并（merged=1）
            _make_topic("TRUSTED", heat=92, url=seed_url, keywords=["GEO", "AI", "OpenAI"]),
            # 2) heat<55 → 过滤（filtered=1）
            _make_topic("低分事件", heat=40, url="http://b.com"),
            # 3) 空标题 → 错误（errors=1）
            _make_topic("", heat=90, url="http://c.com"),
            # 4) 不可信 + 同 URL → skip（skipped=1）
            _make_topic("UNTRUSTED_SAME", heat=90, url=seed_url),
            # 5) 不可信 + 不同 URL/标题 → INSERT（inserted+1）
            _make_topic("UNTRUSTED_DIFF", heat=88, url="http://new.com/d"),
            # 6) 正常新选题（无匹配）→ INSERT（inserted+1）
            _make_topic("FRESH_NEW", heat=80, url="http://fresh.com/x"),
        ]

        def fake_find(conn, topic_dict):
            url = topic_dict.get("source_url") or ""
            title = topic_dict.get("title") or ""
            if title == "TRUSTED":
                return self._seed_row_dict(seed_id, "source_url_exact", 1.0, url)
            if title == "UNTRUSTED_SAME":
                return self._seed_row_dict(seed_id, "unknown", 0.0, url)
            if title == "UNTRUSTED_DIFF":
                # existing 的 URL 与 topic 不同 → 触发 INSERT fallback
                return self._seed_row_dict(seed_id, "unknown", 0.0, "http://seed.example.com/article/1")
            return None  # FRESH_NEW / 低分 / 空标题 不进入此分支（已在过滤/错误前 return）

        stats, mp = self._call_save_topics(topics, find_side_effect=fake_find)

        inserted, merged, skipped, errors, filtered = stats
        self.assertEqual(merged, 1, "merged 应为 1（TRUSTED）")
        self.assertEqual(inserted, 2, "inserted 应为 2（UNTRUSTED_DIFF + FRESH_NEW）")
        self.assertEqual(skipped, 1, "skipped 应为 1（UNTRUSTED_SAME 同 URL）")
        self.assertEqual(errors, 1, "errors 应为 1（空标题）")
        self.assertEqual(filtered, 1, "filtered 应为 1（低分）")
        self.assertEqual(self._count_rows(), 3,
                         "总记录=种子(被合并) + UNTRUSTED_DIFF + FRESH_NEW = 3")
        # 种子被可信合并更新
        self.assertEqual(self._get_row(seed_id)["heat_score"], 92)


if __name__ == "__main__":
    unittest.main(verbosity=2)
