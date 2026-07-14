# -*- coding: utf-8 -*-
"""System A · P3.3 干跑暴露问题修复 单元测试。

覆盖：
- S1  target 搜索日志（wave summary 字段齐全；save_results 兼容普通 round 与 target wave）
- S2  search_meta 嵌套 search_budget 正确读取（budget_used 取真实 301，不冒充 194）
- S3  triage candidate_id 契约（#1 与 1 双格式）；finish_reason=length 重试；reason≤30
- S4  Google News 出版方解包（<source> → source/publisher/account；聚合器经标签解包）
- S5  Wave3 官方 host 对齐；CNBC 等独立媒体 credible；Hackernoon 保持 weak
- S6  target 模式 triage 前过滤 blocked host（source_prefilter_reject + 域名分布）
- S7  两个独立事件拼盘（subject≥2/object≥2/action≥2 拒绝；单动作联合发布保留）

全部离线、mock，不跑真实 API / 不写真实 DB。
"""
import os
import re
import json
import tempfile
import sqlite3
import unittest
from unittest import mock

import scripts.generate_topics as gt
import scripts.hot_topic_search as hts

ROOT = gt.ROOT


# ────────────────────────────────────────────────────────────
# helper：从候选 prompt 解析 [##k] id
# ────────────────────────────────────────────────────────────
def _ids_in(prompt):
    return re.findall(r"\[#(\d+)\]", prompt)


def _cand(title, url="https://x.com/a"):
    return {"title": title, "url": url, "summary": "摘要", "pub_time": "2026-07-11"}


def _tmp_db():
    d = tempfile.mkdtemp()
    p = os.path.join(d, "content_ops.db")
    conn = sqlite3.connect(p)
    gt.ensure_dedup_schema(conn)
    conn.close()
    return p


def _args(date="2026-07-11", shift="evening", batch_size=15, max_workers=1):
    class _A:
        pass
    a = _A()
    a.date = date
    a.shift = shift
    a.batch_size = batch_size
    a.max_workers = max_workers
    return a


# ══════════════════════════════════════════════════════════════
# S3 · triage candidate_id 契约 + 截断重试
# ══════════════════════════════════════════════════════════════
class TestP3_3TriageIdContract(unittest.TestCase):
    def _run(self, call_fn, batch, max_batch_retries=2, llm_dir=None):
        if llm_dir is None:
            llm_dir = tempfile.mkdtemp()
        return gt.evaluate_triage_batch(
            batch, 0, 1, "SYS", call_fn, "2026-07-11", llm_dir, "run",
            max_tokens=gt.P3_TRIAGE_MAX_TOKENS, tracker=None,
            max_batch_retries=max_batch_retries)

    def _keep_tri(self, ids, reason="合理理由", fmt="#{i}"):
        return [{"candidate_id": fmt.format(i=i), "keep": True,
                 "reason": reason, "event_subject": "es", "event_object": "eo",
                 "event_action": "ea", "event_date": "2026-07-11",
                 "category": "行业选题", "track": "industry",
                 "preliminary_heat": 60, "source_evidence": "credible"}
                for i in ids]

    def test_hash_id_full_coverage(self):
        batch = [_cand(f"c{i}") for i in range(4)]

        def fn(sp, up, mt):
            ids = _ids_in(up)
            return {"content": json.dumps({"triage": self._keep_tri(ids)}),
                    "finish_reason": "stop", "usage": {}, "error": None}

        res = self._run(fn, batch)
        self.assertTrue(res["ok"])
        self.assertEqual(res["triage_error_ids"], [])
        self.assertEqual(len(res["topics"]), 4)
        self.assertTrue(all(not t.get("triage_error") for t in res["topics"]))

    def test_bare_numeric_id_backward_compat(self):
        batch = [_cand(f"c{i}") for i in range(3)]

        def fn(sp, up, mt):
            ids = _ids_in(up)
            # 历史数字格式 "1" 仍兼容
            return {"content": json.dumps({"triage": self._keep_tri(ids, fmt="{i}")}),
                    "finish_reason": "stop", "usage": {}, "error": None}

        res = self._run(fn, batch)
        self.assertTrue(res["ok"], "纯数字 candidate_id 应被 _normalize_cid 兼容")
        self.assertEqual(res["triage_error_ids"], [])

    def test_length_truncation_retries_then_succeeds(self):
        batch = [_cand(f"c{i}") for i in range(5)]
        state = {"n": 0}

        def fn(sp, up, mt):
            state["n"] += 1
            ids = _ids_in(up)
            if state["n"] == 1:
                # 首次 length 截断：丢掉最后一个 id
                tri = self._keep_tri(ids[:-1])
                return {"content": json.dumps({"triage": tri}),
                        "finish_reason": "length", "usage": {}, "error": None}
            tri = self._keep_tri(ids)
            return {"content": json.dumps({"triage": tri}),
                    "finish_reason": "stop", "usage": {}, "error": None}

        res = self._run(fn, batch, max_batch_retries=2)
        self.assertEqual(state["n"], 2, "finish_reason=length 必须触发重试")
        self.assertTrue(res["ok"])
        self.assertEqual(res["triage_error_ids"], [], "重试后补全，不应有 triage_error")

    def test_length_truncation_exhausted_counts_only_missing(self):
        batch = [_cand(f"c{i}") for i in range(4)]

        def fn(sp, up, mt):
            ids = _ids_in(up)
            # 始终 length 截断，且丢掉最后一个 id
            return {"content": json.dumps({"triage": self._keep_tri(ids[:-1])}),
                    "finish_reason": "length", "usage": {}, "error": None}

        res = self._run(fn, batch, max_batch_retries=2)
        # 真正缺失的只有最后一条；其余已返回者不得被冤杀
        self.assertEqual(res["triage_error_ids"], [4])
        self.assertEqual(len(res["topics"]), 4)
        kept = [t for t in res["topics"] if not t.get("triage_error")]
        self.assertEqual(len(kept), 3)

    def test_reason_capped_at_30(self):
        batch = [_cand(f"c{i}") for i in range(2)]

        def fn(sp, up, mt):
            ids = _ids_in(up)
            long_reason = "这是一段远超三十个中文字符长度的冗余拒绝理由用来验证截断是否生效"
            tri = [{"candidate_id": f"#{i}", "keep": True, "reason": long_reason,
                    "event_subject": "es", "event_object": "eo", "event_action": "ea",
                    "event_date": "2026-07-11", "category": "行业选题", "track": "industry",
                    "preliminary_heat": 60, "source_evidence": "credible"} for i in ids]
            return {"content": json.dumps({"triage": tri}),
                    "finish_reason": "stop", "usage": {}, "error": None}

        res = self._run(fn, batch)
        for t in res["topics"]:
            self.assertLessEqual(len(t["triage"].get("reason", "")), 30,
                                  "reason 必须截断为 ≤30 中文字符")


# ══════════════════════════════════════════════════════════════
# S4 · Google News 出版方解包
# ══════════════════════════════════════════════════════════════
GN_RSS = """<?xml version="1.0"?>
<rss version="2.0">
<channel>
<item>
<title>AI 大模型发布新突破 - 财新</title>
<link>https://news.google.com/rss/articles/AAA</link>
<pubDate>Sat, 11 Jul 2026 10:00:00 GMT</pubDate>
<description>&lt;p&gt;摘要内容&lt;/p&gt;</description>
<source url="https://www.caixin.com">财新</source>
</item>
<item>
<title>OpenAI launches new model - CNBC</title>
<link>https://news.google.com/rss/articles/BBB</link>
<pubDate>Sat, 11 Jul 2026 11:00:00 GMT</pubDate>
<description>&lt;p&gt;CNBC report&lt;/p&gt;</description>
<source url="https://www.cnbc.com">CNBC</source>
</item>
</channel>
</rss>"""


class TestP3_3GoogleNewsPublisher(unittest.TestCase):
    def test_parse_rss_items_carries_publisher(self):
        items = hts._parse_rss_items(GN_RSS.encode("utf-8"))
        self.assertEqual(len(items), 2)
        t0, l0, p0, d0, s0, su0 = items[0]
        self.assertEqual(s0, "财新")
        self.assertEqual(su0, "https://www.caixin.com")
        t1, l1, p1, d1, s1, su1 = items[1]
        self.assertEqual(s1, "CNBC")

    def test_search_google_news_rss_backfills_publisher(self):
        class FakeResp:
            def raise_for_status(self):
                return None
            content = GN_RSS.encode("utf-8")
        with mock.patch.object(hts.requests, "get", return_value=FakeResp()):
            results = hts.search_google_news_rss("AI", max_results=10)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["source"], "财新")
        self.assertEqual(results[0]["publisher"], "财新")
        self.assertEqual(results[0]["account"], "财新")
        self.assertEqual(results[0]["publisher_url"], "https://www.caixin.com")
        self.assertEqual(results[1]["source"], "CNBC")

    def test_normalize_preserves_publisher(self):
        cand = gt.normalize_candidate({
            "title": "x", "url": "https://news.google.com/a",
            "source": "财新", "publisher": "财新", "account": "财新"})
        self.assertEqual(cand["source"], "财新")
        self.assertEqual(cand["publisher"], "财新")

    def test_recover_source_from_publisher(self):
        cands = [{"title": "某新闻", "url": "https://news.google.com/a",
                  "source": "财新", "publisher": "财新"}]
        topic = {"title": "某新闻", "source_url": "https://news.google.com/a",
                  "source": ""}
        gt.recover_candidate_data([topic], cands)
        self.assertEqual(topic["source"], "财新", "recover 应从 publisher 回填 source")


# ══════════════════════════════════════════════════════════════
# S5 · Wave3 官方 host / 独立媒体 / Hackernoon
# ══════════════════════════════════════════════════════════════
class TestP3_3SourceTiers(unittest.TestCase):
    def test_official_hosts_wave3(self):
        for url in ["https://openai.com/x", "https://anthropic.com/x",
                    "https://deepmind.google/x", "https://ai.meta.com/x",
                    "https://about.fb.com/x", "https://cloud.google.com/x"]:
            tier, _ = gt.classify_source_tier("官方", url)
            self.assertEqual(tier, "official", f"{url} 应判 official（仅证自身发布）")

    def test_cnbc_credible_via_aggregator(self):
        tier, _ = gt.classify_source_tier("CNBC", "https://news.google.com/rss/x")
        self.assertEqual(tier, "credible", "CNBC 等独立媒体经聚合器解包应判 credible")

    def test_hackernoon_weak(self):
        tier, _ = gt.classify_source_tier("HackerNoon", "https://hackernoon.com/x")
        self.assertEqual(tier, "weak_primary")


# ══════════════════════════════════════════════════════════════
# S7 · 两个独立事件拼盘
# ══════════════════════════════════════════════════════════════
class TestP3_3ComboEvents(unittest.TestCase):
    def _atomic(self, title, es, eo, ea):
        return gt.gate_single_event_atomicity({
            "title": title, "summary": "", "event_subject": es,
            "event_object": eo, "event_action": ea})

    def test_two_independent_events_rejected(self):
        at = self._atomic(
            "SK海力士登陆美股，OpenAI推出ChatGPT智能体",
            "SK海力士、OpenAI", "美股、ChatGPT智能体", "登陆、推出")
        self.assertEqual(at["decision"], "reject", "两独立事件拼盘必须被原子性拒绝")
        self.assertTrue(at["is_composite"])

    def test_joint_single_action_kept(self):
        at = self._atomic(
            "阿里与腾讯联合发布某开源模型",
            "阿里、腾讯", "某开源模型", "联合发布")
        self.assertEqual(at["decision"], "keep", "两公司联合发布同一产品/动作应保留")

    def test_normal_single_kept(self):
        at = self._atomic("OpenAI 发布 GPT-5", "OpenAI", "GPT-5", "发布")
        self.assertEqual(at["decision"], "keep")


# ══════════════════════════════════════════════════════════════
# S2 + S6 · 集成：search_meta 读取 + target 前过滤
# ══════════════════════════════════════════════════════════════
class TestP3_3PipelineSearchMetaPrefilter(unittest.TestCase):
    def _pipeline(self, items, target_new=50, search_meta=None, p2=False):
        db_path = _tmp_db()
        llm_dir = tempfile.mkdtemp()

        def triage_fn(sp, up, mt):
            ids = _ids_in(up)
            tri = [{"candidate_id": f"#{i}", "keep": True, "reason": "ok",
                    "event_subject": "某主体", "event_object": "某客体",
                    "event_action": "发布", "event_date": "2026-07-11",
                    "category": "行业选题", "track": "industry",
                    "preliminary_heat": 60, "source_evidence": "credible"} for i in ids]
            return {"content": json.dumps({"triage": tri}),
                    "finish_reason": "stop", "usage": {}, "error": None}

        def full_fn(sp, up, mt):
            ids = _ids_in(up)
            topics = []
            for i in ids:
                topics.append({
                    "title": f"选题{i}", "source": "36kr.com",
                    "source_url": f"https://36kr.com/a{i}",
                    "event_subject": "某主体", "event_object": "某客体",
                    "event_action": "发布", "level": "A", "heat_score": 75,
                    "category": "行业选题", "track": "industry",
                    "event_date": "2026-07-11", "summary": "摘要",
                    "candidate_id": f"#{i}"})
            return {"content": json.dumps({"topics": topics}),
                    "finish_reason": "stop", "usage": {}, "error": None}

        return gt.run_pipeline_target_aware(
            items, _args(), "SYS", triage_call_fn=triage_fn, full_call_fn=full_fn,
            llm_raw_dir=llm_dir, db_path=db_path, target_new=target_new,
            strict_target=False, enable_p2_gate=p2, do_save=False,
            search_meta=search_meta)

    def test_search_meta_nested_budget_read(self):
        sm = {"search_budget": {
            "budget_limit": 450, "budget_used": 301,
            "waves": [{"wave": 1, "consumed": 100, "produced": 90,
                       "stop_reason": "ok", "queries_count": 12,
                       "results_found": 200, "after_dedup": 180,
                       "results_after_filter": 120, "filtered_out": 60},
                      {"wave": 2, "consumed": 120, "produced": 110,
                       "stop_reason": "ok", "queries_count": 16,
                       "results_found": 240, "after_dedup": 210,
                       "results_after_filter": 150, "filtered_out": 60},
                      {"wave": 3, "consumed": 90, "produced": 80,
                       "stop_reason": "budget_reached", "queries_count": 10,
                       "results_found": 180, "after_dedup": 160,
                       "results_after_filter": 110, "filtered_out": 50}]}}
        items = [_cand(f"c{i}", f"https://cred{i}.example.com/p{i}") for i in range(5)]
        res = self._pipeline(items, search_meta=sm)
        sb = res["p3_stats"]["search_budget"]
        self.assertEqual(sb["budget_limit"], 450)
        self.assertEqual(sb["budget_used"], 301, "budget_used 必须取真实搜索值 301，不冒充 search_unique")
        self.assertEqual(len(sb["waves"]), 3, "三波明细必须保留")
        self.assertNotEqual(res["p3_stats"]["search_unique"], 301, "search_unique 是预处理去重数，不等于 budget_used")
        self.assertFalse(res["p3_stats"]["soft_floor_met"], "no-save 下 soft_floor_met 按 projected_insert_final(=5) < 25 应为 False")
        self.assertIsInstance(res["p3_stats"]["soft_floor_met"], bool)

    def test_target_prefilter_blocks_csd_host(self):
        items = [
            _cand("正常候选", "https://36kr.com/x"),
            _cand("CSDN 内容农场", "https://blog.csdn.net/foo"),
            _cand("下载站", "https://www.downkuai.com/bar"),
        ]
        res = self._pipeline(items)
        stats = res["p3_stats"]
        self.assertGreaterEqual(stats["source_prefilter_reject"], 2,
                                "target 模式应前置剔除 CSDN/下载站等 blocked host")
        # blocked 候选不应进入 triage/最终池
        final_sources = [t.get("source", "") for t in res.get("final_topics", [])]
        self.assertNotIn("blog.csdn.net", final_sources)
        self.assertNotIn("www.downkuai.com", final_sources)
        # 域名分布应记录被剔除的 host
        self.assertIn("blog.csdn.net", stats["source_prefilter_domain_distribution"])


# ══════════════════════════════════════════════════════════════
# S1 · target 搜索日志：run_search_waves 聚合 queries_count；
#     save_results 兼容普通 round 与 target wave，不崩、不伪造查询数
# ══════════════════════════════════════════════════════════════
class TestP3_3SearchLog(unittest.TestCase):
    def test_run_search_waves_aggregates_queries_count(self):
        # mock run_search：每波返回 (results, rounds_summary)，rounds_summary 含真实查询数
        def fake_run_search(wave, search_date, shift):
            # 每波 2 个轮次，各带回真实字段
            rounds = [
                {"round": 1, "topic": "t1", "type": "ddgs", "queries_count": 4,
                 "results_found": 10, "after_dedup": 9, "results_after_filter": 7,
                 "filtered_out": 2, "max_results": 10, "pool": "news"},
                {"round": 2, "topic": "t2", "type": "google_news", "queries_count": 3,
                 "results_found": 8, "after_dedup": 8, "results_after_filter": 6,
                 "filtered_out": 2, "max_results": 10, "pool": "news"},
            ]
            res = [{"title": f"r{j}", "url": f"https://e{j}.com/x"} for j in range(5)]
            return res, rounds

        with mock.patch.object(hts, "run_search", side_effect=fake_run_search):
            waves_cfg = [[{}], [{}], [{}]]  # 3 波（轮次内容无关，被 mock 忽略）
            results, waves_summary = hts.run_search_waves(
                waves_cfg, "2026-07-11", "evening", budget=450)
        self.assertEqual(len(waves_summary), 3)
        for w in waves_summary:
            # 每波聚合出真实查询数（4+3=7），绝不伪造
            self.assertEqual(w["queries_count"], 7)
            self.assertEqual(w["results_found"], 18)
            self.assertEqual(w["after_dedup"], 17)
            self.assertEqual(w["results_after_filter"], 13)
            self.assertEqual(w["filtered_out"], 4)

    def test_save_results_target_waves_no_keyerror(self):
        # target 模式 rounds_summary 仅含 wave/consumed/produced/stop_reason + 聚合字段，
        # save_results 必须能写出 search_log（含 total_searches），不抛 KeyError。
        tmp = tempfile.mkdtemp()
        with mock.patch.object(hts, "DATA_DIR", tmp):
            rounds_summary = [
                {"wave": 1, "consumed": 5, "produced": 5, "stop_reason": "ok",
                 "queries_count": 7, "results_found": 18, "after_dedup": 17,
                 "results_after_filter": 13, "filtered_out": 4},
                {"wave": 2, "consumed": 4, "produced": 4, "stop_reason": "ok",
                 "queries_count": 6, "results_found": 12, "after_dedup": 11,
                 "results_after_filter": 9, "filtered_out": 2},
                {"wave": 3, "consumed": 3, "produced": 2, "stop_reason": "budget_reached",
                 "queries_count": 5, "results_found": 9, "after_dedup": 8,
                 "results_after_filter": 6, "filtered_out": 2},
            ]
            raw = [{"title": f"r{i}", "url": f"https://e{i}.com/x"} for i in range(11)]
            raw_path, log_path = hts.save_results(
                raw, rounds_summary, "2026-07-11", "evening",
                extra={"search_meta": {"search_budget": {"budget_limit": 450,
                                                         "budget_used": 11,
                                                         "waves": rounds_summary}}})
            import json as _json
            log = _json.loads(open(log_path, encoding="utf-8").read())
            # total_searches 由真实聚合查询数求和（7+6+5=18），不伪造
            self.assertEqual(log["total_searches"], 18)
            self.assertEqual(len(log["rounds_summary"]), 3)


if __name__ == "__main__":
    unittest.main()
