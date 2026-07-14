# -*- coding: utf-8 -*-
"""System A · P3.3.1 Codex 复核两处生产路径修复 单元测试。

覆盖：
- 缺陷一：target 搜索统计字段被 main() 二次裁掉
    run_search_waves 已返回完整 waves_summary（含 queries_count 等聚合字段），
    但 main() 之前在 target 分支重建 rounds_summary 只保留
    wave/consumed/produced/stop_reason，导致 queries_count 等被裁掉、
    search_log.total_searches 写成 0。
    修复：main() 直接保留完整 waves_summary（rounds_summary = waves_summary），
    使 search_meta.search_budget.waves 与落盘 rounds_summary 同源同一真实统计。
    本测试必须端到端穿过 main() 中间传递（不能只分别测 run_search_waves 与 save_results）。
- 缺陷二：RSS 返回值契约不一致
    _parse_rss_items 统一返回 6 元组 (title, link, pub, desc, source_name, source_url)，
    但 search_tech_rss 仍按 4 元组解包 → ValueError 被外层 try 吞掉、静默返回空列表。
    修复：search_tech_rss 按 6 元组解包；非 Google News RSS 仍按契约 source=feed_url（不扩展额外行为）。

全部离线、mock，不跑真实 API / 不写真实 DB / 不提交。
"""
import os
import sys
import json
import tempfile
import unittest
from unittest import mock

import scripts.hot_topic_search as hts


class _FakeResp:
    """最小 requests.Response 替身，供 search_tech_rss 的 requests.get mock 使用。"""
    def __init__(self, content):
        self.content = content
        self.status_code = 200

    def raise_for_status(self):
        return None


# ────────────────────────────────────────────────────────────
# 缺陷一：main() 中间传递的完整统计字段（端到端）
# ────────────────────────────────────────────────────────────
class TestP3_3_1TargetSearchStatsPassthrough(unittest.TestCase):

    def _mock_waves(self):
        # run_search_waves 应返回的完整 waves_summary（含全部聚合字段）
        return [
            {
                "wave": 1, "consumed": 10, "produced": 8, "stop_reason": "ok",
                "queries_count": 12, "results_found": 40, "after_dedup": 38,
                "results_after_filter": 30, "filtered_out": 8,
            },
            {
                "wave": 2, "consumed": 5, "produced": 3, "stop_reason": "ok",
                "queries_count": 7, "results_found": 20, "after_dedup": 18,
                "results_after_filter": 15, "filtered_out": 3,
            },
        ]

    def _run_main_target(self, d, mock_waves):
        # raw_results：任意占位，长度仅用于 budget_used，不影响统计字段断言
        mock_raw = [{"title": f"t{i}", "url": f"https://x.com/{i}"} for i in range(11)]
        argv = ["hot_topic_search.py", "--target-new", "50", "--shift", "morning"]
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(hts, "DATA_DIR", d), \
             mock.patch.object(hts, "run_search_waves",
                               return_value=(mock_raw, mock_waves)):
            hts.main()

    def test_main_preserves_full_waves_summary_in_search_log(self):
        mock_waves = self._mock_waves()
        with tempfile.TemporaryDirectory() as d:
            self._run_main_target(d, mock_waves)
            # 本应写出的 search_log
            log_path = os.path.join(d, "search_log_2026-07-12.json")
            self.assertTrue(os.path.exists(log_path), "search_log 应被写出")
            with open(log_path, "r", encoding="utf-8") as f:
                log = json.load(f)

            total = sum(w["queries_count"] for w in mock_waves)  # 12 + 7 = 19
            # 验收：total_searches 为各波 queries_count 之和且非 0
            self.assertEqual(log["total_searches"], total,
                             "total_searches 必须等于各波 queries_count 之和")
            self.assertNotEqual(log["total_searches"], 0,
                                "total_searches 不得被裁成 0")
            # rounds_summary 必须保留全部聚合字段
            self.assertEqual(len(log["rounds_summary"]), 2)
            for entry, ref in zip(log["rounds_summary"], mock_waves):
                for k in ("queries_count", "results_found", "after_dedup",
                          "results_after_filter", "filtered_out"):
                    self.assertIn(k, entry, f"search_log.rounds_summary 缺失字段 {k}")
                    self.assertEqual(entry[k], ref[k], f"字段 {k} 值不一致")

    def test_main_preserves_full_waves_summary_in_search_meta(self):
        mock_waves = self._mock_waves()
        with tempfile.TemporaryDirectory() as d:
            self._run_main_target(d, mock_waves)
            # 本应写出的 search_raw（含 search_meta）
            raw_path = os.path.join(d, "search_raw_2026-07-12.json")
            self.assertTrue(os.path.exists(raw_path), "search_raw 应被写出")
            with open(raw_path, "r", encoding="utf-8") as f:
                raw = json.load(f)

            sb = raw["search_meta"]["search_budget"]
            self.assertEqual(sb["budget_used"], 11, "budget_used 应为 raw_results 长度")
            # search_meta.search_budget.waves 必须与落盘 rounds_summary 同源同一真实统计
            self.assertEqual(len(sb["waves"]), 2)
            for entry, ref in zip(sb["waves"], mock_waves):
                for k in ("queries_count", "results_found", "after_dedup",
                          "results_after_filter", "filtered_out"):
                    self.assertIn(k, entry, f"search_meta.waves 缺失字段 {k}")
                    self.assertEqual(entry[k], ref[k], f"字段 {k} 值不一致")
            # 同源校验：search_meta.waves 与 search_log.rounds_summary 字段完全一致
            log_path = os.path.join(d, "search_log_2026-07-12.json")
            with open(log_path, "r", encoding="utf-8") as f:
                log = json.load(f)
            self.assertEqual(
                [ {k: e[k] for k in ("wave","consumed","produced","stop_reason",
                                     "queries_count","results_found","after_dedup",
                                     "results_after_filter","filtered_out")}
                  for e in sb["waves"] ],
                [ {k: e[k] for k in ("wave","consumed","produced","stop_reason",
                                     "queries_count","results_found","after_dedup",
                                     "results_after_filter","filtered_out")}
                  for e in log["rounds_summary"] ],
                "search_meta.waves 与 search_log.rounds_summary 必须是同一真实统计")


# ────────────────────────────────────────────────────────────
# 缺陷二：search_tech_rss 按 6 元组解包（最小 RSS，含/不含 <source>）
# ────────────────────────────────────────────────────────────
class TestP3_3_1TechRssContract(unittest.TestCase):

    RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>测试科技源</title>
    <item>
      <title>AI 芯片需求暴涨</title>
      <link>https://example.com/a1</link>
      <pubDate>Sat, 11 Jul 2026 10:00:00 GMT</pubDate>
      <description>&lt;p&gt;正文内容&lt;/p&gt;</description>
      <source url="https://36kr.com">36氪</source>
    </item>
    <item>
      <title>大模型推理成本下降</title>
      <link>https://example.com/a2</link>
      <pubDate>Sun, 12 Jul 2026 08:00:00 GMT</pubDate>
      <description>纯文本描述</description>
    </item>
  </channel>
</rss>
"""

    def _call(self):
        resp = _FakeResp(self.RSS_XML.encode("utf-8"))
        with mock.patch.object(hts.requests, "get", return_value=resp):
            return hts.search_tech_rss("https://feed.example.com/rss", keywords=None)

    def test_no_exception_and_non_empty(self):
        results = self._call()
        # 修复前：6 元组按 4 解包抛 ValueError，被 try 吞掉 → 返回 []
        self.assertIsInstance(results, list)
        self.assertEqual(len(results), 2,
                         "修复后应返回 2 条；修复前会因 ValueError 静默返回 []")

    def test_fields_preserved(self):
        results = self._call()
        # 顺序按 RSS 出现顺序
        self.assertEqual(results[0]["title"], "AI 芯片需求暴涨")
        self.assertEqual(results[0]["url"], "https://example.com/a1")
        self.assertEqual(results[0]["pub_time"], "Sat, 11 Jul 2026 10:00:00 GMT")
        self.assertEqual(results[1]["title"], "大模型推理成本下降")
        self.assertEqual(results[1]["url"], "https://example.com/a2")
        self.assertEqual(results[1]["pub_time"], "Sun, 12 Jul 2026 08:00:00 GMT")
        # 非 Google News RSS 仍按契约 source=feed_url（不扩展额外行为）
        for r in results:
            self.assertEqual(r["source"], "https://feed.example.com/rss")


if __name__ == "__main__":
    unittest.main()
