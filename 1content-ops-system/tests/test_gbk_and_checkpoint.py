#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_gbk_and_checkpoint.py — GBK 终端安全打印 + 入库前 checkpoint 验证
=========================================================================

覆盖:
  Part A — save_topics GBK 安全打印（基本）:
    A1. target_reached=True 时 GBK/cp936 stdout 不抛 UnicodeEncodeError
    A2. target_reached=False 时 GBK/cp936 stdout 不抛 UnicodeEncodeError
    A3. 正常情况下 stats 正常返回（不受 GBK fallback 影响）

  Part A2 — save_topics GBK 安全打印（emoji / 特殊 Unicode）:
    A2-1. 标题含 emoji 的 INSERT 路径在 GBK stdout 下不崩溃
    A2-2. 标题含 emoji 的 MERGE 路径在 GBK stdout 下不崩溃
    A2-3. 标题含 emoji 的 REJECT-OWN 路径在 GBK stdout 下不崩溃

  Part A3 — 静态检查：save_topics() 内无直接 print()

  Part B — run_full_pipeline 入库前 eval checkpoint:
    B1. _write_eval_checkpoint() 正确创建 checkpoint JSON
    B2. checkpoint 包含 required fields（topics, capacity_profile, target_new）
    B3. checkpoint 保存 topic 内容完整

  Part C — _save_to_database() 集成:
    C1. _save_to_database 正确调用 save_topics
    C2. 端到端：checkpoint + _save_to_database

所有测试使用临时数据库，不修改真实 content_ops.db。
"""

import inspect
import io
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

import save_topics as st
import run_full_pipeline as rfp


# ── 最小 schema ─────────────────────────────────────────────────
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
    search_date TEXT
);
"""


def _make_tmp_db():
    """创建临时 SQLite 数据库（含 hot_topics 表）。"""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    conn = sqlite3.connect(tmp.name)
    conn.executescript(_MINIMAL_SCHEMA)
    conn.commit()
    conn.close()
    return tmp.name


def _make_topic(title, source_url, heat_score=80, level="A", event_date="2026-07-09",
                category="市场热点"):
    """构造一条标准 topic dict。"""
    return {
        "title": title,
        "source_url": source_url,
        "heat_score": heat_score,
        "level": level,
        "category": category,
        "event_date": event_date,
        "published_at": event_date,
        "source": "测试来源",
        "summary": f"这是关于{title}的一篇内容足够长的测试摘要用于确保通过质量门禁检查。",
        "topic_reason": "测试理由",
        "angles": [],
        "keywords": ["AI", "GEO"],
        "pain_point": "",
        "score_detail": {"virality": 20, "timeliness": 25, "topic_heat": 15,
                         "industry_impact": 15, "commercial_value": 10,
                         "big_tech_relevance": 10, "actionability": 3, "exclusivity": 2},
    }


def _make_topic_full(title, source_url, heat_score=80, level="A",
                     event_date="2026-07-09", category="市场热点",
                     source="测试来源", event_subject="", event_object="",
                     event_action=""):
    """构造一条含事件指纹字段的 topic dict。"""
    return {
        "title": title,
        "source_url": source_url,
        "heat_score": heat_score,
        "level": level,
        "category": category,
        "event_date": event_date,
        "published_at": event_date,
        "source": source,
        "summary": f"这是关于{title}的一篇内容足够长的测试摘要用于确保通过质量门禁检查。",
        "topic_reason": "测试理由",
        "angles": [],
        "keywords": ["AI", "GEO"],
        "pain_point": "",
        "event_subject": event_subject,
        "event_object": event_object,
        "event_action": event_action,
        "score_detail": {"virality": 20, "timeliness": 25, "topic_heat": 15,
                         "industry_impact": 15, "commercial_value": 10,
                         "big_tech_relevance": 10, "actionability": 3, "exclusivity": 2},
    }


# ═══════════════════════════════════════════════════════════════
# Part A: save_topics GBK 终端安全打印（基本）
# ═══════════════════════════════════════════════════════════════

class TestSaveTopicsGbkSafe(unittest.TestCase):
    """验证 save_topics.save_topics() 在 GBK/cp936 stdout 下不崩溃。"""

    def setUp(self):
        self.db_path = _make_tmp_db()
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

    def _save_under_encoding(self, topics, target_new, encoding):
        """在指定的 stdout encoding 下调用 save_topics.save_topics()，返回 stats。"""
        json_str = json.dumps({"topics": topics}, ensure_ascii=False)

        # 构造一个 encoding 为 gbk/cp936 的 StringIO 作为 stdout
        fake_stdout = io.TextIOWrapper(
            io.BytesIO(), encoding=encoding, errors="strict"
        )

        with mock.patch("sys.stdout", fake_stdout):
            return st.save_topics(json_str, target_new=target_new)

    # ── A1: target_reached=True 时 GBK stdout 不崩溃 ──
    def test_target_reached_gbk_stdout_no_unicode_error(self):
        """target_new=3 reached → 含 '[TARGET-REACHED]' 文本，GBK 终端不崩溃。"""
        topics = [
            _make_topic(f"选题{i}", f"http://new.com/{i}")
            for i in range(5)
        ]
        try:
            stats = self._save_under_encoding(topics, target_new=3, encoding="gbk")
        except UnicodeEncodeError as e:
            self.fail(f"GBK stdout 下不应抛 UnicodeEncodeError: {e}")

        self.assertEqual(stats["inserted"], 3)
        self.assertTrue(stats["target_reached"])
        self.assertEqual(stats["target_new"], 3)

    # ── A2: target_reached=False 时 GBK stdout 不崩溃 ──
    def test_target_shortfall_gbk_stdout_no_unicode_error(self):
        """target_new=5 insufficient → 含 '[TARGET-SHORTFALL]' 文本，GBK 终端不崩溃。"""
        topics = [
            _make_topic(f"选题{i}", f"http://new.com/{i}")
            for i in range(2)
        ]
        try:
            stats = self._save_under_encoding(topics, target_new=5, encoding="gbk")
        except UnicodeEncodeError as e:
            self.fail(f"GBK stdout 下不应抛 UnicodeEncodeError: {e}")

        self.assertEqual(stats["inserted"], 2)
        self.assertFalse(stats["target_reached"])
        self.assertEqual(stats["target_new"], 5)

    # ── A3: cp936 (Windows 简体中文) 同样安全 ──
    def test_target_reached_cp936_stdout_no_unicode_error(self):
        """cp936 是 Windows 常用中文编码，应与 gbk 同样安全。"""
        topics = [
            _make_topic(f"选题{i}", f"http://new.com/{i}")
            for i in range(4)
        ]
        try:
            stats = self._save_under_encoding(topics, target_new=2, encoding="cp936")
        except UnicodeEncodeError as e:
            self.fail(f"cp936 stdout 下不应抛 UnicodeEncodeError: {e}")

        self.assertEqual(stats["inserted"], 2)
        self.assertTrue(stats["target_reached"])

    # ── A4: 无 target_new 时 GBK stdout 不崩溃 ──
    def test_no_target_gbk_stdout_no_unicode_error(self):
        """target_new=None（普通模式），GBK 终端不崩溃。"""
        topics = [
            _make_topic(f"选题{i}", f"http://new.com/{i}")
            for i in range(3)
        ]
        try:
            stats = self._save_under_encoding(topics, target_new=None, encoding="gbk")
        except UnicodeEncodeError as e:
            self.fail(f"GBK stdout (无 target_new) 不应抛 UnicodeEncodeError: {e}")

        self.assertEqual(stats["inserted"], 3)
        self.assertIsNone(stats["target_reached"])
        self.assertIsNone(stats["target_new"])

    # ── A5: stats contract 不受影响 ──
    def test_stats_contract_intact_under_gbk(self):
        """GBK 终端下 stats 必须包含所有 required keys。"""
        topics = [
            _make_topic(f"选题{i}", f"http://new.com/{i}")
            for i in range(3)
        ]
        stats = self._save_under_encoding(topics, target_new=2, encoding="gbk")

        required_keys = [
            "input_total", "processed", "remaining_unprocessed",
            "target_new", "target_reached",
            "inserted", "merged", "skipped",
            "warned", "rejected", "untrusted",
        ]
        for key in required_keys:
            self.assertIn(key, stats, f"stats 必须包含 '{key}'")
        self.assertEqual(stats["processed"], 2)
        self.assertEqual(
            stats["processed"],
            stats["inserted"] + stats["merged"] + stats["skipped"] + stats["rejected"],
            "processed 不变量应保持不变"
        )


# ═══════════════════════════════════════════════════════════════
# Part A2: save_topics GBK 安全打印（emoji / 特殊 Unicode）
# ═══════════════════════════════════════════════════════════════

class TestSaveTopicsGbkEmoji(unittest.TestCase):
    """验证标题含 emoji / 特殊 Unicode 字符时，各日志路径在 GBK 下不崩溃。"""

    def setUp(self):
        self.db_path = _make_tmp_db()
        self._real_connect = sqlite3.connect

        def _redirect_connect(path, *a, **k):
            return self._real_connect(self.db_path, *a, **k)

        self._connect_patcher = mock.patch.object(
            st.sqlite3, "connect",
            side_effect=_redirect_connect,
        )
        self._connect_patcher.start()

    def tearDown(self):
        self._connect_patcher.stop()
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def _save_under_gbk(self, topics, target_new=None):
        """在 GBK strict stdout 下调用 save_topics，返回 stats。"""
        json_str = json.dumps({"topics": topics}, ensure_ascii=False)
        fake_stdout = io.TextIOWrapper(
            io.BytesIO(), encoding="gbk", errors="strict"
        )
        with mock.patch("sys.stdout", fake_stdout):
            return st.save_topics(json_str, target_new=target_new)

    # ── A2-1: INSERT 路径，标题含 emoji ──
    def test_insert_emoji_title_gbk_no_crash(self):
        """INSERT 日志含 emoji 标题（如 🔥），GBK stdout 不崩溃且正常返回 stats。"""
        topics = [
            _make_topic(f"🔥 选题{i} — AI 大模型突破 🚀", f"http://insert-emoji.com/{i}")
            for i in range(3)
        ]
        try:
            stats = self._save_under_gbk(topics, target_new=3)
        except UnicodeEncodeError as e:
            self.fail(f"INSERT + emoji 在 GBK stdout 下不应崩溃: {e}")

        self.assertEqual(stats["inserted"], 3)
        self.assertEqual(stats["input_total"], 3)

    # ── A2-2: MERGE 路径，标题含 emoji ──
    def test_merge_emoji_title_gbk_no_crash(self):
        """MERGE 日志含 emoji 标题，GBK stdout 不崩溃且正常返回 stats。

        预写入一条同 source_url 的记录，再传入含 emoji 标题的同 URL topic，
        find_existing_event 通过 source_url_exact 匹配 → MERGE 路径。
        """
        pre_url = "http://merge-emoji.com/shared"

        # 预写入一条记录（普通标题）
        conn = self._real_connect(self.db_path)
        conn.execute("""
            INSERT INTO hot_topics (title, source_url, source, heat_score,
                event_key, event_subject, event_object, event_action)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, ("普通选题", pre_url, "测试来源", 80,
              "key:subj|obj|act", "subj", "obj", "act"))
        conn.commit()
        conn.close()

        # 传入含 emoji 标题的同 URL topic → MERGE
        topics = [
            _make_topic("🎯 同一事件新报道 — 深度解读 💡", pre_url,
                        heat_score=85, event_date="2026-07-09"),
        ]
        try:
            stats = self._save_under_gbk(topics, target_new=None)
        except UnicodeEncodeError as e:
            self.fail(f"MERGE + emoji 在 GBK stdout 下不应崩溃: {e}")

        self.assertEqual(stats["merged"], 1)
        self.assertEqual(stats["inserted"], 0)

    # ── A2-3: REJECT-OWN 路径，标题含 emoji ──
    def test_reject_own_emoji_title_gbk_no_crash(self):
        """REJECT-OWN 日志含 emoji 标题，GBK stdout 不崩溃且正常返回 stats。"""
        topics = [
            _make_topic("😱 模力指数独家爆料 — 行业地震 ⚡", "http://reject-emoji.com/1"),
        ]
        try:
            stats = self._save_under_gbk(topics, target_new=None)
        except UnicodeEncodeError as e:
            self.fail(f"REJECT-OWN + emoji 在 GBK stdout 下不应崩溃: {e}")

        self.assertEqual(stats["rejected"], 1)
        self.assertEqual(stats["inserted"], 0)

    # ── A2-4: DEDUP-UNTRUSTED 路径 + URL skip，标题含 emoji ──
    def test_untrusted_then_skip_emoji_title_gbk_no_crash(self):
        """DEDUP-UNTRUSTED 或 URL skip 日志含 emoji 标题，GBK 不崩溃。

        通过 mock find_existing_event 返回不可信匹配 + URL 已存在，
        触发 DEDUP-UNTRUSTED print → fall through → URL skip print。
        """
        pre_url = "http://skip-emoji.com/exists"

        # 预写入一条记录（同 URL）
        conn = self._real_connect(self.db_path)
        conn.execute("""
            INSERT INTO hot_topics (title, source_url, source, heat_score)
            VALUES (?, ?, ?, ?)
        """, ("已存在选题", pre_url, "测试来源", 80))
        conn.commit()
        conn.close()

        # Mock find_existing_event 返回不可信匹配（match_method="" confidence=0）
        untrusted_match = {
            "id": 1,
            "title": "已存在选题",
            "source_url": pre_url,
            "source": "测试来源",
            "heat_score": 80,
            "level": "A",
            "category": "市场热点",
            "published_at": "2026-07-09",
            "summary": "",
            "topic_reason": "",
            "angles": "[]",
            "keywords": "[]",
            "pain_point": "",
            "event_key": "",
            "event_subject": "",
            "event_object": "",
            "event_action": "",
            "event_delta": "",
            "event_stage": "",
            "canonical_title": "",
            "dedup_confidence": None,
            "dedup_reason": None,
            "supporting_sources": "",
            "search_date": "2026-07-09",
            "score_detail": "{}",
            "fetched_at": "2026-07-09",
            "_match_method": "",
            "_confidence": 0.0,
        }

        with mock.patch.object(st, "find_existing_event",
                               return_value=untrusted_match):
            topics = [
                _make_topic("🎭 重复选题 — 不可信匹配测试 💥", pre_url),
            ]
            try:
                stats = self._save_under_gbk(topics, target_new=None)
            except UnicodeEncodeError as e:
                self.fail(f"DEDUP-UNTRUSTED + URL skip + emoji 在 GBK 下不应崩溃: {e}")

        # untrusted match → fall through → URL exists → skipped
        self.assertEqual(stats["untrusted"], 1)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(stats["inserted"], 0)


# ═══════════════════════════════════════════════════════════════
# Part A3: 静态检查 — save_topics() 内无直接 print()
# ═══════════════════════════════════════════════════════════════

class TestSaveTopicsNoDirectPrint(unittest.TestCase):
    """静态验证 save_topics() 函数体内所有输出统一走 _safe_print。"""

    def test_save_topics_has_no_direct_print(self):
        """save_topics() 函数体内不应存在直接的 print( 调用，应全部走 _safe_print(。

        通过 inspect.getsource() 获取源码，排除注释/文档字符串后，
        检查是否还有裸 print( 调用。
        """
        source = inspect.getsource(st.save_topics)

        # 按行检查，排除注释和文档字符串
        lines = source.split("\n")
        bare_print_lines = []
        in_docstring = False
        for lineno, line in enumerate(lines, start=1):
            stripped = line.strip()

            # 跳过空行
            if not stripped:
                continue
            # 跳过注释行
            if stripped.startswith("#"):
                continue
            # 跳过文档字符串
            if stripped.startswith('"""') or stripped.startswith("'''"):
                in_docstring = not in_docstring
                continue
            if in_docstring:
                continue

            # 检查是否直接调用 print(（而不是 _safe_print(）
            if stripped.startswith("print("):
                bare_print_lines.append(f"  line {lineno}: {stripped[:80]}")

        self.assertEqual(
            len(bare_print_lines), 0,
            "save_topics() 内不应有直接 print( 调用，应全部走 _safe_print(。"
            f" 发现 {len(bare_print_lines)} 处:\n" + "\n".join(bare_print_lines)
        )

    def test_safe_print_function_exists(self):
        """_safe_print 函数必须存在于 save_topics 模块中。"""
        self.assertTrue(hasattr(st, "_safe_print"),
                        "save_topics 模块必须定义 _safe_print 函数")
        self.assertTrue(callable(st._safe_print),
                        "_safe_print 必须是可调用的")


# ═══════════════════════════════════════════════════════════════
# Part B: 入库前 eval checkpoint
# ═══════════════════════════════════════════════════════════════

class TestEvalCheckpoint(unittest.TestCase):
    """验证 _write_eval_checkpoint() 的写入行为和结构。"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        # Mock OUTPUT_DIR 到临时目录
        self._output_patcher = mock.patch.object(
            rfp, "OUTPUT_DIR", Path(self.tmpdir)
        )
        self._output_patcher.start()

    def tearDown(self):
        self._output_patcher.stop()
        for f in Path(self.tmpdir).glob("*"):
            f.unlink()
        os.rmdir(self.tmpdir)

    def _make_eval_result(self, topics_count=5):
        """构造一个最小 eval_result 用于 checkpoint 测试。"""
        topics = [
            {
                "title": f"选题{i}",
                "source_url": f"http://example.com/{i}",
                "source": "测试来源",
                "heat_score": 80 + i,
                "level": "A",
                "category": "市场热点",
                "summary": f"摘要{i}",
                "keywords": ["AI"],
                "event_date": "2026-07-09",
                "topic_reason": "理由",
                "angles": ["角度1"],
                "pain_point": "",
            }
            for i in range(topics_count)
        ]
        return {"topics": topics, "today": "2026-07-09"}

    # ── B1: checkpoint 文件被正确创建 ──
    def test_checkpoint_file_created(self):
        """_write_eval_checkpoint() 应创建 checkpoint JSON 文件。"""
        eval_result = self._make_eval_result(3)
        capacity = {"max_candidates": 150, "per_batch_min": 8, "per_batch_max": 10, "final_limit": 70}

        rfp._write_eval_checkpoint(eval_result, capacity, target_new=50,
                                   today="2026-07-09", suffix="")

        expected_name = "eval_checkpoint_pre_save_2026-07-09.json"
        checkpoint_path = Path(self.tmpdir) / expected_name
        self.assertTrue(checkpoint_path.exists(),
                        f"checkpoint 文件应存在: {checkpoint_path}")

    # ── B2: checkpoint 结构完整性 ──
    def test_checkpoint_contains_required_fields(self):
        """checkpoint JSON 必须包含所有必需字段。"""
        eval_result = self._make_eval_result(3)
        capacity = {"max_candidates": 150, "per_batch_min": 8, "per_batch_max": 10, "final_limit": 70}

        rfp._write_eval_checkpoint(eval_result, capacity, target_new=50,
                                   today="2026-07-09", suffix="_evening")

        expected_name = "eval_checkpoint_pre_save_2026-07-09_evening.json"
        checkpoint_path = Path(self.tmpdir) / expected_name

        with open(checkpoint_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        self.assertEqual(data["checkpoint_type"], "pre_save")
        self.assertEqual(data["today"], "2026-07-09")
        self.assertEqual(data["target_new"], 50)
        self.assertEqual(data["capacity_profile"], capacity)
        self.assertEqual(data["topics_count"], 3)
        self.assertEqual(len(data["topics"]), 3)
        self.assertIn("written_at", data)

    # ── B3: topics 内容完整保存 ──
    def test_checkpoint_preserves_topic_content(self):
        """checkpoint 中的 topics 应与输入一致。"""
        eval_result = self._make_eval_result(2)
        capacity = {"max_candidates": 80, "per_batch_min": 3, "per_batch_max": 5, "final_limit": 20}

        rfp._write_eval_checkpoint(eval_result, capacity, target_new=None,
                                   today="2026-07-09", suffix="")

        expected_name = "eval_checkpoint_pre_save_2026-07-09.json"
        checkpoint_path = Path(self.tmpdir) / expected_name

        with open(checkpoint_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        self.assertEqual(data["topics"][0]["title"], "选题0")
        self.assertEqual(data["topics"][0]["heat_score"], 80)
        self.assertEqual(data["topics"][1]["title"], "选题1")
        self.assertEqual(data["topics"][1]["heat_score"], 81)


# ═══════════════════════════════════════════════════════════════
# Part C: _save_to_database() 集成
# ═══════════════════════════════════════════════════════════════

class TestCheckpointBeforeSaveToDatabase(unittest.TestCase):
    """验证 _save_to_database 的行为。

    注意：_write_eval_checkpoint 由 main() 在 _save_to_database 之前显式调用，
    _save_to_database 本身不调用 _write_eval_checkpoint。
    因此本类主要验证 _save_to_database → save_topics 的集成正确性，
    以及 checkpoint + save 的端到端流程。
    """

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

        # Mock OUTPUT_DIR
        self._output_patcher = mock.patch.object(
            rfp, "OUTPUT_DIR", Path(self.tmpdir)
        )
        self._output_patcher.start()

    def tearDown(self):
        self._output_patcher.stop()
        for f in Path(self.tmpdir).glob("*"):
            f.unlink()
        os.rmdir(self.tmpdir)

    def test_save_to_database_calls_save_topics(self):
        """_save_to_database 内部正确调用 save_topics.save_topics 并返回 stats。

        原名 test_checkpoint_written_before_save_to_database，但该测试只验证了
        _save_to_database → save_topics 的调用链，并未验证 main() 中
        checkpoint-before-save 的顺序。现修正命名以准确反映测试内容。
        """
        call_order = []

        def fake_save_topics(payload, target_new=None):
            call_order.append("save_topics")
            return {
                "input_total": 1, "processed": 1, "remaining_unprocessed": 0,
                "target_new": target_new, "target_reached": True if target_new else None,
                "inserted": 1, "merged": 0,
                "skipped": 0, "warned": 0, "rejected": 0, "untrusted": 0,
            }

        with mock.patch.object(st, "save_topics", side_effect=fake_save_topics), \
             mock.patch.object(rfp, "DEEPSEEK_KEY", "fake-key"), \
             mock.patch.object(rfp, "DeepSeekClient", autospec=True), \
             mock.patch("builtins.print"):
            eval_result = {
                "topics": [
                    {"title": "测试选题", "source_url": "http://example.com/1",
                     "heat_score": 80, "source": "test", "summary": "s",
                     "topic_reason": "r", "angles": [], "keywords": [],
                     "category": "市场热点", "event_date": "2026-07-09",
                     "level": "A", "pain_point": "", "score_detail": {}},
                ],
                "today": "2026-07-09",
            }
            rfp._save_to_database(eval_result, target_new=1)
            self.assertIn("save_topics", call_order,
                          "_save_to_database 必须调用 save_topics")

    def test_real_checkpoint_created_with_save_to_database(self):
        """端到端：真实 checkpoint 写入 + _save_to_database 调用。"""
        db_path = _make_tmp_db()

        real_connect = sqlite3.connect
        def fake_connect(path, *a, **k):
            return real_connect(db_path, *a, **k)

        eval_result = {
            "topics": [
                {"title": "测试选题", "source_url": "http://example.com/1",
                 "heat_score": 80, "source": "test", "summary": "s",
                 "topic_reason": "r", "angles": [], "keywords": [],
                 "category": "市场热点", "event_date": "2026-07-09",
                 "level": "A", "pain_point": "", "score_detail": {}},
            ],
            "today": "2026-07-09",
        }
        capacity = {"max_candidates": 80, "per_batch_min": 3, "per_batch_max": 5, "final_limit": 20}

        # 写入 checkpoint（模拟 main() 中 checkpoint 先于 save 的顺序）
        rfp._write_eval_checkpoint(eval_result, capacity, target_new=1,
                                   today="2026-07-09", suffix="")

        # 验证 checkpoint 文件存在
        checkpoint_path = Path(self.tmpdir) / "eval_checkpoint_pre_save_2026-07-09.json"
        self.assertTrue(checkpoint_path.exists(),
                        f"checkpoint 应在 _save_to_database 之前存在")

        # 然后调用 _save_to_database（模拟正常流程）
        with mock.patch.object(st.sqlite3, "connect", side_effect=fake_connect), \
             mock.patch("builtins.print"):
            stats = rfp._save_to_database(eval_result, target_new=1)

        self.assertEqual(stats["inserted"], 1)
        self.assertTrue(stats["target_reached"])

        # 清理
        os.unlink(db_path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
