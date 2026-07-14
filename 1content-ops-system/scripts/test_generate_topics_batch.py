#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_generate_topics_batch.py — System A Batch-Shard-Merge 单元测试
================================================================
全部使用 mock DeepSeek 响应，绝不消耗真实 API。
覆盖：py_compile、42候选拆3批、并发≤max_workers、截断仅重试该批、
单批失败其余合并、URL/标题去重、同分优先完整版、全失败不入库、最终≤50。
"""
import os
import sys
import json
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate_topics as gt


def make_topic(title, heat=80, track="track1", url="", source="", level="A",
               summary="", angles=None, keywords=None, topic_reason="x", event_date=""):
    return {
        "title": title,
        "heat_score": heat,
        "level": level,
        "track": track,
        "source_url": url,
        "source": source,
        "summary": summary or ("摘要 " + title) * 3,
        "angles": angles if angles is not None else [f"角度:{title}"],
        "keywords": keywords if keywords is not None else ["GEO", "AI"],
        "topic_reason": topic_reason,
        "event_date": event_date,
        "category": "市场热点" if track == "track1" else "行业选题",
    }


def make_candidate(title, category="市场热点", url="", content_type="event"):
    return {
        "title": title,
        "url": url,
        "snippet": "摘要 " + title,
        "_source_type": "ddgs",
        "pub_time": "2026-07-08",
        "_content_type": content_type,
        "_topic": "国内大厂" if category == "市场热点" else "行业选题+GEO核心",
        "_date_suspicious": False,
        "_freshness_signals": True,
    }


class FakeArgs:
    def __init__(self, date="2026-07-09", shift="morning",
                 batch_size=15, max_workers=5, input=None):
        self.date = date
        self.shift = shift
        self.batch_size = batch_size
        self.max_workers = max_workers
        self.input = input


def system_prompt_dummy():
    return "SYSTEM_PROMPT_DUMMY"


# ══════════════════════════════════════════════════════
# 1) 分批
# ══════════════════════════════════════════════════════
class TestDistribute(unittest.TestCase):
    def test_42_candidates_split_to_3_batches(self):
        cands = []
        cats = ["市场热点", "行业选题", "国家政策", "研报"]
        for i in range(42):
            cands.append(gt.normalize_candidate(make_candidate(f"候选{i}", category=cats[i % 4])))
        batches = gt.distribute_balanced(cands, 15)
        self.assertEqual(len(batches), 3)
        self.assertEqual([len(b) for b in batches], [15, 15, 12])
        # 总数守恒
        self.assertEqual(sum(len(b) for b in batches), 42)

    def test_single_batch_when_under_size(self):
        cands = [gt.normalize_candidate(make_candidate(f"c{i}")) for i in range(10)]
        batches = gt.distribute_balanced(cands, 15)
        self.assertEqual(len(batches), 1)

    def test_balanced_categories_across_batches(self):
        # 30 条：15 市场热点 + 15 行业选题，batch_size=15 -> 2 批
        # 轮询交错后，每批应同时含两类，不会某批全是一类
        cands = ([gt.normalize_candidate(make_candidate(f"m{i}", category="市场热点")) for i in range(15)] +
                 [gt.normalize_candidate(make_candidate(f"i{i}", category="行业选题")) for i in range(15)])
        batches = gt.distribute_balanced(cands, 15)
        self.assertEqual(len(batches), 2)
        for b in batches:
            cats = {c["category"] for c in b}
            self.assertIn("市场热点", cats)
            self.assertIn("行业选题", cats)


# ══════════════════════════════════════════════════════
# 2) 并发 & 容错
# ══════════════════════════════════════════════════════
def _parse_batch_no(user_prompt):
    m = re.search(r"第\s*(\d+)/", user_prompt)
    return int(m.group(1)) if m else 0


class TestConcurrency(unittest.TestCase):
    def test_concurrency_not_exceed_max_workers(self):
        # 3 批，max_workers=2，assert 并发活跃数 ≤ 2
        cands = [make_candidate(f"c{i}") for i in range(45)]  # -> 3 批
        tracker = gt.ConcurrencyTracker()
        active_samples = []

        def call_fn(system_prompt, user_prompt, max_tokens):
            # 模拟 API 耗时，制造重叠
            import time
            active_samples.append(tracker.active)
            time.sleep(0.08)
            bno = _parse_batch_no(user_prompt)
            return {
                "content": json.dumps({"topics": [make_topic(f"批{bno}-选题1", track="track1")]}),
                "finish_reason": "stop", "usage": {}, "error": None,
            }

        args = FakeArgs(batch_size=15, max_workers=2)
        with tempfile.TemporaryDirectory() as td:
            result = gt.run_pipeline_core(
                cands, args, system_prompt_dummy(), call_fn=call_fn,
                llm_raw_dir=td, eval_result_path=None, tracker=tracker, do_save=False)
        self.assertLessEqual(tracker.max_observed, 2)
        self.assertEqual(result["success_batches"], 3)
        self.assertEqual(result["final_count"], 3)  # 每批 1 条 track1 -> 最终 3 条(≤50)


class TestRetryAndFailure(unittest.TestCase):
    def test_truncated_batch_retried_only_that_batch(self):
        # 批#1 第一次返回截断 JSON，第二次成功；其余批一次成功
        cands = [make_candidate(f"c{i}") for i in range(45)]  # 3 批

        def call_fn(system_prompt, user_prompt, max_tokens):
            bno = _parse_batch_no(user_prompt)
            # 用闭包记录每批调用次数
            state = call_fn.state.setdefault(bno, {"n": 0})
            state["n"] += 1
            if bno == 1 and state["n"] == 1:
                # 截断：非法 JSON
                return {"content": '{"topics": [ {"title": "未闭合', "finish_reason": "length",
                        "usage": {}, "error": None}
            return {"content": json.dumps({"topics": [make_topic(f"批{bno}-选题1", track="track1")]}),
                    "finish_reason": "stop", "usage": {}, "error": None}

        call_fn.state = {}
        args = FakeArgs(batch_size=15, max_workers=5)
        with tempfile.TemporaryDirectory() as td:
            result = gt.run_pipeline_core(
                cands, args, system_prompt_dummy(), call_fn=call_fn,
                llm_raw_dir=td, eval_result_path=None, do_save=False)

            batches = {b["batch_idx"]: b for b in result["archive"]["batches"]}
            # 批#1 被重试：attempts 数 = 2
            self.assertEqual(len(batches[1]["attempts"]), 2)
            # 其余批只调用 1 次
            self.assertEqual(len(batches[2]["attempts"]), 1)
            self.assertEqual(len(batches[3]["attempts"]), 1)
            # 批#1 最终成功并进入合并
            self.assertTrue(batches[1]["ok"])
            self.assertEqual(result["final_count"], 3)
            # 断言原始响应已落盘（含 attempt_1 截断内容）
            raw_files = list(Path(td).glob("*.json"))
            self.assertTrue(any("attempt_1" in p.name for p in raw_files))

    def test_one_batch_fails_others_still_merge(self):
        # 批#2 始终失败；批#1、#3 成功 -> 最终合并包含 1、3
        cands = [make_candidate(f"c{i}") for i in range(45)]  # 3 批

        def call_fn(system_prompt, user_prompt, max_tokens):
            bno = _parse_batch_no(user_prompt)
            if bno == 2:
                return {"content": "not json at all {{{", "finish_reason": "stop",
                        "usage": {}, "error": None}
            return {"content": json.dumps({"topics": [make_topic(f"批{bno}-选题1", track="track2")]}),
                    "finish_reason": "stop", "usage": {}, "error": None}

        args = FakeArgs(batch_size=15, max_workers=5)
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(gt, "save_topics") as mock_save:
                result = gt.run_pipeline_core(
                    cands, args, system_prompt_dummy(), call_fn=call_fn,
                    llm_raw_dir=td, eval_result_path=None, do_save=True)
                # 有成功批 -> 应调用 save_topics 一次
                self.assertTrue(mock_save.called)
        self.assertEqual(result["failed_batches"], 1)
        self.assertEqual(result["success_batches"], 2)
        # 批#2 失败不影响，最终 2 条（来自批1、批3）
        self.assertEqual(result["final_count"], 2)

    def test_all_batches_fail_no_save_and_nonzero(self):
        cands = [make_candidate(f"c{i}") for i in range(45)]

        def call_fn(system_prompt, user_prompt, max_tokens):
            return {"content": "broken {{{", "finish_reason": "stop", "usage": {}, "error": None}

        args = FakeArgs(batch_size=15, max_workers=5)
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(gt, "save_topics") as mock_save:
                result = gt.run_pipeline_core(
                    cands, args, system_prompt_dummy(), call_fn=call_fn,
                    llm_raw_dir=td, eval_result_path=None, do_save=True)
                # 所有批次失败 -> 绝不入库
                self.assertFalse(mock_save.called)
        self.assertEqual(result["status"], "all_failed")
        self.assertEqual(result["final_count"], 0)


# ══════════════════════════════════════════════════════
# 3) 去重 / 选优
# ══════════════════════════════════════════════════════
class TestMergeAndSelect(unittest.TestCase):
    def test_url_and_title_dedup(self):
        # 同 URL 直接合并；中等相似(0.5-0.75)但事件指纹不同则保持独立（不误并）
        topics = [
            make_topic("OpenAI 发布 GPT-5", heat=90, url="http://a.com", track="track1"),
            make_topic("OpenAI 发布 GPT-5 评测", heat=80, url="http://a.com", track="track1"),  # 同 URL
            make_topic("OpenAI 发布 GPT-5 全新模型", heat=85, url="", track="track1"),          # 相似0.737, 指纹不同
            make_topic("Google 发布 Gemini", heat=70, url="http://b.com", track="track1"),
        ]
        out = gt.merge_results(topics)
        # 期望 3 条：A(合并B)、C(独立)、D(独立) —— C 不应被误并进 A
        self.assertEqual(len(out), 3)
        titles = {t["title"] for t in out}
        self.assertIn("OpenAI 发布 GPT-5", titles)
        self.assertIn("OpenAI 发布 GPT-5 全新模型", titles)   # 未被过度合并
        self.assertIn("Google 发布 Gemini", titles)

    def test_high_similarity_title_merge(self):
        # 相似度 >= 0.75 即使 URL 不同也直接合并为同事件
        topics = [
            make_topic("OpenAI 发布 GPT-5", heat=90, url="http://a.com", track="track1"),
            make_topic("OpenAI 发布 GPT-5 评测", heat=80, url="http://other.com", track="track1"),
        ]
        out = gt.merge_results(topics)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["title"], "OpenAI 发布 GPT-5")

    def test_medium_similarity_not_overmerge(self):
        # 0.5 <= 相似度 < 0.75 且事件指纹不同 → 保持独立（交给后续复核）
        topics = [
            make_topic("OpenAI 发布 GPT-5", heat=90, url="http://a.com", track="track1"),
            make_topic("OpenAI 发布 GPT-5 全新模型", heat=85, url="http://c.com", track="track1"),
        ]
        out = gt.merge_results(topics)
        self.assertEqual(len(out), 2)

    def test_same_score_prefer_complete(self):
        complete = make_topic("同分选题", heat=80, url="http://x.com",
                              summary="完整摘要" * 10, angles=["a1", "a2"],
                              keywords=["k1", "k2"])
        sparse = make_topic("同分选题", heat=80, url="http://x.com",
                            summary="", angles=[], keywords=[])
        # 即便 sparse 先到，_pick_better 也应选出 complete
        self.assertIs(gt._pick_better(sparse, complete), complete)
        self.assertIs(gt._pick_better(complete, sparse), complete)
        # 通过 merge_results 验证：顺序为 [sparse, complete]，最终保留 complete
        out = gt.merge_results([sparse, complete])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["summary"], complete["summary"])

    def test_final_not_exceed_50(self):
        # 造 80 条（40 track1 + 40 track2），最终应 ≤ 50
        topics = ([make_topic(f"T1-{i}", heat=100 - i, track="track1",
                              url=f"http://t1-{i}.com") for i in range(40)] +
                  [make_topic(f"T2-{i}", heat=100 - i, track="track2",
                              url=f"http://t2-{i}.com") for i in range(40)])
        final = gt.select_final(topics)
        self.assertLessEqual(len(final), 50)
        self.assertEqual(len(final), 50)
        # 轨道配额满足（素材充足时）
        t1 = sum(1 for t in final if gt._normalize_track(t) == "track1")
        t2 = sum(1 for t in final if gt._normalize_track(t) == "track2")
        self.assertGreaterEqual(t1, 5)
        self.assertGreaterEqual(t2, 4)

    def test_final_no_fabricate_when_insufficient(self):
        # 只有 2 条 track1、1 条 track2 -> 不伪造，取全部 3 条
        topics = [make_topic("a", track="track1", heat=88, url="u1"),
                  make_topic("b", track="track1", heat=70, url="u2"),
                  make_topic("c", track="track2", heat=72, url="u3")]
        final = gt.select_final(topics)
        self.assertEqual(len(final), 3)


# ══════════════════════════════════════════════════════
# 4) recover（topic 匹配回原始候选回填 source_url）
# ══════════════════════════════════════════════════════
class TestRecover(unittest.TestCase):
    def test_recover_source_url_from_candidate(self):
        cands = [make_candidate("豆包 AI 搜索优化指南", url="http://real.com/x") for _ in range(1)]
        # LLM 返回的 topic 丢了 source_url
        topics = [{"title": "豆包 AI 搜索优化指南", "source_url": "",
                   "event_date": "2026-07-09", "heat_score": 80}]
        gt.recover_candidate_data(topics, cands)
        self.assertEqual(topics[0]["source_url"], "http://real.com/x")

    def test_recover_event_date_from_candidate(self):
        cands = [make_candidate("某事件", url="http://e.com", content_type="event") for _ in range(1)]
        # 候选 pub_time=2026-07-08；LLM 把 event_date 写成 null
        topics = [{"title": "某事件", "source_url": "http://e.com",
                   "event_date": "null", "heat_score": 80}]
        gt.recover_candidate_data(topics, cands)
        self.assertEqual(topics[0]["event_date"], "2026-07-08")

    def test_recover_source_from_source_type(self):
        # 候选 dict 以 "source_type" 键存储来源类型（非 "_source_type"）
        raw = make_candidate("豆包 AI 搜索优化指南", url="http://real.com/x")
        cands = [gt.normalize_candidate(raw)]  # 归一化后存于 "source_type"
        # 账号为空时，source 应回退为 source_type（'ddgs'）
        topics = [{"title": "豆包 AI 搜索优化指南", "source_url": "",
                   "event_date": "2026-07-09", "heat_score": 80}]
        gt.recover_candidate_data(topics, cands)
        self.assertEqual(topics[0]["source"], "ddgs")  # 修复：读取键名 source_type


# ══════════════════════════════════════════════════════
# 5) 数据库入库集成测试（验证 P0: UPDATE 缺 keywords 参数 / 入库统计 / source 回填）
# ══════════════════════════════════════════════════════
class TestDbSaveIntegration(unittest.TestCase):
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

    def _make_tmp_db(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        conn = sqlite3.connect(tmp.name)
        conn.execute(self.BASE_SCHEMA)
        conn.commit()
        conn.close()
        return tmp.name

    def test_update_branch_records_keywords_and_heat(self):
        # 重定向 save_topics 的 sqlite 连接到临时库，验证 UPDATE 分支（P0 修复）
        db_path = self._make_tmp_db()
        try:
            conn = sqlite3.connect(db_path)
            # 已存在一条同 URL 记录（heat 80，keywords 为空，supporting_sources 为合法 JSON 字符串）
            conn.execute(
                "INSERT INTO hot_topics (id, title, heat_score, level, source, source_url, keywords, supporting_sources) "
                "VALUES (1, 'OpenAI 发布 GPT-5', 80, 'A', 'old', 'http://a.com', NULL, '[\"http://seed.com\"]')")
            conn.commit()
            conn.close()

            real_connect = sqlite3.connect
            with mock.patch.object(gt.sqlite3, "connect",
                                   side_effect=lambda *a, **k: real_connect(db_path)):
                topics = [make_topic("OpenAI 发布 GPT-5", heat=92, url="http://a.com",
                                     source="", keywords=["GEO", "AI", "OpenAI"])]
                stats = gt.save_topics(topics, "2026-07-09T00:00:00.000000",
                                       datetime(2026, 7, 9))

            conn = sqlite3.connect(db_path)
            row = conn.execute(
                "SELECT title, heat_score, keywords, source, supporting_sources "
                "FROM hot_topics WHERE id=1").fetchone()
            conn.close()

            self.assertEqual(stats[1], 1, "应走到 UPDATE 合并分支")
            self.assertEqual(row[1], 92, "heat_score 应被更新")
            self.assertEqual(row[0], "OpenAI 发布 GPT-5")
            self.assertIsNotNone(row[2], "P0 修复：keywords 列应被写入（不再缺参报错）")
            self.assertIn("GEO", row[2])
            # supporting_sources 应为合法 JSON 数组（不被重复 json.dumps 编码为转义字符串）。
            # 双重编码时该列会以 '"' 开头且 json.loads 得到字符串而非列表。
            self.assertTrue(row[4].startswith("["), "supporting_sources 不应被双重编码")
            parsed = json.loads(row[4])
            self.assertIsInstance(parsed, list)
        finally:
            os.unlink(db_path)

    def test_insert_new_and_filter_low_heat(self):
        db_path = self._make_tmp_db()
        try:
            real_connect = sqlite3.connect
            with mock.patch.object(gt.sqlite3, "connect",
                                   side_effect=lambda *a, **k: real_connect(db_path)):
                topics = [
                    make_topic("新事件 A", heat=88, url="http://a.com", keywords=["x"]),
                    make_topic("低分事件", heat=40, url="http://b.com"),  # <55 被过滤
                ]
                stats = gt.save_topics(topics, "2026-07-09T00:00:00.000000",
                                       datetime(2026, 7, 9))
            conn = sqlite3.connect(db_path)
            cnt = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
            conn.close()
            self.assertEqual(stats[0], 1, "应新入库 1 条")
            self.assertEqual(stats[4], 1, "低分应被过滤 1 条")
            self.assertEqual(cnt, 1)
        finally:
            os.unlink(db_path)


class TestFetchedAt(unittest.TestCase):
    def _run_with(self, date_value, expect_midnight):
        # 捕获 save_topics 收到的 fetched_at_iso
        captured = {}
        def fake_save(topics, fetched_at_iso, today):
            captured["fa"] = fetched_at_iso
            return (0, 0, 0, 0, 0)
        class A:
            date = date_value; shift = "morning"
            batch_size = 15; max_workers = 5; input = None
        cands = [{"title": "x", "url": "http://x.com", "snippet": "s",
                  "_source_type": "ddgs", "pub_time": "2026-07-08",
                  "_content_type": "event", "_topic": "t",
                  "_date_suspicious": False, "_freshness_signals": True}]
        def call_fn(sp, up, mt):
            return {"content": json.dumps({"topics": [{
                "title": "x", "heat_score": 90, "level": "A", "track": "track1",
                "source_url": "http://x.com", "summary": "s", "angles": ["a1"],
                "keywords": ["GEO"], "topic_reason": "r", "event_date": "2026-07-08"}]}),
                "finish_reason": "stop", "usage": {}, "error": None}
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(gt, "save_topics", side_effect=fake_save):
                gt.run_pipeline_core(cands, A(), "SYS", call_fn=call_fn,
                                     llm_raw_dir=td, eval_result_path=None, do_save=True)
        if expect_midnight:
            self.assertTrue(captured["fa"].endswith("00:00:00.000000"),
                            f"历史日期应零点，实际 {captured['fa']}")
        else:
            self.assertNotEqual(captured["fa"][11:19], "00:00:00",
                                f"当前日期应真实当前时间，实际 {captured['fa']}")
        return captured["fa"]

    def test_historical_date_uses_midnight(self):
        # 指定日期 != 今天（当前环境今天为 2026-07-09）→ 零点
        self._run_with(date_value="2026-07-08", expect_midnight=True)

    def test_today_date_uses_real_now(self):
        # 指定日期 == 今天 → 真实当前时间
        today = datetime.now().strftime("%Y-%m-%d")
        self._run_with(date_value=today, expect_midnight=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
