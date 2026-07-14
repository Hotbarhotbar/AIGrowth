#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""System A — 元宝WSA 扩召回模式 (--wsa-profile) 接线测试。

覆盖:
  1. standard 模式下 morning / evening 的 WSA query 数量保持现状（不传参=默认 standard）
  2. expanded 模式下 WSA query 数量明显增加（追加 A/B/C 三类 WSA 轮次）
  3. expanded 仅在既有轮次「末尾追加」，不删除/不恢复研报白皮书、招投标轮次
  4. run_search 的 tencent_wsa 分支把 round_cfg["max_results"] 透传给 search_tencent_wsa
     （默认 standard WSA 轮=8；expanded 新增轮=10/12）
  5. run_pipeline.py 能把 --wsa-profile expanded / standard 透传给 hot_topic_search.py

全部使用 mock，不跑真实 API / 不写真实 DB / 不跑完整流水线。
"""
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent  # 1content-ops-system/
# 把项目根目录加入 sys.path，使 tests 直接 `python tests/test_wsa_expanded_mode.py`
# 运行时也能按包方式 `import scripts.xxx`（不再依赖工作目录 / 额外把 scripts 目录加入 path）。
sys.path.insert(0, str(ROOT))

import scripts.hot_topic_search as hts
import scripts.run_pipeline as rp


class FakeGbkStdout:
    """模拟 Windows GBK(cp936) 终端：write 时按 cp936 严格编码。

    若写入含非 GBK 字符（如 ✅），会在 write 阶段抛 UnicodeEncodeError，
    用于验证 run_pipeline 在 GBK 终端下完成时不抛异常。
    """

    encoding = "cp936"
    errors = "strict"

    def __init__(self):
        self._buf = io.BytesIO()
        self._text = []

    def write(self, s):
        if not isinstance(s, str):
            s = str(s)
        # 严格按 cp936 编码；非 GBK 字符会在此抛 UnicodeEncodeError
        self._buf.write(s.encode("cp936", "strict"))
        self._text.append(s)
        return len(s)

    def flush(self):
        pass

    def getvalue(self):
        return "".join(self._text)


def _count_wsa(config):
    """统计某配置中「实际启用」的 tencent_wsa 轮 query 总数（跳过 enabled=False）。"""
    return sum(len(r.get("queries", [])) for r in config
               if r.get("type") == "tencent_wsa" and r.get("enabled", True))


def _wsa_rounds(config):
    return [r for r in config if r.get("type") == "tencent_wsa"]


def _mk_result(title, url, snippet="", pub_time=""):
    return {"title": title, "url": url, "snippet": snippet, "pub_time": pub_time}


class TestStandardWsaCountUnchanged(unittest.TestCase):
    """standard（默认）档位 WSA query 数量必须 = 现状，自动化行为不变。"""

    def test_standard_morning_wsa_count_23(self):
        cfg = hts.build_rounds_config("morning", "standard")
        self.assertEqual(_count_wsa(cfg), 23)

    def test_standard_evening_wsa_count_18(self):
        cfg = hts.build_rounds_config("evening", "standard")
        self.assertEqual(_count_wsa(cfg), 18)

    def test_default_is_standard(self):
        # 不显式传 profile 时也应等同于 standard
        self.assertEqual(_count_wsa(hts.build_rounds_config("morning")), 23)
        self.assertEqual(_count_wsa(hts.build_rounds_config("evening")), 18)

    def test_standard_has_no_expanded_rounds(self):
        for shift in ("morning", "evening"):
            cfg = hts.build_rounds_config(shift, "standard")
            self.assertFalse(any("扩召回" in r.get("topic", "") for r in cfg),
                             f"{shift} standard 不应包含 WSA 扩召回轮次")


class TestExpandedWsaCountIncreased(unittest.TestCase):
    """expanded 档位 WSA query 数量应明显多于 standard（追加 28 条 WSA query）。"""

    def test_expanded_morning_wsa_count_41(self):
        # morning standard=23，expanded 实际启用新增仅 B(12)+C(6)=18（A 已停用）
        cfg = hts.build_rounds_config("morning", "expanded")
        self.assertEqual(_count_wsa(cfg), 23 + 18)

    def test_expanded_evening_wsa_count_36(self):
        # evening standard=18，expanded 实际启用新增仅 B(12)+C(6)=18（A 已停用）
        cfg = hts.build_rounds_config("evening", "expanded")
        self.assertEqual(_count_wsa(cfg), 18 + 18)

    def test_expanded_increases_vs_standard(self):
        for shift in ("morning", "evening"):
            std = _count_wsa(hts.build_rounds_config(shift, "standard"))
            exp = _count_wsa(hts.build_rounds_config(shift, "expanded"))
            self.assertGreater(exp, std)
            # expanded 实际多出的 query = 仅启用的扩召回轮（B 12 + C 6 = 18；A 10 已停用）
            added = sum(len(r["queries"]) for r in hts.WSA_EXPANDED_ROUNDS
                        if r.get("enabled", True))
            self.assertEqual(exp - std, added)


class TestExpandedAppendsOnlyNoRestoration(unittest.TestCase):
    """expanded 只在末尾追加，绝不删除旧轮次、绝不恢复被停用的研报/招投标轮。"""

    def test_expanded_appends_after_existing_wsa(self):
        for shift in ("morning", "evening"):
            cfg = hts.build_rounds_config(shift, "expanded")
            wsa = _wsa_rounds(cfg)
            # 现有的 standard WSA 轮必须仍在（数量与 standard 一致）
            std_wsa = _wsa_rounds(hts.build_rounds_config(shift, "standard"))
            self.assertEqual(len(wsa), len(std_wsa) + len(hts.WSA_EXPANDED_ROUNDS))
            # 末尾的必须是新增的扩召回轮
            self.assertTrue(all("扩召回" in r["topic"] for r in wsa[-len(hts.WSA_EXPANDED_ROUNDS):]))

    def test_expanded_does_not_restore_research_or_bidding(self):
        # WSA_EXPANDED_ROUNDS 本身不得引入「研报」或「招投标」轮次（只扩 news/policy）
        for r in hts.WSA_EXPANDED_ROUNDS:
            self.assertNotIn("研报", r["topic"])
            self.assertNotIn("招投标", r["topic"])
        # 任何 shift 下，expanded 不得出现「启用中」的 招投标 轮
        for shift in ("morning", "evening"):
            cfg = hts.build_rounds_config(shift, "expanded")
            enabled_bidding = [r for r in cfg
                               if "招投标" in r.get("topic", "") and r.get("enabled", True)]
            self.assertEqual(enabled_bidding, [], f"{shift}: expanded 不得启用招投标轮")
        # morning 既有的「GEO招投标」禁用轮在 expanded 中仍保持禁用（不得恢复/启用）
        mcfg = hts.build_rounds_config("morning", "expanded")
        bidding = [r for r in mcfg if "招投标" in r.get("topic", "")]
        self.assertTrue(bidding, "morning standard 应已存在 GEO招投标 轮")
        for b in bidding:
            self.assertFalse(b.get("enabled", True), "招投标轮在 expanded 中仍应禁用")

    def test_standard_rounds_untouched_with_expanded(self):
        # 取 standard 配置作为基准，expanded 必须完整包含这些轮次（同对象引用/等价）
        base = hts.build_rounds_config("morning", "standard")
        exp = hts.build_rounds_config("morning", "expanded")
        base_topics = [r["topic"] for r in base]
        exp_topics = [r["topic"] for r in exp]
        for t in base_topics:
            self.assertIn(t, exp_topics)


class TestWsaMaxResultsPassthrough(unittest.TestCase):
    """run_search 的 tencent_wsa 分支必须把 round_cfg['max_results'] 透传。"""

    def _run_with_mock(self, round_cfg):
        calls = []
        def fake_wsa(query, max_age_days=None, site=None, max_results=8):
            calls.append({
                "query": query,
                "max_age_days": max_age_days,
                "site": site,
                "max_results": max_results,
            })
            return []  # 无结果，走完过滤流程即可
        with mock.patch.object(hts, "search_tencent_wsa", side_effect=fake_wsa):
            hts.run_search([round_cfg], "2026-07-09", "morning")
        return calls

    def test_default_standard_wsa_uses_max_results_8(self):
        # standard WSA 轮不显式设 max_results → 透传 8
        round_cfg = {"topic": "t", "type": "tencent_wsa", "max_age_days": 3,
                     "pool": "news", "queries": ["x AI搜索 发布"]}
        calls = self._run_with_mock(round_cfg)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["max_results"], 8)

    def test_explicit_max_results_12_passthrough(self):
        # expanded 政策轮设 max_results=12 → 必须透传 12
        round_cfg = {"topic": "t", "type": "tencent_wsa", "max_age_days": 30,
                     "pool": "policy", "max_results": 12,
                     "queries": ["AI内容标识 监管", "大模型备案 算法备案"]}
        calls = self._run_with_mock(round_cfg)
        self.assertEqual(len(calls), 2)
        for c in calls:
            self.assertEqual(c["max_results"], 12)

    def test_expanded_rounds_max_results_values(self):
        # WSA_EXPANDED_ROUNDS 中 A/B=10, C=12
        pools = {r["topic"]: r["max_results"] for r in hts.WSA_EXPANDED_ROUNDS}
        self.assertEqual(pools["元宝WSA-GEO/AI搜索商业化(扩召回)"], 10)
        self.assertEqual(pools["元宝WSA-国内AI产品/大厂动态扩展(扩召回)"], 10)
        self.assertEqual(pools["元宝WSA-AI监管/合规/内容标识扩展(扩召回)"], 12)

    def test_rounds_summary_includes_wsa_fields(self):
        # 验证 rounds_summary 含 queries_count/results_after_filter/max_results/pool
        round_cfg = {"topic": "t", "type": "tencent_wsa", "max_age_days": 3,
                     "pool": "news", "max_results": 12, "queries": ["x AI搜索 发布"]}
        with mock.patch.object(hts, "search_tencent_wsa", return_value=[]):
            _, summary = hts.run_search([round_cfg], "2026-07-09", "morning")
        self.assertEqual(len(summary), 1)
        s = summary[0]
        self.assertEqual(s["queries_count"], 1)
        self.assertEqual(s["results_after_filter"], 0)
        self.assertEqual(s["max_results"], 12)
        self.assertEqual(s["pool"], "news")


class TestRunPipelineWsaPassthrough(unittest.TestCase):
    """run_pipeline.py 必须把 --wsa-profile 透传给 hot_topic_search.py。"""

    def _run_pipeline_with_argv(self, argv):
        calls = []
        def fake_run(cmd, check=False, **kwargs):
            calls.append(list(cmd))
            return mock.DEFAULT
        # 用 mock 临时替换 sys.argv，退出上下文自动恢复原值，避免测试间污染
        with mock.patch.object(rp.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(sys, "argv", ["run_pipeline.py"] + argv):
            rp.main()
        return calls

    def test_expanded_passthrough(self):
        calls = self._run_pipeline_with_argv(["morning", "--wsa-profile", "expanded"])
        # 第 1 个调用是 hot_topic_search.py
        search_call = calls[0]
        self.assertTrue(any(c.endswith("hot_topic_search.py") for c in search_call))
        self.assertIn("--wsa-profile", search_call)
        idx = search_call.index("--wsa-profile")
        self.assertEqual(search_call[idx + 1], "expanded")

    def test_standard_default_passthrough(self):
        calls = self._run_pipeline_with_argv(["evening"])
        search_call = calls[0]
        self.assertIn("--wsa-profile", search_call)
        idx = search_call.index("--wsa-profile")
        self.assertEqual(search_call[idx + 1], "standard")

    def test_pipeline_invokes_generate_topics_after_search(self):
        calls = self._run_pipeline_with_argv(["morning", "--wsa-profile", "expanded"])
        self.assertEqual(len(calls), 2)
        self.assertTrue(any(c.endswith("generate_topics.py") for c in calls[1]))

    def test_pipeline_completes_under_gbk_stdout(self):
        """run_pipeline 在 GBK/cp936 stdout 下完成不应抛 UnicodeEncodeError。"""
        fake = FakeGbkStdout()
        with mock.patch.object(rp.subprocess, "run"), \
             mock.patch.object(sys, "argv", ["run_pipeline.py", "morning"]), \
             mock.patch.object(sys, "stdout", fake):
            rp.main()  # 若完成日志含非 GBK 字符会在此抛 UnicodeEncodeError
        out = fake.getvalue()
        # 完成日志存在且为纯 ASCII（GBK 安全）
        completion = [ln for ln in out.splitlines() if ln.startswith("[pipeline] completed")]
        self.assertTrue(completion, "应包含 [pipeline] completed 完成日志")
        for ln in completion:
            ln.encode("cp936", "strict")  # 含非 GBK 字符则抛异常 -> 测试失败
        self.assertNotIn("\u2705", out)  # 不得残留 ✅ 等 emoji


class TestRoundADisabled(unittest.TestCase):
    """目标一：A 配置保留但停用（enabled=False + disabled_reason），expanded 仅跑 B/C。"""

    def _a_cfg(self):
        a = [r for r in hts.WSA_EXPANDED_ROUNDS
             if "GEO/AI搜索商业化" in r.get("topic", "")]
        self.assertEqual(len(a), 1)
        return a[0]

    def test_A_config_present_and_disabled(self):
        a = self._a_cfg()
        self.assertFalse(a.get("enabled", True))
        self.assertTrue(a.get("disabled_reason"))
        # queries 完整保留（未删除关键词，仅停用）
        self.assertGreaterEqual(len(a.get("queries", [])), 10)

    def test_expanded_still_contains_A_B_C(self):
        cfg = hts.build_rounds_config("morning", "expanded")
        topics = [r["topic"] for r in cfg if r.get("type") == "tencent_wsa"]
        self.assertTrue(any("GEO/AI搜索商业化" in t for t in topics), "expanded 应仍含 A 配置")
        self.assertTrue(any("国内AI产品/大厂动态扩展" in t for t in topics), "expanded 应仍含 B 配置")
        self.assertTrue(any("AI监管/合规/内容标识扩展" in t for t in topics), "expanded 应仍含 C 配置")

    def _run_expanded_capture_wsa(self, shift):
        """离线跑 expanded 配置的 run_search，捕获真正传给 search_tencent_wsa 的 query。"""
        calls = []
        def fake_wsa(query, max_age_days=None, site=None, max_results=8):
            calls.append(query)
            return []

        patchers = [
            mock.patch.object(hts, "search_web_ddgs", return_value=[]),
            mock.patch.object(hts, "search_google_news_rss", return_value=[]),
            mock.patch.object(hts, "search_hn_api", return_value=[]),
            mock.patch.object(hts, "search_tech_rss", return_value=[]),
            mock.patch.object(hts, "search_wechat_node", return_value=[]),
            mock.patch.object(hts, "search_tencent_wsa", side_effect=fake_wsa),
            mock.patch.object(hts.time, "sleep", lambda *a, **k: None),
        ]
        for p in patchers:
            p.start()
        try:
            cfg = hts.build_rounds_config(shift, "expanded")
            hts.run_search(cfg, "2026-07-10", shift)
        finally:
            for p in patchers:
                p.stop()
        return calls

    def test_A_queries_not_sent_to_wsa(self):
        a_queries = set(self._a_cfg()["queries"])
        for shift in ("morning", "evening"):
            calls = set(self._run_expanded_capture_wsa(shift))
            overlap = a_queries.intersection(calls)
            self.assertEqual(overlap, set(), f"{shift}: A 的 query 不应被调用: {overlap}")

    def test_B_and_C_queries_still_sent(self):
        b = [r for r in hts.WSA_EXPANDED_ROUNDS if "国内AI产品/大厂动态扩展" in r["topic"]][0]
        c = [r for r in hts.WSA_EXPANDED_ROUNDS if "AI监管/合规/内容标识扩展" in r["topic"]][0]
        calls = set(self._run_expanded_capture_wsa("morning"))
        self.assertTrue(set(b["queries"]).issubset(calls), "B 的 query 应被调用")
        self.assertTrue(set(c["queries"]).issubset(calls), "C 的 query 应被调用")


class TestPerRoundDomainBlacklist(unittest.TestCase):
    """目标二：单轮 domain_blacklist（精确 host 匹配）在 apply_negative_filter 阶段删除。"""

    def _b_cfg(self):
        return {"topic": "元宝WSA-国内AI产品/大厂动态扩展(扩召回)", "type": "tencent_wsa",
                "pool": "news",
                "domain_blacklist": ["csdn.net", "ddooo.com", "downkuai.com",
                                     "yuanbao.xiake.pro", "intl-heibaisportstv.com",
                                     "ai-doubao.com.cn"]}

    def _c_cfg(self):
        return {"topic": "元宝WSA-AI监管/合规/内容标识扩展(扩召回)", "type": "tencent_wsa",
                "pool": "policy", "domain_blacklist": ["csdn.net"]}

    def _std_cfg(self):
        # 标准 WSA 轮（无单轮黑名单）
        return {"topic": "元宝WSA-国内大厂行业", "type": "tencent_wsa", "pool": "news"}

    def test_blog_csdn_removed_in_B_and_C(self):
        for cfg in (self._b_cfg(), self._c_cfg()):
            r = _mk_result("AI 模型 发布 新闻", "https://blog.csdn.net/x/y")
            self.assertEqual(hts.apply_negative_filter([r], cfg), [], cfg["topic"])

    def test_blog_csdn_kept_in_standard(self):
        # 无单轮 blacklist 的标准轮不因本改动硬删 csdn
        r = _mk_result("AI 模型 发布 新闻", "https://blog.csdn.net/x/y")
        self.assertEqual(hts.apply_negative_filter([r], self._std_cfg()), [r])

    def test_csdn_subdomains_matched(self):
        cfg = self._c_cfg()
        for url in ["https://blog.csdn.net/x", "https://download.csdn.net/y",
                    "https://edu.csdn.net/z", "https://www.csdn.net/w"]:
            r = _mk_result("AI内容标识 办法 最新", url)
            self.assertEqual(hts.apply_negative_filter([r], cfg), [], url)

    def test_csdn_not_matched_in_query_param(self):
        cfg = self._c_cfg()
        r1 = _mk_result("AI 大模型 发布", "https://example.com/page?ref=csdn.net")
        self.assertEqual(hts.apply_negative_filter([r1], cfg), [r1])
        r2 = _mk_result("AI 大模型 发布", "https://news.example.com/csdn.net")
        self.assertEqual(hts.apply_negative_filter([r2], cfg), [r2])

    def test_similar_but_different_domain_not_matched(self):
        # csdn.example.com 不是 csdn.net，不得误杀
        cfg = self._c_cfg()
        r = _mk_result("AI 大模型 发布", "https://csdn.example.com/x")
        self.assertEqual(hts.apply_negative_filter([r], cfg), [r])

    def test_B_drops_download_mirror_sites(self):
        cfg = self._b_cfg()
        blocked = [
            "https://www.ddooo.com/soft/1.html",
            "https://www.downkuai.com/app/2",
            "https://yuanbao.xiake.pro/article/3",
            "https://www.intl-heibaisportstv.com/x",
            "https://www.ai-doubao.com.cn/y",
        ]
        for url in blocked:
            r = _mk_result("某 标题 新闻 发布", url)
            self.assertEqual(hts.apply_negative_filter([r], cfg), [], url)

    def test_B_keeps_trusted_news_github_oschina(self):
        cfg = self._b_cfg()
        kept = [
            "https://new.qq.com/rain/a/abc",
            "https://news.qq.com/cnn/1",
            "https://www.oschina.net/news/123",
            "https://github.com/owner/repo",
        ]
        for url in kept:
            r = _mk_result("AI 大模型 发布 新闻", url)
            self.assertEqual(hts.apply_negative_filter([r], cfg), [r], url)

    def test_C_drops_csdn_keeps_official_sources(self):
        cfg = self._c_cfg()
        dropped = ["https://blog.csdn.net/x", "https://download.csdn.net/y"]
        for url in dropped:
            r = _mk_result("AI内容标识 办法 最新", url)
            self.assertEqual(hts.apply_negative_filter([r], cfg), [], url)
        kept = [
            "https://new.qq.com/rain/a/abc",
            "https://ca.hit.edu.cn/xxx",
            "https://iolaw.cssn.cn/xxx",
        ]
        for url in kept:
            r = _mk_result("AI内容标识 办法 最新", url)
            self.assertEqual(hts.apply_negative_filter([r], cfg), [r], url)

    def test_global_blacklist_not_polluted(self):
        # 全局黑名单不得加入 csdn.net / github.com / chinaz.com
        self.assertNotIn("csdn.net", hts.DOMAIN_BLACKLIST)
        self.assertNotIn("github.com", hts.DOMAIN_BLACKLIST)
        self.assertNotIn("chinaz.com", hts.DOMAIN_BLACKLIST)


class TestRoundsSummarySemantics(unittest.TestCase):
    """目标三：修正 rounds_summary 统计语义。"""

    def test_three_raw_two_dedup_one_filter(self):
        # 3 条原始 → 轮内 URL 去重后 2 条 → 过滤后 1 条
        raw = [
            {"title": "AI 模型 发布 新闻", "url": "https://a.com/1",
             "snippet": "大模型 最新 动态 发布 新闻", "pub_time": "2026-07-10"},
            {"title": "AI 模型 发布 新闻", "url": "https://a.com/1",
             "snippet": "大模型 最新 动态 发布 新闻", "pub_time": "2026-07-10"},
            {"title": "十大 AI搜索 排名榜 服务商排名", "url": "https://b.com/2",
             "snippet": "大模型 最新 动态 发布", "pub_time": ""},
        ]

        def fake_wsa(query, max_age_days=None, site=None, max_results=8):
            return [dict(r) for r in raw]

        round_cfg = {"topic": "t", "type": "tencent_wsa", "max_age_days": 3,
                     "pool": "news", "queries": ["q"]}
        with mock.patch.object(hts, "search_tencent_wsa", side_effect=fake_wsa):
            _, summary = hts.run_search([round_cfg], "2026-07-10", "morning")
        s = summary[0]
        self.assertEqual(s["results_found"], 3)
        self.assertEqual(s["after_dedup"], 2)
        self.assertEqual(s["results_after_filter"], 1)
        self.assertEqual(s.get("filtered_out"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
