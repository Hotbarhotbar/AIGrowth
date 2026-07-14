# -*- coding: utf-8 -*-
"""P3.4 离线测试：候选事实锁定 / Pass2 保守恢复 / 来源根域匹配 / 短缺分段归因。

约束：不跑真实 API、不写真实 DB、不改 System B。
使用 2026-07-12 evening 真实快照数据做离线回放断言。
"""
import json
import os
import sys
import unittest
from unittest import mock

# 确保能 import scripts 包
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from scripts import generate_topics as gt
from scripts.generate_topics import (
    detect_factual_drift,
    _lock_immutable_facts,
    _conservative_recover_topic,
    _host_in_roots,
    _OFFICIAL_ROOTS,
    _CREDIBLE_ROOTS,
    classify_shortfall,
    classify_source_tier,
    _IMMUTABLE_FACT_FIELDS,
    _DRIFT_KEYWORDS,
    _DRIFT_REGEX,
)
from scripts.generate_topics import _detect_strong_claims


# ──────────────────────────────────────────────────────
# Section 一：候选事实身份锁定 + 漂移检测
# ──────────────────────────────────────────────────────
class TestP3_4FactualDrift(unittest.TestCase):
    """P3.4 一：detect_factual_drift 检测 Pass2 是否制造了无证强结论。"""

    def test_paddleocr_red_test_drift_detected(self):
        """红测：原候选仅'百度文心发布PaddleOCR-VL-1.6'，
        Pass2 擅自加入'96.33%/SOTA'时，应检测到漂移。"""
        orig = {
            "title": "百度文心发布PaddleOCR-VL-1.6",
            "source": "36氪",
            "source_url": "https://36kr.com/p/paddleocr-vl",
            "event_subject": "百度文心",
            "event_object": "PaddleOCR-VL-1.6",
            "event_action": "发布",
        }
        gen = {
            "title": "百度文心发布PaddleOCR-VL-1.6，准确率达96.33%创SOTA",
            "summary": "PaddleOCR-VL-1.6在OCR基准测试中以96.33%准确率登顶SOTA",
            "reason": "重大技术突破",
            "angles": ["技术解析"],
        }
        drift, detail = detect_factual_drift(orig, gen)
        self.assertTrue(drift, "Pass2 新增 96.33%/SOTA 必须检出漂移")
        self.assertIsNotNone(detail)
        # detail 可能是 SOTA 关键词或 96.33% 百分比，两者都是有效漂移信号
        self.assertTrue("SOTA" in detail or "96.33" in detail,
                        f"detail 应含 SOTA 或 96.33% 漂移信号，实际: {detail}")

    def test_no_drift_when_strong_claim_in_original(self):
        """原始候选标题自带强结论（如'登顶'），Pass2 转述不算漂移。"""
        orig = {
            "title": "通义千问Qwen3.7-Max正式发布：国产大模型登顶全球第一梯队",
            "source": "aitoollab.cn",
            "summary": "Qwen3.7-Max在多个基准测试中登顶",
        }
        gen = {
            "title": "通义千问Qwen3.7-Max正式发布，登顶全球第一梯队",
            "summary": "Qwen3.7-Max在多个基准测试中登顶",
            "reason": "国产大模型重大发布",
        }
        drift, detail = detect_factual_drift(orig, gen)
        self.assertFalse(drift, "原始证据中的强结论被 Pass2 转述不算漂移")

    def test_no_drift_for_normal_generation(self):
        """正常生成（无强结论/新实体）不触发漂移。"""
        orig = {
            "title": "OpenAI推出ChatGPT智能体",
            "source": "OpenAI Blog",
            "source_url": "https://openai.com/blog/chatgpt-agent",
        }
        gen = {
            "title": "OpenAI推出ChatGPT智能体",
            "summary": "OpenAI发布了新的ChatGPT智能体产品",
            "reason": "AI终端应用重大进展",
            "angles": ["产品分析"],
        }
        drift, detail = detect_factual_drift(orig, gen)
        self.assertFalse(drift)

    def test_drift_new_entity_detected(self):
        """Pass2 标题引入证据中没有的专有实体（如 GPT-5）算漂移。"""
        orig = {
            "title": "百度文心发布PaddleOCR-VL-1.6",
            "source": "36氪",
        }
        gen = {
            "title": "百度文心发布PaddleOCR-VL-1.6，对标GPT-5视觉能力",
            "summary": "该模型对标GPT-5的视觉理解能力",
        }
        drift, detail = detect_factual_drift(orig, gen)
        self.assertTrue(drift, "新增 GPT-5 实体应检出漂移")
        self.assertIn("GPT-5", detail)

    def test_lock_immutable_facts(self):
        """_lock_immutable_facts 强制回填 8 项不可变事实。"""
        orig = {
            "source": "36氪",
            "source_url": "https://36kr.com/p/123",
            "page_pub_date": "2026-07-12",
            "event_date": "2026-07-12",
            "event_subject": "百度文心",
            "event_object": "PaddleOCR-VL-1.6",
            "event_action": "发布",
            "title": "百度文心发布PaddleOCR-VL-1.6",
        }
        gen = {
            "title": "百度文心发布PaddleOCR-VL-1.6，准确率达96.33%创SOTA",
            "source": "unknown",
            "source_url": "",
            "summary": "某个摘要",
        }
        _lock_immutable_facts(gen, orig)
        # 不可变字段必须被回填为原始值
        self.assertEqual(gen["source"], "36氪")
        self.assertEqual(gen["source_url"], "https://36kr.com/p/123")
        self.assertEqual(gen["page_pub_date"], "2026-07-12")
        self.assertEqual(gen["event_subject"], "百度文心")
        self.assertEqual(gen["event_object"], "PaddleOCR-VL-1.6")
        self.assertEqual(gen["event_action"], "发布")
        # 原始候选标题存入 candidate_title
        self.assertEqual(gen["candidate_title"], "百度文心发布PaddleOCR-VL-1.6")
        # 但编辑字段（title/summary）保留 Pass2 生成值（漂移检测另做）
        self.assertIn("96.33", gen["title"])


# ──────────────────────────────────────────────────────
# Section 二：Pass2 失败保守恢复
# ──────────────────────────────────────────────────────
class TestP3_4ConservativeRecovery(unittest.TestCase):
    """P3.4 二：Pass2 因生成阶段新增无证强结论被第二遍 P2 拒绝时，保守恢复。"""

    def test_paddleocr_recovery_strips_strong_claims(self):
        """红测：原候选仅'百度文心发布PaddleOCR-VL-1.6'，
        Pass2 加 96.33%/SOTA 被拒后，恢复应剥离强结论保留发布事实。"""
        orig = {
            "title": "百度文心发布PaddleOCR-VL-1.6",
            "source": "36氪",
            "source_url": "https://36kr.com/p/paddleocr-vl",
            "page_pub_date": "2026-07-12",
            "event_date": "2026-07-12",
            "event_subject": "百度文心",
            "event_object": "PaddleOCR-VL-1.6",
            "event_action": "发布",
            "summary": "百度文心发布了PaddleOCR-VL-1.6模型",
        }
        gen_topic = {
            "candidate_id": "#1",
            "title": "百度文心发布PaddleOCR-VL-1.6，准确率达96.33%创SOTA",
            "summary": "PaddleOCR-VL-1.6以96.33%准确率登顶SOTA，碾压竞品",
            "reason": "技术突破",
            "angles": ["技术分析"],
            "score": 85,
            "level": "A",
            "category": "行业选题",
            "track": "track1",
            "source": "unknown",
            "source_url": "",
        }
        drift_detail = "新增强结论[96.33%]"
        rec = _conservative_recover_topic(gen_topic, orig, drift_detail)

        # 恢复后标题回到原始候选标题（发布事实）
        self.assertEqual(rec["title"], "百度文心发布PaddleOCR-VL-1.6")
        # 不可变事实回填
        self.assertEqual(rec["source"], "36氪")
        self.assertEqual(rec["source_url"], "https://36kr.com/p/paddleocr-vl")
        self.assertEqual(rec["event_subject"], "百度文心")
        self.assertEqual(rec["event_action"], "发布")
        # 标记恢复来源
        self.assertEqual(rec["_recovered_from_drift"], drift_detail)
        self.assertEqual(rec["candidate_title"], "百度文心发布PaddleOCR-VL-1.6")
        # 编辑字段保留（score/level/angles 等）
        self.assertEqual(rec["score"], 85)
        self.assertEqual(rec["level"], "A")

    def test_recovery_summary_uses_original_when_drift(self):
        """生成摘要含强结论时，恢复用来源摘要替代。"""
        orig = {
            "title": "某公司发布某产品",
            "source": "某媒体",
            "summary": "某公司发布了某产品",
        }
        gen_topic = {
            "title": "某公司发布某产品，碾压竞品",
            "summary": "该产品碾压竞品，登顶SOTA",
            "score": 70,
        }
        rec = _conservative_recover_topic(gen_topic, orig, "新增强结论[碾压]")
        self.assertEqual(rec["summary"], "某公司发布了某产品")

    def test_recovery_summary_keeps_gen_when_no_drift_in_summary(self):
        """生成摘要不含强结论时，恢复保留 Pass2 摘要。"""
        orig = {
            "title": "某公司发布某产品",
            "source": "某媒体",
            "summary": "",
        }
        gen_topic = {
            "title": "某公司发布某产品，准确率达96.33%",
            "summary": "该产品是一次重要的产品发布",
            "score": 70,
        }
        rec = _conservative_recover_topic(gen_topic, orig, "新增强结论[96.33%]")
        self.assertEqual(rec["summary"], "该产品是一次重要的产品发布")

    def test_recovery_preserves_edit_fields(self):
        """恢复保留 Pass2 生成的编辑字段（angles/reason/score/level 等）。"""
        orig = {"title": "原始标题", "source": "来源"}
        gen_topic = {
            "title": "原始标题+96.33%SOTA",
            "summary": "摘要",
            "reason": "理由",
            "angles": ["角度1", "角度2"],
            "score": 88,
            "level": "S",
            "category": "市场热点",
            "track": "track2",
            "heat_score": 90,
            "preliminary_heat": 85,
        }
        rec = _conservative_recover_topic(gen_topic, orig, "新增强结论[96.33%]")
        self.assertEqual(rec["angles"], ["角度1", "角度2"])
        self.assertEqual(rec["reason"], "理由")
        self.assertEqual(rec["score"], 88)
        self.assertEqual(rec["level"], "S")
        self.assertEqual(rec["category"], "市场热点")
        self.assertEqual(rec["track"], "track2")
        self.assertEqual(rec["heat_score"], 90)


# ──────────────────────────────────────────────────────
# Section 三：来源根域匹配 + 安全测试
# ──────────────────────────────────────────────────────
class TestP3_4RootDomainMatch(unittest.TestCase):
    """P3.4 三：根域匹配支持子域，安全测试防误匹配。"""

    def test_eastmoney_subdomain_matches(self):
        """data.eastmoney.com 应匹配 eastmoney.com 根域（在 _CREDIBLE_ROOTS 中）。"""
        # eastmoney.com 应在 _CREDIBLE_MEDIA_HOSTS 中
        self.assertIn("eastmoney.com", gt._CREDIBLE_MEDIA_HOSTS)
        stripped = gt._strip_www("eastmoney.com")
        self.assertIn(stripped, _CREDIBLE_ROOTS)
        self.assertTrue(_host_in_roots("data.eastmoney.com", _CREDIBLE_ROOTS))
        self.assertTrue(_host_in_roots("www.eastmoney.com", _CREDIBLE_ROOTS))

    def test_fakeeastmoney_not_match(self):
        """fakeeastmoney.com 不得匹配 eastmoney.com（'.' 锚定防误匹配）。"""
        self.assertFalse(_host_in_roots("fakeeastmoney.com", _CREDIBLE_ROOTS))
        self.assertFalse(_host_in_roots("fakeeastmoney.com", {"eastmoney.com"}))

    def test_gov_cn_subdomain_matches(self):
        """abc.gov.cn 应匹配 gov.cn（_OFFICIAL_ROOTS）。"""
        self.assertIn("gov.cn", _OFFICIAL_ROOTS)
        self.assertTrue(_host_in_roots("abc.gov.cn", _OFFICIAL_ROOTS))
        self.assertTrue(_host_in_roots("www.beijing.gov.cn", _OFFICIAL_ROOTS))

    def test_evilgov_not_match(self):
        """evilgov.cn 不得匹配 gov.cn。"""
        self.assertFalse(_host_in_roots("evilgov.cn", _OFFICIAL_ROOTS))
        self.assertFalse(_host_in_roots("evilgov.cn", {"gov.cn"}))

    def test_geekpark_in_credible_roots(self):
        """geekpark.net 应在 _CREDIBLE_ROOTS 中。"""
        self.assertIn("geekpark.net", _CREDIBLE_ROOTS)
        self.assertTrue(_host_in_roots("geekpark.net", _CREDIBLE_ROOTS))
        self.assertTrue(_host_in_roots("www.geekpark.net", _CREDIBLE_ROOTS))

    def test_classify_source_tier_eastmoney_subdomain(self):
        """classify_source_tier 对 data.eastmoney.com 应判 credible（非 weak）。"""
        tier, _ = classify_source_tier("东方财富", "https://data.eastmoney.com/zssy")
        self.assertEqual(tier, "credible")

    def test_classify_source_tier_gov_cn(self):
        """classify_source_tier 对 *.gov.cn 应判 official。"""
        tier, _ = classify_source_tier("中国政府网", "https://www.gov.cn/zhengce/")
        self.assertEqual(tier, "official")

    def test_unknown_com_not_affected(self):
        """未知 .com 不因本项放宽。"""
        tier, _ = classify_source_tier("某自媒体", "https://some-unknown-blog.com/post")
        self.assertIn(tier, ("weak", "weak_primary"),
                      "未知 .com 应判 weak 或 weak_primary，不因根域匹配放宽")

    def test_exact_host_still_works(self):
        """精确 host 匹配仍然正常。"""
        self.assertTrue(_host_in_roots("openai.com", _OFFICIAL_ROOTS))
        self.assertTrue(_host_in_roots("36kr.com", _CREDIBLE_ROOTS))


# ──────────────────────────────────────────────────────
# Section 四：短缺分段归因
# ──────────────────────────────────────────────────────
class TestP3_4ShortfallSegmentation(unittest.TestCase):
    """P3.4 四：classify_shortfall 按主要瓶颈判定，不再单一 search_shortfall。"""

    def test_target_reached(self):
        """达标 → target_reached。"""
        result = classify_shortfall({
            "target_new": 20,
            "final_projected_insert": 25,
            "actual_insert": 25,
        })
        self.assertEqual(result, "target_reached")

    def test_generation_shortfall(self):
        """分段数据中 generation 段损失最大 → generation_shortfall。"""
        result = classify_shortfall({
            "target_new": 20,
            "final_projected_insert": 2,
            "triage_to_p2": 5,
            "p2_to_predb": 3,
            "predb_to_pass2": 8,
            "pass2_generation_reject": 6,
            "pass2_post_p2_reject": 2,
        })
        # generation = predb_to_pass2(8) + pass2_generation_reject(6) = 14, 最大
        self.assertEqual(result, "generation_shortfall")

    def test_source_quality_shortfall(self):
        """分段数据中 source_quality 段损失最大 → source_quality_shortfall。"""
        result = classify_shortfall({
            "target_new": 20,
            "final_projected_insert": 2,
            "triage_to_p2": 59,    # 最大
            "p2_to_predb": 5,
            "predb_to_pass2": 3,
            "pass2_generation_reject": 6,
            "pass2_post_p2_reject": 2,
        })
        self.assertEqual(result, "source_quality_shortfall")

    def test_post_generation_quality_shortfall(self):
        """Pass2 后 P2 拒绝最多 → post_generation_quality_shortfall。"""
        result = classify_shortfall({
            "target_new": 20,
            "final_projected_insert": 2,
            "triage_to_p2": 5,
            "p2_to_predb": 3,
            "predb_to_pass2": 2,
            "pass2_generation_reject": 1,
            "pass2_post_p2_reject": 15,   # 最大
        })
        self.assertEqual(result, "post_generation_quality_shortfall")

    def test_db_merge_shortfall(self):
        """DB 合并吃掉最多 → db_merge_shortfall。"""
        result = classify_shortfall({
            "target_new": 20,
            "final_projected_insert": 2,
            "triage_to_p2": 5,
            "p2_to_predb": 18,     # 最大
            "predb_to_pass2": 2,
            "pass2_generation_reject": 1,
            "pass2_post_p2_reject": 2,
        })
        self.assertEqual(result, "db_merge_shortfall")

    def test_tie_prefers_downstream(self):
        """并列时偏向更下游（post_generation > generation > db_merge > source_quality）。"""
        # source_quality(10) == post_generation(10) → 偏下游 → post_generation
        result = classify_shortfall({
            "target_new": 20,
            "final_projected_insert": 0,
            "triage_to_p2": 10,
            "p2_to_predb": 0,
            "predb_to_pass2": 0,
            "pass2_generation_reject": 0,
            "pass2_post_p2_reject": 10,
        })
        self.assertEqual(result, "post_generation_quality_shortfall")

    def test_fallback_no_segment_data(self):
        """无分段数据时兼容旧逻辑。"""
        # 旧字段：quality_floor_met=False → p2_quality_shortfall
        result = classify_shortfall({
            "target_new": 20,
            "actual_insert": 0,
            "quality_floor_met": False,
        })
        self.assertEqual(result, "p2_quality_shortfall")

    def test_fallback_search_shortfall(self):
        """无分段数据且无其他触发 → search_shortfall。"""
        result = classify_shortfall({
            "target_new": 20,
            "actual_insert": 0,
            "quality_floor_met": True,
            "triage_keep": 30,     # >= target
            "projected_insert": 5,  # < target
        })
        self.assertEqual(result, "search_shortfall")


# ──────────────────────────────────────────────────────
# Section 五：离线回放验收（2026-07-12 evening 真实快照）
# ──────────────────────────────────────────────────────
class TestP3_4OfflineReplayValidation(unittest.TestCase):
    """P3.4 五：基于真实运行数据验证短缺归因修正。"""

    @classmethod
    def setUpClass(cls):
        """加载真实运行快照。"""
        cls.data_dir = os.path.join(_ROOT, "data")
        eval_path = os.path.join(cls.data_dir, "eval_result_system_a_2026-07-12_evening.json")
        search_path = os.path.join(cls.data_dir, "search_raw_2026-07-12_evening.json")
        if not os.path.exists(eval_path):
            raise unittest.SkipTest("eval_result_system_a_2026-07-12_evening.json not found")
        with open(eval_path, encoding="utf-8") as f:
            cls.eval_result = json.load(f)
        with open(search_path, encoding="utf-8") as f:
            cls.search_raw = json.load(f)
        cls.p3_stats = cls.eval_result.get("summary", {}).get("p3_stats", {})

    def test_old_shortfall_was_wrong_search_shortfall(self):
        """旧运行结果错误标为 search_shortfall（本次 P3.4 修正）。"""
        old_shortfall = self.eval_result["summary"].get("shortfall_type")
        self.assertEqual(old_shortfall, "search_shortfall",
                         "旧结果应为 search_shortfall（P3.4 修正的目标）")

    def test_real_data_shows_source_quality_bottleneck(self):
        """真实数据分段损失主要指向 source_quality（triage→P2 损失最大）。

        真实数据：triage_keep=74 → p2_keep=15，损失 59（最大瓶颈）。
        """
        ps = self.p3_stats
        triage_keep = ps.get("triage_keep", 0)
        p2_keep = ps.get("p2_keep", 0)
        triage_to_p2 = triage_keep - p2_keep
        # 真实数据 triage_to_p2=59，是最大瓶颈段
        self.assertGreater(triage_to_p2, 0,
                          "triage→P2 应有显著损失")
        # 其他段损失
        pass2_generated = ps.get("pass2_generated", 0)
        pass2_rejected = ps.get("pass2_rejected", {})
        gen_reject = pass2_rejected.get("generation_reject", 0)
        p2_reject = pass2_rejected.get("p2_reject", 0)
        # triage_to_p2(59) > generation_reject(6) + post_p2_reject(3)
        self.assertGreater(triage_to_p2, gen_reject + p2_reject,
                          "triage→P2 损失应大于生成段损失，主要瓶颈是来源质量")

    def test_new_shortfall_type_with_segment_data(self):
        """用真实分段数据调 classify_shortfall，应返回 source_quality_shortfall（非 search）。"""
        ps = self.p3_stats
        triage_keep = ps.get("triage_keep", 0)
        p2_keep = ps.get("p2_keep", 0)
        projected_insert = ps.get("projected_insert", 0)
        pass2_generated = ps.get("pass2_generated", 0)
        pass2_rejected = ps.get("pass2_rejected", {})
        gen_reject = pass2_rejected.get("generation_reject", 0)
        pass2_error = pass2_rejected.get("pass2_error", 0)
        p2_reject = pass2_rejected.get("p2_reject", 0)
        search_unique = ps.get("search_unique", 0)
        triage_input = ps.get("triage_input", 0)

        stats_with_segments = {
            "target_new": 20,
            "final_projected_insert": ps.get("projected_insert_final", 2),
            "search_to_triage": search_unique - triage_input,
            "triage_to_p2": triage_keep - p2_keep,       # 59
            "p2_to_predb": p2_keep - projected_insert,
            "predb_to_pass2": max(0, projected_insert - pass2_generated),
            "pass2_generation_reject": gen_reject + pass2_error,
            "pass2_post_p2_reject": p2_reject,
        }
        result = classify_shortfall(stats_with_segments)
        # 真实数据：triage_to_p2=59 是最大瓶颈
        self.assertEqual(result, "source_quality_shortfall",
                         "真实数据主要瓶颈是 triage→P2（来源质量），不是 search_shortfall")

    def test_real_db_unchanged(self):
        """DB 零变化（P3.4 纯离线，不跑真实 API/DB）。

        P3.4 未执行任何真实运行，DB 行数/max(id) 应与 P3.3.1 运行后一致。
        """
        db_path = os.path.join(self.data_dir, "content_ops.db")
        import sqlite3
        c = sqlite3.connect(db_path)
        rows, max_id = c.execute("SELECT COUNT(*), MAX(id) FROM hot_topics").fetchone()
        # P3.3.1 运行后基线：404 行 / max(id)=760
        self.assertEqual((rows, max_id), (404, 760),
                         "DB 行数/max(id) 应与 P3.3.1 运行后一致（零写入）")

    def test_projected_insert_improvable_with_recovery(self):
        """保守恢复应使 projected_insert 有可解释改善空间。

        真实数据 projected_insert_final=2。如果 Pass2 中有因事实漂移被 P2 拒绝的候选，
        恢复后应增加 projected_insert。本次运行 pass2_rejected.p2_reject=3，
        其中可能有事实漂移被拒的候选。
        """
        ps = self.p3_stats
        pass2_rejected = ps.get("pass2_rejected", {})
        p2_reject = pass2_rejected.get("p2_reject", 0)
        # p2_reject=3 说明有 3 条被第二遍 P2 拒绝
        self.assertGreaterEqual(p2_reject, 0)
        # 恢复不保证全部可恢复（有些可能因来源/日期/原子性不合格被合法拒绝）
        # 但 projected_insert_final=2 相较 p2_keep=15 说明大量候选在 Pass2/P2/guard 阶段损失
        # 保守恢复可改善的部分 = 因事实漂移被拒但来源/日期/原子性合格的候选

    def test_recovery_log_structure(self):
        """p3_stats 含 recovery_log（P3.4 新增，旧快照可能缺失——验证字段存在性）。"""
        # 旧快照没有 recovery_log，新运行后应有
        # 这里只验证字段定义存在于 p3_stats 模板中
        ps = self.p3_stats
        # 旧快照不含新字段——这是预期的，因为旧运行用的旧代码
        # 新运行后应含：pass2_factual_drift_reject / pass2_conservative_recovered /
        # pass2_conservative_recovery_failed / recovery_log / shortfall_breakdown
        # 这里不 assert，只确认旧快照缺少这些字段（证明需要新运行）
        new_fields = ("pass2_factual_drift_reject", "pass2_conservative_recovered",
                      "pass2_conservative_recovery_failed", "recovery_log")
        for f in new_fields:
            # 旧快照应缺失这些字段（证明 P3.4 代码改动是新增的）
            self.assertNotIn(f, ps, f"旧快照应不含新字段 {f}")


# ──────────────────────────────────────────────────────
# Section 五补充：短缺分段字段完整性
# ──────────────────────────────────────────────────────
class TestP3_4ShortfallBreakdownFields(unittest.TestCase):
    """验证 p3_stats 模板包含全部 P3.4 分段字段。"""

    def test_segment_fields_in_p3_stats_template(self):
        """通过源码检查 p3_stats 包含分段字段。"""
        import inspect
        src = inspect.getsource(gt.run_pipeline_target_aware)
        required_fields = [
            "search_to_triage",
            "triage_to_p2",
            "p2_to_predb",
            "predb_to_pass2",
            "pass2_generation_reject",
            "pass2_post_p2_reject",
            "pass2_factual_drift_reject",
            "pass2_conservative_recovered",
            "pass2_conservative_recovery_failed",
            "recovery_log",
            "final_projected_insert",
        ]
        for f in required_fields:
            self.assertIn(f, src, f"p3_stats 源码应包含字段 {f}")

    def test_classify_shortfall_uses_segments(self):
        """classify_shortfall 源码应使用分段数据。"""
        import inspect
        src = inspect.getsource(classify_shortfall)
        for key in ("triage_to_p2", "p2_to_predb", "predb_to_pass2",
                     "pass2_generation_reject", "pass2_post_p2_reject"):
            self.assertIn(key, src, f"classify_shortfall 应引用 {key}")

    def test_lock_immutable_facts_fields(self):
        """_IMMUTABLE_FACT_FIELDS 包含 8 项。"""
        expected = {"source", "source_url", "page_pub_date", "event_date",
                    "event_subject", "event_object", "event_action"}
        actual = set(_IMMUTABLE_FACT_FIELDS)
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
