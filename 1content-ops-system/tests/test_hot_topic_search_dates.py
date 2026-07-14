from datetime import datetime, date
import sys
import types
import unittest

sys.modules.setdefault("requests", types.SimpleNamespace())

from scripts.hot_topic_search import (
    extract_date_from_text,
    filter_by_recency,
    is_real_bidding_result,
)


BASE_DT = datetime(2026, 7, 8, 18, 30)


class HotTopicSearchDateTests(unittest.TestCase):
    def test_extracts_english_relative_dates_from_ddgs_snippets(self):
        self.assertEqual(extract_date_from_text("5 hours ago ...", BASE_DT), date(2026, 7, 8))
        self.assertEqual(extract_date_from_text("1 day ago · analysis", BASE_DT), date(2026, 7, 7))
        self.assertEqual(
            extract_date_from_text("2 days ago · OpenAI hiring signals ads", BASE_DT),
            date(2026, 7, 6),
        )

    def test_recency_filter_backfills_pub_time_from_relative_snippet(self):
        """2026-07-13 修复：snippet日期不再回写pub_time，仅作_date_hint。

        旧行为（已移除）：snippet中解析出日期→回写pub_time→标记为不存疑。
        新行为：snippet日期→只设_event_date参考和_text_hint标记→_date_suspicious=True。
        pub_time仅由RSS/API明确时间戳（publisher_exact）写入。
        """
        item = {
            "title": "OpenAI Hiring Signals Image, Video, and Conversational Ads Are Coming to ChatGPT",
            "url": "https://example.com/openai-chatgpt-ads",
            "snippet": "2 days ago · OpenAI is recruiting engineers to build image, video, native, and conversational ad formats.",
        }

        kept = filter_by_recency([item], 3, base_datetime=BASE_DT)

        self.assertEqual(len(kept), 1)
        # pub_time NOT backfilled (only from publisher_exact)
        self.assertNotIn("pub_time", kept[0])
        # _event_date is set as reference
        self.assertEqual(kept[0]["_event_date"], "2026-07-06")
        self.assertEqual(kept[0]["_date_confidence"], "from_snippet")
        # text_hint from snippet → suspicious=True
        self.assertEqual(kept[0].get("_date_confidence_source"), "text_hint")
        self.assertIs(kept[0]["_date_suspicious"], True)

    def test_bidding_pool_requires_procurement_and_geo_signal(self):
        self.assertTrue(is_real_bidding_result({
            "title": "苏宁 GEO 服务商招标公告",
            "snippet": "采购 AI搜索优化 服务商，欢迎投标。",
            "url": "https://example.com/bid",
        }))
        self.assertFalse(is_real_bidding_result({
            "title": "GEO服务商选型指南",
            "snippet": "介绍几家服务商和报价。",
            "url": "https://example.com/guide",
        }))


if __name__ == "__main__":
    unittest.main()
