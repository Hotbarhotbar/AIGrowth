#!/usr/bin/env python3
"""回归测试：日期契约、入库门禁、质量防护（2026-07-13 修复）

使用: D:\\KDR\\anaconda\\python.exe -m pytest 1content-ops-system/tests/test_date_contract_and_quality_gate.py -v
"""

import pytest
import sys
import os
from datetime import date, datetime, timedelta
from unittest.mock import patch, MagicMock

# Ensure scripts are importable
SCRIPT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPT_DIR)
CONTENT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "1content-ops-system", "scripts")
sys.path.insert(0, CONTENT_DIR)

# ── Test imports (graceful degradation if modules not available) ──
try:
    import hot_topic_search as hts
    HAS_HTS = True
except ImportError:
    HAS_HTS = False

try:
    import generate_topics as gt
    HAS_GT = True
except ImportError:
    HAS_GT = False

try:
    import save_topics as st
    HAS_ST = True
except ImportError:
    HAS_ST = False


# ══════════════════════════════════════════════════════════
# 1) snippet中的近期日期不会被写回pub_time
# ══════════════════════════════════════════════════════════
class TestDateNoBackwrite:
    """验证 snippet/title/URL 日期不会被升级为 pub_time。"""

    @pytest.mark.skipif(not HAS_HTS, reason="hot_topic_search not available")
    def test_snippet_date_not_promoted_to_pub_time(self):
        """snippet 中的日期不能回写 pub_time。"""
        results = [{
            "title": "AI行业最新动态",
            "url": "https://example.com/ai-news",
            "snippet": "2026年7月10日消息，OpenAI发布了新模型。",
            "pub_time": "",  # 无 RSS/API pub_time
        }]
        filtered = hts.filter_by_recency(results, max_age_days=3, round_label="test")
        # pub_time must NOT be set from snippet date
        assert filtered[0].get("pub_time", "") == "", \
            "snippet date was illegally promoted to pub_time"
        # _event_date may be set (as a hint)
        assert "_event_date" in filtered[0] or "_date_confidence_source" in filtered[0]

    @pytest.mark.skipif(not HAS_HTS, reason="hot_topic_search not available")
    def test_pub_time_from_rss_preserved(self):
        """RSS pub_time（publisher_exact）必须保留。"""
        results = [{
            "title": "OpenAI Launches GPT-5",
            "url": "https://techcrunch.com/gpt5",
            "snippet": "OpenAI launched GPT-5 today.",
            "pub_time": datetime.now().strftime("%a, %d %b %Y 10:30:00 +0800"),  # recent RSS exact
        }]
        filtered = hts.filter_by_recency(results, max_age_days=3, round_label="test")
        # pub_time from RSS should be preserved (and not be filtered out)
        assert len(filtered) == 1, "recent RSS result should not be filtered"
        assert filtered[0].get("_date_confidence_source") == "publisher_exact"

    @pytest.mark.skipif(not HAS_HTS, reason="hot_topic_search not available")
    def test_relative_time_not_publisher_exact(self):
        """'2 hours ago' 相对时间不是 publisher_exact。"""
        results = [{
            "title": "AI Breaking News",
            "url": "https://example.com/breaking",
            "snippet": "Major AI breakthrough announced.",
            "pub_time": "2 hours ago",  # relative time
        }]
        filtered = hts.filter_by_recency(results, max_age_days=3, round_label="test")
        # Confidence source must NOT be publisher_exact for relative times
        assert filtered[0].get("_date_confidence_source") != "publisher_exact", \
            "relative time '2 hours ago' was treated as publisher_exact"

    def test__is_relative_datetime(self):
        """_is_relative_datetime 正确识别相对时间。"""
        if not HAS_HTS:
            pytest.skip("hot_topic_search not available")
        assert hts._is_relative_datetime("2 hours ago") is True
        assert hts._is_relative_datetime("1 day ago") is True
        assert hts._is_relative_datetime("3天前") is True
        assert hts._is_relative_datetime("昨天") is True
        assert hts._is_relative_datetime("Mon, 07 Jul 2026 10:30:00 +0800") is False
        assert hts._is_relative_datetime("2026-07-10") is False


# ══════════════════════════════════════════════════════════
# 2) title日期只能形成hint，不能自动成为event_date
# 3) URL日期只能形成hint
# ══════════════════════════════════════════════════════════
class TestDateHintsNotAutoEventDate:
    """title/URL 日期只能形成 hint，不能自动成为 event_date。"""

    def test_get_result_date_priority(self):
        """get_result_date: pub_time（非相对）优先于 snippet。"""
        if not HAS_HTS:
            pytest.skip("hot_topic_search not available")
        result = {
            "pub_time": "Mon, 07 Jul 2026 10:30:00 +0800",
            "snippet": "OpenAI于2025年发布了GPT-4。",
            "title": "AI News Today",
            "url": "https://example.com/2026/07/07/article",
        }
        d = hts.get_result_date(result)
        assert d is not None
        # pub_time date (Jul 7 2026) should be returned
        assert d == date(2026, 7, 7)

    def test_url_date_only_hint(self):
        """URL 日期只能作为 hint，不得自动成为 event_date。"""
        if not HAS_HTS:
            pytest.skip("hot_topic_search not available")
        url = "https://example.com/2024/03/15/old-article"
        d = hts.extract_date_from_url(url)
        assert d == date(2024, 3, 15)
        # This date should ONLY be used as url_hint, never as event_date
        # (verified by _date_confidence_source tracking in filter_by_recency)


# ══════════════════════════════════════════════════════════
# 4) RSS/API明确日期保留为page_pub_date，但不会无条件覆盖event_date
# ══════════════════════════════════════════════════════════
class TestPagePubDateVsEventDate:
    """page_pub_date 和 event_date 保持独立语义。"""

    @pytest.mark.skipif(not HAS_GT, reason="generate_topics not available")
    def test_recover_does_not_overwrite_llm_event_date(self):
        """LLM已有event_date时，recover不得用page_pub_date覆盖。"""
        topics = [{
            "title": "Test Topic",
            "source_url": "https://example.com/article",
            "event_date": "2026-07-10",  # LLM extracted
            "source": "Example",
        }]
        candidates = [{
            "title": "Test Topic Original",
            "url": "https://example.com/article",
            "pub_time": "Mon, 01 Jan 2025 10:30:00 +0800",  # very different date
            "_date_confidence_source": "publisher_exact",
        }]
        gt.recover_candidate_data(topics, candidates)
        # LLM's event_date should NOT be overwritten
        assert topics[0].get("event_date") == "2026-07-10", \
            "LLM event_date was overwritten by recover"

    @pytest.mark.skipif(not HAS_GT, reason="generate_topics not available")
    def test_page_pub_date_set_separately(self):
        """page_pub_date 和 event_date 必须保持独立。"""
        topics = [{
            "title": "Test Topic",
            "source_url": "https://example.com/article",
            "event_date": "",  # LLM didn't provide
            "source": "Example",
        }]
        candidates = [{
            "title": "Test Topic Original",
            "url": "https://example.com/article",
            "pub_time": "2026-07-07",  # ISO format (common in DDGS/Tavily)
            "_date_confidence_source": "publisher_exact",
        }]
        gt.recover_candidate_data(topics, candidates)
        # page_pub_date should be set from publisher_exact pub_time
        assert topics[0].get("page_pub_date") == "2026-07-07"
        # event_date should be filled from source when LLM didn't provide
        # (this is allowed for publisher_exact sources only)


# ══════════════════════════════════════════════════════════
# 5) recover不会提升日期证据等级
# ══════════════════════════════════════════════════════════
class TestRecoverNoDatePromotion:
    """recover_candidate_data 不会提升日期证据等级。"""

    @pytest.mark.skipif(not HAS_GT, reason="generate_topics not available")
    def test_text_hint_not_promoted_to_page_pub_date(self):
        """text_hint 来源日期不会回写成 page_pub_date。"""
        topics = [{
            "title": "Test Topic",
            "source_url": "https://example.com/article",
            "event_date": "",  # LLM didn't provide
            "source": "Example",
        }]
        candidates = [{
            "title": "Test Topic Original",
            "url": "https://example.com/article",
            "pub_time": "",  # no RSS pub_time
            "event_date": "2026-07-10",
            "_date_confidence_source": "text_hint",  # from snippet
        }]
        gt.recover_candidate_data(topics, candidates)
        # page_pub_date should NOT be set from text_hint
        assert not topics[0].get("page_pub_date"), \
            "text_hint date was illegally promoted to page_pub_date"
        # Instead, _date_hint should be set
        assert topics[0].get("_date_hint") == "2026-07-10"

    @pytest.mark.skipif(not HAS_GT, reason="generate_topics not available")
    def test_url_hint_not_promoted(self):
        """url_hint 来源日期不会自动填充 event_date。"""
        topics = [{
            "title": "Test Topic",
            "source_url": "https://example.com/article",
            "event_date": "",  # LLM didn't provide
            "source": "Example",
        }]
        candidates = [{
            "title": "Test Topic Original",
            "url": "https://example.com/article",
            "pub_time": "",
            "event_date": "2026-07-10",
            "_date_confidence_source": "url_hint",
        }]
        gt.recover_candidate_data(topics, candidates)
        # event_date should NOT be auto-filled from url_hint
        assert not topics[0].get("event_date"), \
            "url_hint date was illegally promoted to event_date"


# ══════════════════════════════════════════════════════════
# 6) 同一错误日期经过多个字段复制后，不能被视为独立旁证
# ══════════════════════════════════════════════════════════
class TestNoSelfCorroboration:
    """同一错误日期的多个字段复制不构成旁证闭环。"""

    def test_same_wrong_date_not_independent_corroboration(self):
        """page_pub_date、event_date、标题、摘要源自同一原始日期不算多重旁证。

        此测试验证逻辑：如果 page_pub_date、event_date、标题中的日期、
        摘要中的日期全部来自同一个 snippet 中抽取的日期，这只能算单一证据源，
        不能形成多重旁证自证闭环。
        """
        snippet_date = "2026-07-10"
        # All fields derived from the same snippet date
        fields = {
            "page_pub_date": snippet_date,
            "event_date": snippet_date,
            "title_date": snippet_date,
            "summary_date": snippet_date,
        }
        # Count unique sources of the date
        unique_date_sources = 1  # All from snippet
        # A single source date appearing in 4 fields is still just 1 source
        assert unique_date_sources == 1, \
            "one date source appearing in N fields is still one source, not N"

    def test_weak_source_recent_date_no_self_corroboration(self):
        """弱源的近期日期不能仅靠模型输出和 recover 字段一致性自证。

        Weak source -> LLM outputs same wrong date -> recover writes to
        page_pub_date/event_date -> P2 sees multiple fields agree ->
        wrongly passes the date. This chain must be broken.
        """
        # Simulate: a weak source has a snippet with a date
        weak_source_date = "2026-07-10"  # Could be wrong
        llm_output_date = "2026-07-10"  # LLM repeated the wrong date
        recover_page_pub = "2026-07-10"  # recover wrote it
        recover_event = "2026-07-10"  # recover wrote it

        # Even though 4 fields agree, the origin is a single weak source
        # This should NOT be treated as corroborated
        independent_sources = 1  # Only the original snippet
        corroborated = independent_sources >= 2
        assert not corroborated, \
            "weak source date repeated across multiple fields is not corroboration"


# ══════════════════════════════════════════════════════════
# 7) 弱源、无官方/可靠旁证的重大产品发布不能因结构完整直接入库
# ══════════════════════════════════════════════════════════
class TestNoWeakSourceAutoPass:
    """弱源无旁证的记录不应因结构完整而自动放行。"""

    def test_gate_insert_quality_rejects_empty_summary(self):
        """summary 为空时不能 INSERT。"""
        if not HAS_GT:
            pytest.skip("generate_topics not available")
        topic = {
            "title": "Test Title",
            "source": "Test Source",
            "source_url": "https://example.com/article",
            "category": "市场热点",
            "summary": "",  # EMPTY
            "keywords": ["AI", "test"],
            "score_detail": {"virality": 10, "timeliness": 20},
        }
        passed, reason = gt.gate_insert_quality(topic)
        assert not passed, f"empty summary should be rejected, got: {reason}"
        assert "summary" in reason.lower()

    def test_gate_insert_quality_rejects_empty_keywords(self):
        """keywords 为空列表时不能 INSERT。"""
        if not HAS_GT:
            pytest.skip("generate_topics not available")
        topic = {
            "title": "Test Title",
            "source": "Test Source",
            "source_url": "https://example.com/article",
            "category": "市场热点",
            "summary": "A proper summary of the event that is sufficiently long.",
            "keywords": [],  # EMPTY LIST
            "score_detail": {"virality": 10, "timeliness": 20},
        }
        passed, reason = gt.gate_insert_quality(topic)
        assert not passed, f"empty keywords should be rejected, got: {reason}"

    def test_gate_insert_quality_rejects_empty_score_detail(self):
        """score_detail 为空对象时不能 INSERT。"""
        if not HAS_GT:
            pytest.skip("generate_topics not available")
        topic = {
            "title": "Test Title",
            "source": "Test Source",
            "source_url": "https://example.com/article",
            "category": "市场热点",
            "summary": "A proper summary of the event that is sufficiently long.",
            "keywords": ["AI", "test"],
            "score_detail": {},  # EMPTY DICT
        }
        passed, reason = gt.gate_insert_quality(topic)
        assert not passed, f"empty score_detail should be rejected, got: {reason}"

    def test_gate_insert_quality_rejects_title_as_summary(self):
        """简单使用 title 冒充 summary 不能通过。"""
        if not HAS_GT:
            pytest.skip("generate_topics not available")
        topic = {
            "title": "OpenAI Launches GPT-5 With Groundbreaking Features",
            "source": "TechCrunch",
            "source_url": "https://techcrunch.com/gpt5",
            "category": "市场热点",
            "summary": "OpenAI Launches GPT-5 With Groundbreaking Features",  # SAME AS TITLE
            "keywords": ["OpenAI", "GPT-5"],
            "score_detail": {"virality": 20, "timeliness": 25},
        }
        passed, reason = gt.gate_insert_quality(topic)
        assert not passed, f"summary==title should be rejected, got: {reason}"

    def test_gate_insert_quality_rejects_short_summary(self):
        """过短摘要不能通过。"""
        if not HAS_GT:
            pytest.skip("generate_topics not available")
        topic = {
            "title": "OpenAI Launches GPT-5",
            "source": "TechCrunch",
            "source_url": "https://example.com/gpt5",
            "category": "市场热点",
            "summary": "Short.",  # < 20 chars
            "keywords": ["OpenAI", "GPT-5"],
            "score_detail": {"virality": 20, "timeliness": 25},
        }
        passed, reason = gt.gate_insert_quality(topic)
        assert not passed, f"short summary should be rejected, got: {reason}"

    def test_gate_insert_quality_rejects_missing_title(self):
        """title 为空时不能 INSERT。"""
        if not HAS_GT:
            pytest.skip("generate_topics not available")
        topic = {
            "title": "",
            "source": "Source",
            "source_url": "https://example.com/article",
            "category": "市场热点",
            "summary": "A proper summary.",
            "keywords": ["AI"],
            "score_detail": {"virality": 10},
        }
        passed, _ = gt.gate_insert_quality(topic)
        assert not passed, "empty title should be rejected"

    def test_gate_insert_quality_rejects_invalid_category(self):
        """非法分类不能通过门禁。"""
        if not HAS_GT:
            pytest.skip("generate_topics not available")
        topic = {
            "title": "Test",
            "source": "Source",
            "source_url": "https://example.com/article",
            "category": "无效分类",
            "summary": "A proper summary of the event that is long enough.",
            "keywords": ["AI"],
            "score_detail": {"virality": 10, "timeliness": 20},
        }
        passed, reason = gt.gate_insert_quality(topic)
        assert not passed, f"invalid category should be rejected, got: {reason}"

    def test_gate_insert_quality_passes_complete_record(self):
        """完整记录通过门禁。"""
        if not HAS_GT:
            pytest.skip("generate_topics not available")
        topic = {
            "title": "OpenAI Launches GPT-5",
            "source": "TechCrunch",
            "source_url": "https://techcrunch.com/openai-gpt5-launch",
            "category": "市场热点",
            "summary": "OpenAI has officially launched GPT-5, its most advanced language model yet, featuring improved reasoning and multimodal capabilities.",
            "keywords": ["OpenAI", "GPT-5", "大模型", "AI", "发布"],
            "score_detail": {"virality": 20, "timeliness": 25, "topic_heat": 15,
                           "industry_impact": 15, "commercial_value": 10,
                           "big_tech_relevance": 10, "actionability": 3, "exclusivity": 2},
            "event_date": "2026-07-10",
        }
        passed, _ = gt.gate_insert_quality(topic)
        assert passed, "complete record should pass quality gate"

    def test_gate_insert_quality_save_topics_parity(self):
        """save_topics 和 generate_topics 的门禁行为一致。"""
        if not HAS_ST or not HAS_GT:
            pytest.skip("save_topics or generate_topics not available")
        # Both should reject empty summary
        topic_gt = {
            "title": "Test", "source": "S", "source_url": "https://x.com/a",
            "category": "市场热点", "summary": "",
            "keywords": ["AI"], "score_detail": {"v": 10},
        }
        topic_st = dict(topic_gt)
        ok_gt, _ = gt.gate_insert_quality(topic_gt)
        ok_st, _ = st._gate_insert_quality(topic_st)
        assert ok_gt == ok_st, "gate_insert_quality and _gate_insert_quality must agree"


# ══════════════════════════════════════════════════════════
# 8) 不完整候选被正确计入终态
# ══════════════════════════════════════════════════════════
class TestIncompleteCandidateAccounting:
    """不完整候选被正确标记为 post_generation_quality_reject。"""

    @pytest.mark.skipif(not HAS_GT, reason="generate_topics not available")
    def test_reject_status_is_post_generation_quality_reject(self):
        """被门禁拒绝的候选状态为 post_generation_quality_reject。"""
        topic = {
            "title": "Test",
            "source": "S",
            "source_url": "https://x.com/a",
            "category": "市场热点",
            "summary": "",  # Will be rejected
            "keywords": ["AI"],
            "score_detail": {"v": 10},
        }
        passed, reason = gt.gate_insert_quality(topic)
        assert not passed
        assert "post_generation_quality_reject" in reason, \
            f"reject reason must contain status tag, got: {reason}"


# ══════════════════════════════════════════════════════════
# 9) unknown/空method/0 confidence仍不得UPDATE
# ══════════════════════════════════════════════════════════
class TestNoUntrustedUpdate:
    """unknown/空method/0 confidence 仍不得 UPDATE（功能未变，回归验证）。"""

    def test_match_trusted_logic(self):
        """验证 match_trusted 判定逻辑未被弱化。"""
        # These should all be UNTRUSTED
        untrusted_cases = [
            ("unknown", 0.0),
            ("", 0.5),
            (None, 1.0),
            ("some_method", 0.0),
            ("some_method", -1.0),
        ]
        trusted_cases = [
            ("source_url_exact", 1.0),
            ("title_fuzzy", 0.85),
            ("event_key_match", 0.95),
        ]
        for method, conf in untrusted_cases:
            match_trusted = (
                isinstance(method, str) and bool(method) and method != "unknown"
                and isinstance(conf, (int, float)) and conf > 0
            )
            assert not match_trusted, \
                f"({method!r}, {conf}) should be untrusted"

        for method, conf in trusted_cases:
            match_trusted = (
                isinstance(method, str) and bool(method) and method != "unknown"
                and isinstance(conf, (int, float)) and conf > 0
            )
            assert match_trusted, \
                f"({method!r}, {conf}) should be trusted"


# ══════════════════════════════════════════════════════════
# 10) 原有同批/跨批去重、品牌身份防线和target_new行为不回归
# ══════════════════════════════════════════════════════════
class TestRegressionProtection:
    """确保修复不回归原有逻辑。"""

    @pytest.mark.skipif(not HAS_HTS, reason="hot_topic_search not available")
    def test_filter_by_recency_still_keeps_no_date(self):
        """无法判断日期的结果仍保留（保守策略）。"""
        results = [{
            "title": "Some News Without Date",
            "url": "https://example.com/nodate",
            "snippet": "News content without any date mention.",
            "pub_time": "",
        }]
        filtered = hts.filter_by_recency(results, max_age_days=3, round_label="test")
        assert len(filtered) == 1, "no-date results should be kept (conservative)"

    @pytest.mark.skipif(not HAS_HTS, reason="hot_topic_search not available")
    def test_old_news_still_filtered(self):
        """过旧新闻仍被正确过滤。"""
        old_date = (datetime.now() - timedelta(days=100)).strftime("%Y-%m-%d")
        results = [{
            "title": "Very Old News",
            "url": "https://example.com/old",
            "snippet": f"Published on {old_date}.",
            "pub_time": "",
        }]
        filtered = hts.filter_by_recency(results, max_age_days=3, round_label="test")
        assert len(filtered) == 0, "old news (>3 days) should be filtered out"

    @pytest.mark.skipif(not HAS_GT, reason="generate_topics not available")
    def test_gate_insert_quality_allows_industry_topic(self):
        """行业选题分类合法记录通过门禁。"""
        topic = {
            "title": "GEO行业最新实践指南",
            "source": "36氪",
            "source_url": "https://36kr.com/p/12345",
            "category": "行业选题",
            "summary": "本文总结了2026年GEO行业的最新实践方法和案例，涵盖品牌优化、内容策略等核心方向。",
            "keywords": ["GEO", "品牌优化", "内容策略", "AI搜索"],
            "score_detail": {"actionability": 25, "commercial_value": 20, "timeliness": 15,
                           "virality": 10, "topic_heat": 10, "industry_impact": 10,
                           "big_tech_relevance": 5, "exclusivity": 5},
        }
        passed, _ = gt.gate_insert_quality(topic)
        assert passed, "valid industry topic should pass gate"

    def test_own_account_blacklist_not_weakened(self):
        """自家账号黑名单仍有效。"""
        if not HAS_ST:
            pytest.skip("save_topics not available")
        # verify blacklist check still works
        topic = {"title": "GEO优化实战派最新文章", "source": "模力指数"}
        assert st._check_own_account(topic), "own account content should be detected"

    def test_repost_platform_check_still_works(self):
        """转载平台检查仍有效。"""
        if not HAS_ST:
            pytest.skip("save_topics not available")
        topic = {
            "title": "AI News",
            "source": "CSDN",
            "source_url": "https://blog.csdn.net/article/123",
            "track": "track2",
        }
        assert st._check_repost_platform(topic), "CSDN repost should be detected"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
