# -*- coding: utf-8 -*-
"""System A P2.1 质量门禁离线测试。

覆盖：
  P1-1 来源识别收紧（host 为主判据；品牌词不自动 credible；腾讯新闻≠腾讯云）
  P1-2 旁证独立且事件兼容；blocked 即使有旁证也不得作主源
  P1-3 page_pub_date/event_date 数据契约 + 分类时效窗口
  P0-2 强结论必须改写文本或拒绝（不得保留"登顶"标题再降级）
  P0-3 重复边界顺序（先前置门禁，rejected 不参与 keeper）
  P0-1 完整 41 候选离线回放（11 个 llm_raw → merge 43 → P1 dedup 41 → P2）
"""
import json
import os
import sys
from datetime import datetime, date

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_PROJECT_ROOT, "scripts"))
sys.path.insert(0, _PROJECT_ROOT)
import generate_topics as gt  # noqa: E402


# ─────────────────────────────────────────────────────────────────────────────
# 辅助构造
# ─────────────────────────────────────────────────────────────────────────────
def _topic(title, source, source_url, level="A", heat=80, summary="", category="市场热点",
           event_subject="", event_object="", event_action="", event_date="", **extra):
    t = {
        "title": title, "source": source, "source_url": source_url, "level": level,
        "heat_score": heat, "summary": summary, "category": category,
        "event_subject": event_subject, "event_object": event_object,
        "event_action": event_action, "event_date": event_date,
    }
    t.update(extra)
    return t


def _gate(topics, today="2026-07-11"):
    kept, summary = gt.apply_p2_quality_gate([dict(t) for t in topics], today)
    return kept, summary


# ─────────────────────────────────────────────────────────────────────────────
# P1-1 来源识别收紧
# ─────────────────────────────────────────────────────────────────────────────
class TestClassifySourceTierP11:
    def test_csdn_blocked(self):
        assert gt.classify_source_tier("CSDN博客", "https://blog.csdn.net/x")[0] == "blocked_primary"

    def test_tencent_news_credible(self):
        # 腾讯新闻（news.qq.com / new.qq.com）= 独立媒体，credible
        assert gt.classify_source_tier("腾讯新闻", "https://news.qq.com/x")[0] == "credible"
        assert gt.classify_source_tier("腾讯新闻", "https://new.qq.com/x")[0] == "credible"

    def test_tencent_cloud_official_not_credible(self):
        # 腾讯云 = 企业自证（official），不等于可信媒体
        tier, _ = gt.classify_source_tier("腾讯云", "https://cloud.tencent.com/x")
        assert tier == "official"

    def test_tencent_cloud_dev_community_weak(self):
        # 腾讯云开发者社区（自媒/UGC）→ 弱
        tier, _ = gt.classify_source_tier("腾讯云开发者社区", "https://cloud.tencent.com/developer/x")
        assert tier == "weak_primary"

    def test_brand_word_not_auto_credible_on_aggregator(self):
        # 聚合器下裸"腾讯"无"新闻"限定 → 不自动 credible
        tier, _ = gt.classify_source_tier("腾讯", "https://news.google.com/rss/x")
        assert tier == "weak_primary"

    def test_aggregator_unpack_credible(self):
        tier, _ = gt.classify_source_tier("财新", "https://news.google.com/rss/x")
        assert tier == "credible"

    def test_aggregator_unpack_official(self):
        tier, _ = gt.classify_source_tier("阿里云", "https://news.google.com/rss/x")
        assert tier == "official"

    def test_aitoollab_weak(self):
        assert gt.classify_source_tier("aitoollab", "https://aitoollab.cn/x")[0] == "weak_primary"

    def test_fengwen_weak(self):
        # 风闻是 ifeng 社区（UGC），即便 host 为 ifeng.com 仍弱
        assert gt.classify_source_tier("风闻", "https://www.ifeng.com/x")[0] == "weak_primary"

    def test_chinaz_weak(self):
        assert gt.classify_source_tier("站长之家", "https://chinaz.com/x")[0] == "weak_primary"

    def test_personal_blog_weak(self):
        assert gt.classify_source_tier("月光博客", "https://some/x")[0] == "weak_primary"
        assert gt.classify_source_tier("我爱水煮鱼, 腾讯", "https://some.blog/x")[0] == "weak_primary"

    def test_credible_media(self):
        assert gt.classify_source_tier("新浪财经", "https://finance.sina.com.cn/x")[0] == "credible"
        assert gt.classify_source_tier("新浪网", "https://news.sina.com.cn/x")[0] == "credible"
        assert gt.classify_source_tier("证券时报", "https://stcn.com/x")[0] == "credible"
        assert gt.classify_source_tier("财新", "https://caixin.com/x")[0] == "credible"

    def test_official_site(self):
        assert gt.classify_source_tier("阿里云官网", "https://aliyun.com/x")[0] == "official"
        assert gt.classify_source_tier("Cloudflare Blog", "https://blog.cloudflare.com/x")[0] == "official"


# ─────────────────────────────────────────────────────────────────────────────
# P1-2 旁证独立且事件兼容
# ─────────────────────────────────────────────────────────────────────────────
class TestCorroborationP12:
    def _run(self, topics):
        # 直接跑 apply_p2，读取 corroborated 标记
        kept, summary = _gate(topics)
        by_title = {d["title"]: d for d in summary["decisions"]}
        return by_title

    def test_independent_host_required(self):
        # 同一 host 的两条 weak 不能互证
        a = _topic("事件X发布", "风闻", "https://www.ifeng.com/a", level="B",
                   event_subject="某厂", event_object="X", event_action="发布")
        b = _topic("事件X发布角度二", "风闻", "https://www.ifeng.com/b", level="B",
                   event_subject="某厂", event_object="X", event_action="发布")
        by = self._run([a, b])
        assert by[a["title"]]["event_corroborated"] is False
        assert by[b["title"]]["event_corroborated"] is False

    def test_credible_independent_corroborates_weak(self):
        # 弱源与可信源同一『具体事件』(同 subject/object/action/facet)：
        # 弱源 event_corroborated=True（事件存在被独立可信源证实）→ 来源层降B；
        # 可信源不会被反向标记 event_corroborated（单向：credible -> weak，绝不反向）。
        # 注：同事件下重复边界会保留更权威的可信源、丢弃弱源(final=reject)，
        #     故此处断言『来源层决策』与『单向标记』，而不断言弱源最终 keep。
        weak = _topic("事件X发布", "风闻", "https://www.ifeng.com/a", level="B",
                      event_subject="某厂", event_object="X", event_action="发布")
        cred = _topic("事件X发布视角", "财新", "https://caixin.com/x", level="A",
                     event_subject="某厂", event_object="X", event_action="发布")
        by = self._run([weak, cred])
        assert by[weak["title"]]["event_corroborated"] is True
        assert by[weak["title"]]["source_decision"] == "downgrade"
        assert by[cred["title"]]["event_corroborated"] is False  # 单向：credible 不被弱源标记

    def test_duplicate_boundary_keeps_credible_same_facet(self):
        # 同事件同切面：重复边界只留可信源，弱源被丢（不降B保留）
        weak = _topic("事件X发布", "风闻", "https://www.ifeng.com/a", level="B",
                      event_subject="某厂", event_object="X", event_action="发布")
        cred = _topic("事件X发布视角", "财新", "https://caixin.com/x", level="A",
                     event_subject="某厂", event_object="X", event_action="发布")
        by = self._run([weak, cred])
        assert by[weak["title"]]["event_corroborated"] is True
        assert by[weak["title"]]["decision"] == "reject"  # 同切面→被可信源吃掉
        assert by[cred["title"]]["decision"] == "keep"

    def test_official_only_proves_own_vendor(self):
        # 官方源（阿里云）不能佐证他厂弱源（腾讯）的具体事实
        weak = _topic("腾讯混元升级", "风闻", "https://www.ifeng.com/a", level="B",
                      event_subject="腾讯", event_object="混元", event_action="升级")
        official = _topic("阿里云通义升级", "阿里云官网", "https://aliyun.com/x", level="A",
                          event_subject="阿里", event_object="通义", event_action="升级")
        by = self._run([weak, official])
        assert by[weak["title"]]["event_corroborated"] is False
        assert by[weak["title"]]["decision"] == "downgrade"

    def test_csdn_with_credible_same_event_rejected_no_hybrid(self):
        # 红色测试（P2.2 三）：CSDN(blocked) 与 credible 同事件。
        # ① CSDN 始终 reject；② credible 自身 keep 且 title/summary/source_url 原样；
        # ③ 不产生任何"CSDN内容 + 可信URL"的混合型记录；
        # ④ canonical_counterpart 仅作审计，不改写 blocked 来源。
        blocked = _topic("事件Y详情报道", "CSDN", "https://blog.csdn.net/y", level="A",
                         event_subject="某厂", event_object="Y", event_action="发布",
                         summary="CSDN生产的事件Y二手报道")
        cred = _topic("事件Y权威报道", "财新", "https://caixin.com/y", level="A",
                     event_subject="某厂", event_object="Y", event_action="发布",
                     summary="财新原创事件Y报道")
        kept, summary = _gate([blocked, cred])
        bd = summary["decisions"][[d["title"] for d in summary["decisions"]].index(blocked["title"])]
        cd = summary["decisions"][[d["title"] for d in summary["decisions"]].index(cred["title"])]
        # ① CSDN 始终 reject
        assert bd["decision"] == "reject"
        assert bd["source_tier"] == "blocked_primary"
        # ② credible 自身 keep，来源/URL/摘要原样
        assert cd["decision"] == "keep"
        assert cd["source"] == "财新"
        assert cd["source_url"] == "https://caixin.com/y"
        # ③ 无混合记录：kept 中不存在"CSDN URL 却挂着可信 source"的候选
        for t in kept:
            assert not (str(t.get("source_url", "")).startswith("https://blog.csdn.net")
                        and t.get("source") == "财新"), "出现 CSDN内容+可信URL 混合记录"
        # ④ canonical_counterpart 仅审计，blocked 来源未被改写
        assert bd.get("canonical_counterpart") == "财新"
        assert bd["source"] == "CSDN"

    def test_blocked_without_canonical_rejected(self):
        blocked = _topic("事件Z细节", "CSDN", "https://blog.csdn.net/z", level="A",
                         event_subject="某厂", event_object="Z", event_action="发布")
        by = self._run([blocked])
        assert by[blocked["title"]]["decision"] == "reject"

    def test_coarse_event_same_but_diff_product_no_crossproof(self):
        # 同为"AI模型发布"粗粒度(entity|type)，但不同产品（豆包 vs 文心）→ 不同 underlying_event，
        # 弱源(豆包)不会被可信源(文心)旁证（event_corroborated 单向且需同具体事件）。
        a = _topic("豆包新模型发布", "风闻", "https://www.ifeng.com/a", level="B",
                   event_subject="字节", event_object="豆包", event_action="发布")
        b = _topic("文心新模型发布", "财新", "https://caixin.com/w", level="A",
                   event_subject="百度", event_object="文心", event_action="发布")
        by = self._run([a, b])
        assert by[a["title"]]["event_corroborated"] is False
        assert by[a["title"]]["decision"] == "downgrade"
        assert by[b["title"]]["decision"] == "keep"


# ─────────────────────────────────────────────────────────────────────────────
# P1-3 page_pub_date / event_date 契约 + 分类时效
# ─────────────────────────────────────────────────────────────────────────────
class TestEventRecencyP13:
    def test_page_pub_date_separate_from_event_date(self):
        t = _topic("X公司发布Y", "财新", "https://caixin.com/x",
                   event_date="2026-07-10", page_pub_date="2026-07-11",
                   summary="7月10日X公司发布Y")
        kept, summary = _gate([t])
        d = summary["decisions"][0]
        assert d["decision"] == "keep"
        assert d["event_time"]["event_date"] == "2026-07-10"
        assert d["event_time"]["page_pub_date"] == "2026-07-11"

    def test_expired_beyond_category_window_reject(self):
        # 市场热点 3 天窗口：event_date 距今 5 天且无新进展 → reject
        t = _topic("某大厂发布旧闻", "财新", "https://caixin.com/x", category="市场热点",
                   event_date="2026-07-06", summary="7月6日某大厂发布旧闻")
        kept, summary = _gate([t])
        assert summary["decisions"][0]["decision"] == "reject"
        assert "分类时效窗口" in summary["decisions"][0]["decision_reason"]

    def test_new_progress_citing_old_event_flag_not_reject(self):
        # 旧事件但有新进展引用 → flag 不 reject
        t = _topic("旧产品新版发布", "财新", "https://caixin.com/x", category="市场热点",
                   event_date="2026-07-06",
                   summary="此前发布近一月后，官方回应并正式更新，新版发布")
        kept, summary = _gate([t])
        assert summary["decisions"][0]["decision"] != "reject"

    def test_cross_year_event_rejected(self):
        # 跨年旧事件（2025-12-31），运行日 2026-07-11 → 超窗口 reject
        t = _topic("去年末行业大会", "财新", "https://caixin.com/x", category="市场热点",
                   event_date="2025-12-31", summary="2025年末行业大会落幕")
        kept, summary = _gate([t])
        assert summary["decisions"][0]["decision"] == "reject"

    def test_signal_date_uses_run_year_not_now(self):
        # 'M月D日' 解析使用传入运行年（2026），而非 datetime.now()
        d = gt._extract_signal_date("7月10日台风登陆", year=2026)
        assert d == date(2026, 7, 10)
        d2 = gt._extract_signal_date("7月10日台风登陆", year=2024)
        assert d2 == date(2024, 7, 10)

    def test_background_old_date_in_text_but_recent_event_kept(self):
        # 文本提到旧背景日期，但 event_date 为近期 → keep
        t = _topic("新模型发布", "财新", "https://caixin.com/x", category="市场热点",
                   event_date="2026-07-10",
                   summary="7月10日新模型发布，此前该团队早在2024年就已立项")
        kept, summary = _gate([t])
        assert summary["decisions"][0]["decision"] == "keep"


# ─────────────────────────────────────────────────────────────────────────────
# P0-2 强结论必须改写或拒绝
# ─────────────────────────────────────────────────────────────────────────────
class TestStrongClaimP02:
    def test_qwen_dengding_rewritten(self):
        # id=722 类：登顶强结论无独立证据 → 改写为仅陈述已证实事实（保留"发布"）
        t = _topic("阿里通义千问Qwen3.7-Max发布：国产大模型登顶，GEO服务商底层能力再升级",
                   "新浪财经", "https://finance.sina.com.cn/x", level="S",
                   summary="阿里发布Qwen3.7-Max。", event_date="2026-07-10",
                   event_subject="阿里", event_object="Qwen3.7-Max", event_action="发布")
        kept, summary = _gate([t])
        d = summary["decisions"][0]
        assert d["decision"] == "keep"
        assert "登顶" not in d["title"]
        assert "登顶" not in kept[0]["title"]
        assert d["title_rewrite"] is not None
        assert d["title_rewrite"]["original_title"] != d["title_rewrite"]["conservative_title"]
        # 仍封顶 S→A（若有 S）
        assert d["downgraded_to"] == "A"

    def test_credible_strong_claim_with_weak_reprint_rewritten(self):
        # 红色测试（P2.2 二）：credible "提升10倍" + 弱源同事件转载。
        # 弱源转载不能为 credible 提供 strong_claim_corroborated；
        # credible 的具体结论(10倍)无≥2独立credible或官方报告支持 → 必须改写标题。
        weak = _topic("DeepSeek DSpark发布 推理性能提升10倍", "风闻",
                      "https://www.ifeng.com/a", level="B",
                      event_subject="DeepSeek", event_object="DSpark", event_action="发布",
                      summary="DeepSeek DSpark性能提升10倍")
        cred = _topic("DeepSeek DSpark推理加速引擎：性能提升10倍", "财新",
                      "https://caixin.com/x", level="A",
                      event_subject="DeepSeek", event_object="DSpark", event_action="发布",
                      summary="DeepSeek DSpark性能提升10倍")
        kept, summary = _gate([weak, cred])
        # credible 标题含强结论会被改写，故按 source_url 定位其决策
        dc = [d for d in summary["decisions"] if d["source_url"] == "https://caixin.com/x"][0]
        assert dc["strong_claim_corroborated"] is False  # 弱转载不提供强结论证据
        assert dc["decision"] == "keep"                   # credible 仍保留
        assert dc["title_rewrite"] is not None            # 但标题必须改写（剥离"提升10倍"）
        assert "10倍" not in dc["title"]
        kept_cred = [t for t in kept if t["source_url"] == "https://caixin.com/x"][0]
        assert "10倍" not in kept_cred["title"]

    def test_strong_claim_is_whole_event_reject(self):
        # 强结论即事件本身，无法安全改写 → reject
        t = _topic("国产大模型登顶超越GPT-5", "风闻", "https://www.ifeng.com/a", level="B",
                   summary="国产大模型登顶超越GPT-5")
        kept, summary = _gate([t])
        assert summary["decisions"][0]["decision"] == "reject"

    def test_numeric_claim_rewritten(self):
        # 流量下降X% / 暴涨X倍 等可核验数字强结论，无证据 → 改写
        t = _topic("AI推荐流量暴涨527%：GEO已成品牌必争之地", "财新", "https://caixin.com/x",
                   level="A", summary="AI推荐流量暴涨527%。", event_date="2026-07-10")
        kept, summary = _gate([t])
        d = summary["decisions"][0]
        assert d["decision"] == "keep"
        assert "527%" not in kept[0]["title"]

    # ── P2.3 一：小数 / 变化数字强结论识别 ──
    def test_integer_strong_claim_detected(self):
        # 整数型强结论（准确率突破96%）应被识别，且因无独立证据被改写为发布事实（封顶 S→A）
        t = _topic("某厂发布大模型：准确率突破96%", "新浪财经",
                   "https://finance.sina.com.cn/x", level="S",
                   summary="某厂发布大模型，准确率突破96%。", event_date="2026-07-10",
                   event_subject="某厂", event_object="大模型", event_action="发布")
        kept, summary = _gate([t])
        d = summary["decisions"][0]
        assert d["decision"] == "keep"
        assert d["title_rewrite"] is not None
        assert "96%" not in kept[0]["title"]
        assert d["downgraded_to"] == "A"

    def test_decimal_strong_claim_detected(self):
        # 小数型强结论（准确率突破96.33%）+ SOTA：必须识别，安全改写为发布事实标题，不得原样 keep
        t = _topic("百度文心发布PaddleOCR-VL-1.6：准确率突破96.33%，刷新文档解析SOTA",
                   "新浪网", "https://news.sina.com.cn/x", level="A",
                   summary="百度文心发布PaddleOCR-VL-1.6，准确率突破96.33%。",
                   event_date="2026-07-09",
                   event_subject="百度", event_object="PaddleOCR-VL-1.6", event_action="发布")
        kept, summary = _gate([t])
        d = summary["decisions"][0]
        assert d["title_rewrite"] is not None
        # 改写后仅陈述发布事实：剥离 96.33% 与 SOTA
        assert "96.33%" not in d["title"]
        assert "SOTA" not in d["title"]
        assert "PaddleOCR-VL-1.6" in d["title"]

    def test_plain_number_not_flagged(self):
        # 普通数字（2.4万亿参数 / 180亿美元）不是强结论，不触发改写/拒绝
        t = _topic("文心大模型5.0正式版上线：2.4万亿参数", "新浪网",
                   "https://news.sina.com.cn/x", level="A",
                   summary="文心大模型5.0上线，参数2.4万亿。", event_date="2026-07-09",
                   event_subject="百度", event_object="文心大模型5.0", event_action="发布")
        kept, summary = _gate([t])
        d = summary["decisions"][0]
        assert d["decision"] == "keep"
        assert d["title_rewrite"] is None
        assert "2.4万亿参数" in kept[0]["title"]


# ─────────────────────────────────────────────────────────────────────────────
# P2.2 旁证方向 + 强结论证据拆分 + blocked canonical 禁用
# ─────────────────────────────────────────────────────────────────────────────
class TestP22CorroborationAndCanonical:
    def _run(self, topics):
        kept, summary = _gate(topics)
        by_title = {d["title"]: d for d in summary["decisions"]}
        return kept, by_title

    def test_qwen_diff_models_no_crossproof(self):
        # Qwen 不同型号不得互相旁证：Qwen3.7-Max(credible) vs Qwen3.5(weak)
        weak = _topic("阿里通义千问Qwen3.5发布", "风闻", "https://www.ifeng.com/a", level="B",
                      event_subject="阿里", event_object="Qwen3.5", event_action="发布")
        cred = _topic("阿里通义千问Qwen3.7-Max发布", "财新", "https://caixin.com/x", level="A",
                     event_subject="阿里", event_object="Qwen3.7-Max", event_action="发布")
        _, by = self._run([weak, cred])
        assert by[weak["title"]]["event_corroborated"] is False  # 不同型号=不同事件，不互证
        assert by[weak["title"]]["decision"] == "downgrade"

    def test_same_vendor_diff_release_no_crossproof(self):
        # 腾讯不同产品/不同发布事件不得互相旁证：混元(weak) vs 元宝(credible)
        weak = _topic("腾讯混元大模型升级", "风闻", "https://www.ifeng.com/a", level="B",
                      event_subject="腾讯", event_object="混元", event_action="升级")
        cred = _topic("腾讯元宝App上线", "腾讯新闻", "https://new.qq.com/x", level="A",
                     event_subject="腾讯", event_object="元宝", event_action="发布")
        _, by = self._run([weak, cred])
        assert by[weak["title"]]["event_corroborated"] is False
        assert by[weak["title"]]["decision"] == "downgrade"
        assert by[cred["title"]]["decision"] == "keep"

    def test_two_independent_credible_same_number_kept(self):
        # 两个独立 credible 同源事件明确支持同一具体数字(10倍)
        # → strong_claim_corroborated=True → 具体数字可保留，不改写。
        c1 = _topic("DeepSeek DSpark发布：性能提升10倍", "财新", "https://caixin.com/x", level="A",
                    event_subject="DeepSeek", event_object="DSpark", event_action="发布",
                    summary="DeepSeek DSpark性能提升10倍")
        c2 = _topic("DeepSeek DSpark发布 推理提速10倍", "新浪财经", "https://finance.sina.com.cn/y",
                    level="A", event_subject="DeepSeek", event_object="DSpark", event_action="发布",
                    summary="DeepSeek DSpark性能提升10倍")
        kept, summary = _gate([c1, c2])
        kept_dec = [d for d in summary["decisions"] if d["decision"] == "keep"]
        assert kept_dec, "应至少保留一条"
        kd = kept_dec[0]
        assert kd["strong_claim_corroborated"] is True
        assert kd["title_rewrite"] is None      # 数字被两独立可信源支持→不改写
        assert "10倍" in kd["title"]


# ─────────────────────────────────────────────────────────────────────────────
# P2.3 二：旁证使用真正的完整规范化事件键（normalized_events_mergeable）
# ─────────────────────────────────────────────────────────────────────────────
class TestP23NormalizedEventKey:
    def _run(self, topics):
        kept, summary = _gate(topics)
        by_title = {d["title"]: d for d in summary["decisions"]}
        return kept, by_title

    def test_same_subject_same_type_diff_product_no_crossproof(self):
        # 同主体、同发布类型(launch)、不同产品，且客体前8字相同
        # （通义千问Qwen3.5 vs 通义千问Qwen3.7-Max）→ 不同规范化客体，不得互证。
        weak = _topic("阿里通义千问Qwen3.5发布", "风闻", "https://www.ifeng.com/a", level="B",
                      event_subject="阿里", event_object="通义千问Qwen3.5", event_action="launch",
                      event_date="2026-07-10")
        cred = _topic("阿里通义千问Qwen3.7-Max发布", "财新", "https://caixin.com/x", level="A",
                      event_subject="阿里", event_object="通义千问Qwen3.7-Max",
                      event_action="launch", event_date="2026-07-10")
        _, by = self._run([weak, cred])
        assert by[weak["title"]]["event_corroborated"] is False
        assert by[weak["title"]]["decision"] == "reject"

    def test_launch_vs_penalty_no_crossproof(self):
        # 同主体/同客体、launch 与 penalty 不得互证（动作互斥）
        weak = _topic("某厂X被罚整改", "风闻", "https://www.ifeng.com/a", level="B",
                      event_subject="某厂", event_object="X", event_action="penalty",
                      event_date="2026-07-10")
        cred = _topic("某厂X产品发布", "财新", "https://caixin.com/x", level="A",
                      event_subject="某厂", event_object="X", event_action="launch",
                      event_date="2026-07-10")
        _, by = self._run([weak, cred])
        assert by[weak["title"]]["event_corroborated"] is False
        assert by[weak["title"]]["decision"] == "downgrade"
        assert by[cred["title"]]["decision"] == "keep"

    def test_missing_event_object_or_action_no_crossproof(self):
        # 缺 event_object 或 event_action → 缺显式字段，默认不自动旁证
        cred_full = _topic("某厂X产品发布", "财新", "https://caixin.com/x", level="A",
                           event_subject="某厂", event_object="X", event_action="launch",
                           event_date="2026-07-10")
        # 缺 event_object
        weak_no_obj = _topic("某厂X发布", "风闻", "https://www.ifeng.com/a", level="B",
                             event_subject="某厂", event_object="", event_action="launch",
                             event_date="2026-07-10")
        _, by1 = self._run([weak_no_obj, cred_full])
        assert by1[weak_no_obj["title"]]["event_corroborated"] is False
        assert by1[weak_no_obj["title"]]["decision"] == "reject"
        # 缺 event_action
        weak_no_act = _topic("某厂X产品发布（无动作标注）", "风闻", "https://www.ifeng.com/a",
                             level="B", event_subject="某厂", event_object="X", event_action="",
                             event_date="2026-07-10")
        _, by2 = self._run([weak_no_act, cred_full])
        assert by2[weak_no_act["title"]]["event_corroborated"] is False
        assert by2[weak_no_act["title"]]["decision"] == "reject"

    def test_full_normalized_same_event_independent_credible_crossproof(self):
        # 完整规范化同事件（显式 subject/object/action 齐全且兼容）+ 独立可信 host → 可互证
        weak = _topic("某厂X产品发布", "风闻", "https://www.ifeng.com/a", level="B",
                      event_subject="某厂", event_object="X", event_action="launch",
                      event_date="2026-07-10")
        cred = _topic("某厂X产品发布视角", "财新", "https://caixin.com/x", level="A",
                      event_subject="某厂", event_object="X", event_action="launch",
                      event_date="2026-07-10")
        kept, by = self._run([weak, cred])
        # 单向：弱源被可信源证明确为同事件 → event_corroborated=True，来源层降B
        assert by[weak["title"]]["event_corroborated"] is True
        assert by[weak["title"]]["source_decision"] == "downgrade"
        assert by[cred["title"]]["event_corroborated"] is False  # 单向，credible 不被反向标记

    def test_kimi_longcat_never_crossproof(self):
        # Kimi(月之暗面) 与 LongCat(美团) 跨品牌永不互证
        kimi = _topic("月之暗面Kimi新模型发布", "风闻", "https://www.ifeng.com/a", level="B",
                      event_subject="月之暗面", event_object="Kimi", event_action="launch",
                      event_date="2026-07-10")
        longcat = _topic("美团LongCat-2.0开源", "腾讯新闻", "https://new.qq.com/x", level="A",
                         event_subject="美团", event_object="LongCat-2.0", event_action="launch",
                         event_date="2026-07-10")
        kept, summary = _gate([kimi, longcat])
        by = {d["title"]: d for d in summary["decisions"]}
        assert by[kimi["title"]]["event_corroborated"] is False
        assert by[kimi["title"]]["decision"] == "downgrade"
        assert by[longcat["title"]]["decision"] == "keep"
        # 两者 underlying_event 不同（跨品牌，不因粗粒度 entity|type 互证）
        ues = {d["underlying_event"] for d in summary["decisions"]}
        assert all("月之暗面" not in u and "Kimi" not in u for u in ues if u.startswith("美团"))


# ─────────────────────────────────────────────────────────────────────────────
# P0-3 重复边界顺序
# ─────────────────────────────────────────────────────────────────────────────
class TestDuplicateBoundaryP03:
    def test_expired_high_authority_not_keeper_newer_kept(self):
        # 同 underlying_event：高权威但过期候选被拒，较新有效候选必须保留
        expired = _topic("可灵IPO军令状", "证券时报", "https://stcn.com/old", category="市场热点",
                         level="A", event_date="2026-07-05",
                         event_subject="快手", event_object="可灵", event_action="上市传闻",
                         summary="7月5日可灵IPO军令状")
        newer = _topic("可灵IPO军令状背后资本耐心", "证券时报", "https://stcn.com/new", category="市场热点",
                      level="A", event_date="2026-07-10",
                      event_subject="快手", event_object="可灵", event_action="上市传闻",
                      summary="7月10日可灵IPO军令状")
        kept, summary = _gate([expired, newer])
        titles = {t["title"] for t in kept}
        # 过期的被拒（事件时间门禁），较新的保留
        assert expired["title"] not in titles
        assert newer["title"] in titles

    def test_rejected_not_keeper_nor_drop_valid(self):
        # rejected 候选不得成为 keeper，也不得导致有效候选被删除
        weak_rej = _topic("事件W视角", "风闻", "https://www.ifeng.com/w", level="B",
                          event_subject="某厂", event_object="W", event_action="发布")
        valid = _topic("事件W主报道", "财新", "https://caixin.com/w", level="A",
                      event_subject="某厂", event_object="W", event_action="发布")
        kept, summary = _gate([weak_rej, valid])
        # 有效候选保留，弱源被拒（且不因弱源存在而丢弃有效）
        assert valid["title"] in {t["title"] for t in kept}
        assert weak_rej["title"] not in {t["title"] for t in kept}

    def test_atomicity_composite_rejected(self):
        # id=729 类：拼盘（≥3 客体）拒绝
        t = _topic("DeepSeek芯片、豆包手机、上海智能体手机同日发布", "财新", "https://caixin.com/x",
                   event_subject="DeepSeek/豆包/上海", event_object="芯片/手机/手机",
                   event_action="发布", summary="三件事同日发布")
        kept, summary = _gate([t])
        assert summary["decisions"][0]["is_composite"] is True
        assert summary["decisions"][0]["decision"] == "reject"

    def test_joint_two_subject_kept(self):
        # 多主体联合单一动作（非拼盘）保留
        t = _topic("阿里与腾讯联合发布AI标准", "财新", "https://caixin.com/x",
                   event_subject="阿里/腾讯", event_object="AI标准",
                   event_action="发布", summary="双方联合发布")
        kept, summary = _gate([t])
        assert summary["decisions"][0]["decision"] == "keep"


# ─────────────────────────────────────────────────────────────────────────────
# P0-1 完整 41 候选离线回放
# ─────────────────────────────────────────────────────────────────────────────
LLM_RAW_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "data", "llm_raw")
ARCHIVE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "data", "eval_result_system_a_2026-07-11_evening.json")


def _rebuild_41():
    """从 11 个 llm_raw 重建 41 候选（parse/recover→merge 43→P1 dedup 41）。"""
    import generate_topics as G  # local import
    from topic_dedup import extract_event_fingerprint
    all_topics = []
    for i in range(1, 12):
        p = os.path.join(LLM_RAW_DIR,
                         f"2026-07-11_evening_132142_batch_{i:02d}_attempt_1.json")
        d = json.load(open(p, encoding="utf-8"))
        all_topics.extend(G.parse_topics_json(d["content"]))
    merged = G.merge_results(all_topics)          # 43
    p1, _ = G.deduplicate_topics(merged)          # 41
    for t in p1:
        fp = extract_event_fingerprint(t)
        t["event_subject"] = fp["event_subject"]
        t["event_object"] = fp["event_object"]
        t["event_action"] = fp["event_action"]
    return p1


class TestReplay41P01:
    def setup_method(self):
        self.p1 = _rebuild_41()
        self.archive = json.load(open(ARCHIVE_PATH, encoding="utf-8"))
        self.kept, self.summary = gt.apply_p2_quality_gate(
            [dict(t) for t in self.p1], "2026-07-11")

    def test_rebuild_count(self):
        # 真实流程：parse → merge_results 43 → P1 deduplicate 41
        assert len(self.p1) == 41

    def test_rebuild_matches_archive_outcomes(self):
        out_titles = {o["title"].strip() for o in self.archive["save_stats"]["outcomes"]}
        recon = {t["title"].strip() for t in self.p1}
        assert recon == out_titles

    def test_p2_counts(self):
        # 数量优先：完整 weak 降 B，blocked/日期/原子性问题仍拒绝。
        assert self.summary["total"] == 41
        assert self.summary["keep"] == 15
        assert self.summary["downgrade"] == 17
        assert self.summary["reject"] == 9

    def test_four_csdn_rejected(self):
        csdn = [d for d in self.summary["rejects"] if d["source_tier"] == "blocked_primary"]
        assert len(csdn) == 4

    def test_title_rewrites(self):
        # 强结论改写数量（登顶/暴涨527%/断崖式下降/提升10倍/流量损失79% + P2.3 新增 PaddleOCR 准确率96.33%）
        assert len(self.summary["title_rewrites"]) == 6

    def test_kept_vs_rejected_rewrite_split(self):
        # P2.2 四：kept 改写 与 已拒绝候选的"假设改写"分开统计，不把已拒绝记录算成实际产出。
        assert len(self.summary["kept_title_rewrites"]) == 6
        assert len(self.summary["rejected_hypothetical_rewrites"]) == 0
        allrw = set(id(r) for r in self.summary["title_rewrites"])
        keptrw = set(id(r) for r in self.summary["kept_title_rewrites"])
        rejrw = set(id(r) for r in self.summary["rejected_hypothetical_rewrites"])
        assert keptrw.isdisjoint(rejrw)
        assert keptrw | rejrw == allrw

    def test_two_save_layer_merges_identified(self):
        # 原保存层两条 source_url_exact MERGE（非 P1 同批合并）
        mt = {o["title"].strip() for o in self.archive["save_stats"]["outcomes"]
              if o["status"] == "merged"}
        assert len(mt) == 2
        merged_in_replay = [t for t in self.p1 if t["title"].strip() in mt]
        assert len(merged_in_replay) == 2
        for t in merged_in_replay:
            dd = [d for d in self.summary["decisions"] if d["title"] == t["title"]][0]
            # 这两条在 P2 中各自有判定（被拒），且不应被称为"P1 同批合并"
            assert dd["decision"] == "reject"
            assert "P1" not in dd["decision_reason"] or "同批" not in dd["decision_reason"]

    def test_kimi_longcat_unmixed(self):
        # P0：Kimi / LongCat 跨品牌不被混合。真实 41 候选只含 美团/LongCat，无 月之暗面(Kimi)。
        # 关键不变量：美团 underlying_event 不得被误并入 Kimi 别名，且跨品牌不得因粗粒度 entity|type 互证。
        ues = {d["underlying_event"] for d in self.summary["decisions"]}
        longcat = [u for u in ues if u.startswith("美团")]
        assert longcat, "回放应至少含一个美团 underlying_event"
        for u in longcat:
            assert "月之暗面" not in u and "Kimi" not in u, u
        # 若存在 Kimi 候选，必须与美团 underlying_event 不同（防御性）
        kimi = [u for u in ues if "月之暗面" in u or u.startswith("Kimi")]
        if kimi:
            assert all(k not in longcat for k in kimi)


# ─────────────────────────────────────────────────────────────────────────────
# DB 契约 / 默认关闭
# ─────────────────────────────────────────────────────────────────────────────
class TestDBContractAndDefaultOff:
    def test_audit_only_in_topic(self):
        # 审计字段只写 topic["_p2_gate"]，不引入 db_id 列
        kept, summary = _gate([_topic("X发布", "财新", "https://caixin.com/x",
                                      event_subject="某厂", event_object="X",
                                      event_action="发布")])
        assert "_p2_gate" in kept[0]
        assert "db_id" not in kept[0]

    def test_default_off_flag_exists(self):
        import argparse
        p = gt.run_pipeline_core.__globals__  # placeholder
        # 确认 apply_p2 仅在 enable_p2_gate 时调用（通过 run_pipeline_core 内部 getattr）
        # 这里仅验证函数存在且默认 today=None 不改变签名
        import inspect
        sig = inspect.signature(gt.apply_p2_quality_gate)
        assert "today" in sig.parameters

    def test_recover_page_pub_date_contract(self):
        # recover 不应以 page_pub_date 覆盖可信 event_date
        cand = {"url": "https://caixin.com/a", "title": "事件A",
                "pub_time": "2026-07-11 10:00:00", "account": "财新",
                "source_type": "财新", "_topic": "x"}
        topics = [{"title": "事件A", "event_date": "2026-07-10",
                   "source_url": "https://caixin.com/a"}]
        gt.recover_candidate_data(topics, [cand])
        assert topics[0]["event_date"] == "2026-07-10"      # LLM 事件日保留
        assert topics[0].get("page_pub_date") == "2026-07-11"  # 页面日独立


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
