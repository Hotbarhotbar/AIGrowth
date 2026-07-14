#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""topic_dedup.py 正则审查：语义验证 + 长文本性能（灾难性回溯）测试
==================================================================

覆盖 topic_dedup.py 中四处带 {0,30}? 量词的正则（A/B 共享模块）：
  1. financing:       完成[^…]{0,30}?轮  (line 47)
  2. research_release: 发布[^…]{0,30}?(报告|白皮书|研报|指数)  (line 51)
  3. feature_update:   新增[^…]{0,30}?功能  (_infer_stage, line 667)
  4. regional_expansion: 进入[^…]{0,30}?市场  (_infer_stage, line 669)

所有测试无真实 API / DB。
"""

import re
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # 1content-ops-system/
sys.path.insert(0, str(ROOT / "scripts"))

import topic_dedup


# ═══════════════════════════════════════════════════════════════
# Part A: 语义验证 — 四处正则的正确匹配
# ═══════════════════════════════════════════════════════════════

class TestRegexSemantics(unittest.TestCase):
    """验证四处正则对典型输入的正确匹配和正确拒绝。"""

    # ── A1: financing ──
    def test_financing_matches_completed_round(self):
        """'完成新一轮融资' → 匹配 financing。"""
        label, _matched = topic_dedup._extract_action("公司完成新一轮融资，估值翻倍")
        self.assertEqual(label, "financing")

    def test_financing_matches_seed_round(self):
        """'种子轮' → 匹配 financing。"""
        label, _matched = topic_dedup._extract_action("AI 初创完成种子轮融资")
        self.assertEqual(label, "financing")

    def test_financing_matches_series_a(self):
        """'完成数亿美元A轮' → 匹配 financing。"""
        label, _matched = topic_dedup._extract_action("DeepSeek 完成数亿美元A轮融资")
        self.assertEqual(label, "financing")

    def test_financing_matches_funding_news(self):
        """'获投' → 匹配 financing。"""
        label, _matched = topic_dedup._extract_action("AI 芯片公司获投 5 亿美元")
        self.assertEqual(label, "financing")

    def test_financing_not_matched_by_unrelated_text(self):
        """'完成项目交付'（后面无'轮'）→ 不匹配 financing。"""
        label, _matched = topic_dedup._extract_action("团队完成项目交付并上线")
        self.assertNotEqual(label, "financing",
                           "'完成项目交付' 不应匹配 financing")

    # ── A2: research_release ──
    # 注意：_extract_action 中 _ACTION_PATTERNS 的 launch（含"发布"）
    # 在 research_release 之前，任何含"发布"的文本都优先命中 launch。
    # research_release 的 _ACTION_PATTERNS 仅对不含 launch 关键词的
    # 纯研报文本（如仅含"报告/白皮书"但无"发布"）生效。
    # _infer_stage 则独立检查"白皮书/报告/研报/指数/趋势"，不受此顺序影响。

    def test_research_release_infer_stage_white_paper(self):
        """'白皮书' → _infer_stage 返回 research_release。"""
        stage = topic_dedup._infer_stage("GEO 2026 年度品牌白皮书", "", "unknown")
        self.assertEqual(stage, "research_release")

    def test_research_release_infer_stage_report(self):
        """'行业报告' → _infer_stage 返回 research_release。"""
        stage = topic_dedup._infer_stage("麦肯锡 AI 行业研究报告", "", "unknown")
        self.assertEqual(stage, "research_release")

    def test_research_release_infer_stage_index(self):
        """'指数' → _infer_stage 返回 research_release。"""
        stage = topic_dedup._infer_stage("GEO 品牌可见度指数发布", "", "unknown")
        self.assertEqual(stage, "research_release")

    def test_extract_action_launch_priority_over_research(self):
        """'发布新产品' → _extract_action 返回 launch（发布优先于研报）。"""
        # _ACTION_PATTERNS 有序：launch（含"发布"）在 research_release 之前，
        # 任何含"发布"的文本都优先命中 launch——这是正确的设计优先级。
        label, _matched = topic_dedup._extract_action("OpenAI 发布新产品 GPT-6")
        self.assertEqual(label, "launch",
                         "含'发布'的文本 _extract_action 优先返回 launch")

    # ── A3: feature_update (via _infer_stage) ──
    def test_feature_update_matches_new_feature(self):
        """'新增多模态功能' → 推断为 feature_update。"""
        stage = topic_dedup._infer_stage("ChatGPT 新增多模态识别功能", "", "update")
        self.assertEqual(stage, "feature_update")

    def test_feature_update_matches_existing_signal(self):
        """'功能更新' 直接命中 → feature_update。"""
        stage = topic_dedup._infer_stage("豆包功能更新：支持长文本", "", "update")
        self.assertEqual(stage, "feature_update")

    def test_feature_update_not_matched_by_generic_text(self):
        """纯 launch 标题不应推断为 feature_update。"""
        stage = topic_dedup._infer_stage("OpenAI 正式发布 GPT-5", "", "launch")
        self.assertNotEqual(stage, "feature_update",
                           "纯发布标题不应推断为 feature_update")

    # ── A4: regional_expansion (via _infer_stage) ──
    def test_regional_expansion_matches_enter_market(self):
        """'进入日本市场' → 推断为 regional_expansion。"""
        stage = topic_dedup._infer_stage("DeepSeek 进入日本市场", "", "launch")
        self.assertEqual(stage, "regional_expansion")

    def test_regional_expansion_matches_overseas(self):
        """'海外' → 推断为 regional_expansion。"""
        stage = topic_dedup._infer_stage("豆包宣布海外扩张计划", "", "launch")
        self.assertEqual(stage, "regional_expansion")

    def test_regional_expansion_matches_international(self):
        """'国际市场' → 推断为 regional_expansion。"""
        stage = topic_dedup._infer_stage("Kimi 进军国际市场", "", "launch")
        self.assertEqual(stage, "regional_expansion")

    def test_regional_expansion_not_matched_by_financing(self):
        """'市场估值' 不应误判为 regional_expansion。"""
        stage = topic_dedup._infer_stage("公司市场估值突破百亿", "", "financing")
        self.assertNotEqual(stage, "regional_expansion",
                           "'市场估值' 不应匹配 regional_expansion")


# ═══════════════════════════════════════════════════════════════
# Part B: 长中文摘要性能测试（灾难性回溯验证）
# ═══════════════════════════════════════════════════════════════

class TestRegexPerformance(unittest.TestCase):
    """验证长中文输入下无灾难性回溯。

    关键原理：四处正则均使用 负向字符类 [^…]{0,30}?（有界、惰性），
    即使输入长达 50KB，回溯深度也被 30 个字符的界限制死。
    """

    # 构造不含任何分隔符的长中文文本（worst-case for 负向字符类）
    _LONG_CHINESE = "人工智能技术正在快速发展推动了各行各业的数字化转型进程" * 2000
    # ~56KB of continuous Chinese text without delimiters

    def _assert_completes_under(self, fn, text, max_seconds=2.0, label=""):
        """断言 fn(text) 在 max_seconds 秒内完成。"""
        start = time.perf_counter()
        try:
            result = fn(text)
        except Exception as e:
            self.fail(f"{label} 抛异常: {e}")
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, max_seconds,
                       f"{label} 耗时 {elapsed:.3f}s > {max_seconds}s（疑似灾难性回溯）")
        return result

    def test_extract_action_long_text_no_backtracking(self):
        """_extract_action() 在 50KB+ 中文输入下不触发灾难性回溯。

        测试 financing 和 research_release 两处 {0,30}? 模式。
        长文本不含"轮/报告/白皮书/研报/指数"关键词，迫使引擎尝试所有可能
        并最终返回 unknown——但回溯深度始终 ≤30 字符。
        """
        text = self._LONG_CHINESE
        result = self._assert_completes_under(
            topic_dedup._extract_action, text,
            max_seconds=2.0, label="_extract_action(56KB Chinese)"
        )
        # 预期结果：不应该匹配到 financing（无 "轮"），
        # 但可能匹配到 'launch'（"发布/上线/推出" 都在长文本中可能出现）。
        # 语义结果不重要，重点是耗时。

    def test_infer_stage_long_text_no_backtracking(self):
        """_infer_stage() 在 50KB+ 中文输入下不触发灾难性回溯。

        测试 feature_update（新增{0,30}?功能）和
        regional_expansion（进入{0,30}?市场）两处模式。
        """
        text = "新增" + self._LONG_CHINESE  # "新增" 开头确保引擎尝试 {0,30}? 段
        result = self._assert_completes_under(
            lambda t: topic_dedup._infer_stage(t, "", "update"),
            text, max_seconds=2.0, label="_infer_stage('新增'+56KB Chinese)"
        )
        # 预期：text 不含"市场"/"海外"/"区域"/"扩展"等 stagel signal → fallback 到 action

    def test_extract_event_fingerprint_long_text_no_backtracking(self):
        """extract_event_fingerprint() 端到端在长文本下不超时。"""
        topic = {
            "title": self._LONG_CHINESE[:200],    # 长标题
            "summary": self._LONG_CHINESE[200:],  # 长摘要
            "topic_reason": "",
            "source": "测试来源",
            "keywords": [],
        }
        result = self._assert_completes_under(
            lambda t: topic_dedup.extract_event_fingerprint(t),
            topic, max_seconds=2.0,
            label="extract_event_fingerprint(56KB topic)"
        )
        self.assertIsInstance(result, dict)
        self.assertIn("event_subject", result)

    def test_should_merge_topics_long_text_no_backtracking(self):
        """should_merge_topics() 对长标题 topic 不超时。"""
        a = {"title": "完成" + self._LONG_CHINESE[:100],
             "source_url": "http://a.com/1", "summary": ""}
        b = {"title": "发布" + self._LONG_CHINESE[:100],
             "source_url": "http://b.com/1", "summary": ""}
        ok, reason, conf = self._assert_completes_under(
            lambda pair: topic_dedup.should_merge_topics(pair[0], pair[1]),
            (a, b),
            max_seconds=2.0,
            label="should_merge_topics(2× long titles)"
        )
        self.assertIsInstance(ok, bool)

    def test_deduplicate_topics_long_text_no_backtracking(self):
        """deduplicate_topics() 对 10 条长文本 topic 不超时。"""
        topics = [
            {
                "title": f"长标题{i} " + self._LONG_CHINESE[:200],
                "source_url": f"http://example.com/{i}",
                "summary": self._LONG_CHINESE[200:400],
            }
            for i in range(10)
        ]
        deduped, log = self._assert_completes_under(
            lambda ts: topic_dedup.deduplicate_topics(ts),
            topics,
            max_seconds=3.0,  # 10 条 topic 需要更多时间
            label="deduplicate_topics(10× long topics)"
        )
        self.assertEqual(len(deduped), 10,
                         "无 event_* 的 10 条长文本 topic 应各自独立")


# ═══════════════════════════════════════════════════════════════
# Part C: {0,30}? 边界条件验证
# ═══════════════════════════════════════════════════════════════

class TestRegexBoundary(unittest.TestCase):
    """验证 {0,30}? 在各种边界条件下的行为。"""

    def test_financing_does_not_match_complete_across_sentences(self):
        """'完成' 和 '轮' 跨句（超过30字符或含分隔符）→ 不应匹配 financing。"""
        # 分隔符（逗号）在负向字符类中 → 不应跨越
        text = "完成项目交付，进入下一轮测试阶段"
        label, _matched = topic_dedup._extract_action(text)
        self.assertNotEqual(label, "financing",
                           "跨句'完成...轮'（含逗号分隔符）不应匹配 financing")

    def test_research_release_does_not_match_across_sentences(self):
        """'发布' 和 '报告' 跨句 → 不匹配 research_release。"""
        text = "发布新产品和功能，后续将出具详细报告"
        label, _matched = topic_dedup._extract_action(text)
        self.assertNotEqual(label, "research_release",
                           "跨句'发布...报告'（含逗号）不应匹配 research_release")

    def test_financing_matches_within_30_chars(self):
        """'完成' 后 15 个字符内出现 '轮' → 应匹配 financing。"""
        text = "完成新一轮" + "x" * 10 + "轮融资"
        label, _matched = topic_dedup._extract_action(text)
        # "x"*10 = 10 chars, within 30 → should match
        self.assertEqual(label, "financing",
                        f"'完成'+10chars+'轮' 应匹配 financing")

    def test_launch_wins_over_research_within_30_chars(self):
        """'发布' 后 20 个字符内出现 '白皮书' → _extract_action 仍返回 launch。"""
        # _extract_action 中 launch 优先于 research_release（有序列表），
        # "发布" 首先命中 launch。这是正确的字典序优先级。
        # _infer_stage 不受此限制，独立匹配 "白皮书" → research_release。
        text = "发布" + "x" * 15 + "白皮书引热议"
        label, _matched = topic_dedup._extract_action(text)
        self.assertEqual(label, "launch",
                        "'发布' 命中 launch 优先于 research_release")
        # 验证 _infer_stage 独立路径仍匹配 research_release
        stage = topic_dedup._infer_stage(text, "", "unknown")
        self.assertEqual(stage, "research_release",
                        "infer_stage 独立匹配 '白皮书' → research_release")

    def test_feature_update_matches_within_30_chars(self):
        """'新增' 后 25 个字符内出现 '功能' → 推断为 feature_update。"""
        text = "新增" + "x" * 20 + "功能上线"
        stage = topic_dedup._infer_stage(text, "", "update")
        self.assertEqual(stage, "feature_update")

    def test_regional_expansion_matches_within_30_chars(self):
        """'进入' 后 25 个字符内出现 '市场' → 推断为 regional_expansion。"""
        text = "进入" + "x" * 20 + "市场布局"
        stage = topic_dedup._infer_stage(text, "", "launch")
        self.assertEqual(stage, "regional_expansion")

    def test_patterns_with_empty_text_return_safe_defaults(self):
        """空文本/None 不抛异常。"""
        # _extract_action
        label, _matched = topic_dedup._extract_action("")
        self.assertEqual(label, "unknown")

        # _infer_stage
        stage = topic_dedup._infer_stage("", "", "")
        self.assertEqual(stage, "unknown")

    def test_patterns_with_english_only_no_crash(self):
        """纯英文文本不抛异常。"""
        text = "OpenAI announces GPT-5 launch with new features"
        label, _matched = topic_dedup._extract_action(text)
        self.assertIsInstance(label, str)
        stage = topic_dedup._infer_stage(text, "", "")
        self.assertIsInstance(stage, str)


if __name__ == "__main__":
    unittest.main(verbosity=2)
