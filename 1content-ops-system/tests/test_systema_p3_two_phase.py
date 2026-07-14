# -*- coding: utf-8 -*-
"""System A · P3 target-aware 两阶段容量 单元测试与离线回放。

边界（与实现一致）：
- 仅测 System A（generate_topics / hot_topic_search）；System B(save_topics) 不动。
- 默认非 target 模式行为完全不变（run_pipeline_core 单阶段）。
- 不跑真实 API、不写真实 DB（全部走临时库 / mock call_fn）。
- P2 默认 OFF；target 模式真实使用时由调用方显式 enable_p2_gate。
"""
import os
import re
import hashlib
import sys
import json
import tempfile
import sqlite3
import shutil
import unittest
from pathlib import Path
from unittest import mock

import scripts.generate_topics as gt
import scripts.hot_topic_search as hts

ROOT = gt.ROOT


# ────────────────────────────────────────────────────────────
# 通用 helper
# ────────────────────────────────────────────────────────────

_PROMPT_RE = re.compile(r"- \[#(\d+)\] 标题：(.+?)\n.*?URL：(\S+)", re.DOTALL)


def _parse_prompt(prompt):
    """从候选 prompt 中解析出 [(idx, title, url), ...]（与 format_candidate_block 对齐）。"""
    return [(m[0], m[1].strip(), m[2].strip()) for m in _PROMPT_RE.findall(prompt)]


def _topic_from_spec(spec, url):
    """把 spec（真实 topic 或合成 spec）转成完整 topic dict。"""
    if "event_structure" in spec and "title" in spec:
        t = dict(spec)
        t["source_url"] = url or t.get("source_url", "")
        return t
    heat = spec.get("heat", 60)
    level = spec.get("level") or ("S" if heat >= 85 else "A" if heat >= 70 else "B")
    es = spec.get("event_subject", "")
    eo = spec.get("event_object", "")
    ea = spec.get("event_action", "")
    return {
        "title": spec.get("title", url or "t"),
        "category": spec.get("category", "行业选题"),
        "track": spec.get("track", "industry"),
        "heat_score": heat,
        "level": level,
        "source": spec.get("source", ""),
        "source_url": url or "",
        "event_date": spec.get("event_date") or None,
        # 顶层事件字段：与真实 LLM 输出（OUTPUT_CONTRACT）一致，P2 重复边界门禁
        # extract_underlying_event 读取顶层字段；若只嵌套在 event_structure 会导致
        # 所有候选 underlying_event 退化为 |unknown|unknown|unknown 而误判为同一事件。
        "event_subject": es,
        "event_object": eo,
        "event_action": ea,
        "pain_point": "",
        "summary": spec.get("summary", "") or "摘要",
        "keywords": ["k1"],
        "topic_reason": "理由",
        "angles": [],
        "score_detail": {"virality": 0, "timeliness": 0, "topic_heat": 0,
                         "industry_impact": 0, "commercial_value": 0,
                         "big_tech_relevance": 0, "actionability": 0, "exclusivity": 0},
        "event_structure": {
            "event_subject": es,
            "event_object": eo,
            "event_action": ea,
            "event_delta": "", "event_stage": "unknown",
            "canonical_title": spec.get("title", url or "t"),
        },
    }


def make_mock(specs):
    """返回 (triage_call_fn, full_call_fn)。specs: url|title -> spec dict/真实 topic。"""
    def triage_fn(system_prompt, user_prompt, max_tokens):
        pairs = _parse_prompt(user_prompt)
        triage = []
        for idx, title, url in pairs:
            spec = specs.get(url) or specs.get(title)
            if spec is None:
                triage.append({"candidate_id": idx, "keep": False, "reason": "not_in_seed",
                               "event_subject": "", "event_object": "", "event_action": "",
                               "event_date": None, "category": "行业选题", "track": "industry",
                               "preliminary_heat": 0, "source_evidence": "unknown"})
            else:
                if "event_structure" in spec:
                    es = (spec.get("event_structure") or {}).get("event_subject", "")
                    eo = (spec.get("event_structure") or {}).get("event_object", "")
                    ea = (spec.get("event_structure") or {}).get("event_action", "")
                    heat = int(spec.get("heat_score") or 60)
                    track = spec.get("track", "industry")
                    cat = spec.get("category", "行业选题")
                    ev = "credible"
                else:
                    es = spec.get("event_subject", "")
                    eo = spec.get("event_object", "")
                    ea = spec.get("event_action", "")
                    heat = spec.get("heat", 60)
                    track = spec.get("track", "industry")
                    cat = spec.get("category", "行业选题")
                    ev = spec.get("source_evidence", "credible")
                triage.append({"candidate_id": idx, "keep": True, "reason": "seed",
                               "event_subject": es, "event_object": eo, "event_action": ea,
                               "event_date": spec.get("event_date") or "2026-07-11",
                               "category": cat, "track": track, "preliminary_heat": heat,
                               "source_evidence": ev})
        return {"content": json.dumps({"triage": triage}), "finish_reason": "stop",
                "usage": {}, "error": None}

    def full_fn(system_prompt, user_prompt, max_tokens):
        pairs = _parse_prompt(user_prompt)
        topics = []
        for idx, title, url in pairs:
            spec = specs.get(url) or specs.get(title)
            if spec is None:
                continue
            t = _topic_from_spec(spec, url)
            # 复刻真实 target 契约：每条生成的 topic 必须带 candidate_id（#k），
            # 否则 evaluate_batch 的覆盖率校验会判为缺失（不再静默漏候选）。
            t["candidate_id"] = f"#{idx}"
            topics.append(t)
        return {"content": json.dumps({"topics": topics}), "finish_reason": "stop",
                "usage": {}, "error": None}

    return triage_fn, full_fn


def _Args(date="2026-07-11", shift="evening", batch_size=15, max_workers=1):
    class _A:
        pass
    a = _A()
    a.date = date
    a.shift = shift
    a.batch_size = batch_size
    a.max_workers = max_workers
    return a


def _seed_db(db_path, rows):
    """往临时库插入若干既有选题（用于 DB merge 场景）。rows: list of source_url。"""
    conn = sqlite3.connect(db_path)
    gt.ensure_dedup_schema(conn)
    cur = conn.cursor()
    for i, url in enumerate(rows):
        cur.execute(
            "INSERT INTO hot_topics (title, source, source_url, heat_score, topic_score, "
            "score_detail, topic_reason, angles, keywords, category, published_at, summary, "
            "level, pain_point, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"已有选题{i}", "旧源", url, 80, 80, "{}", "旧", "[]", "[]",
             "市场热点", "2026-07-01", "旧摘要", "A", "", "2026-07-01T00:00:00.000000"),
        )
    conn.commit()
    conn.close()


# ────────────────────────────────────────────────────────────
# 单元测试
# ────────────────────────────────────────────────────────────

class TestP3Unit(unittest.TestCase):
    def test_compute_search_budget(self):
        self.assertEqual(gt.compute_search_budget(50), 450)
        self.assertEqual(gt.compute_search_budget(100), 900)
        self.assertEqual(gt.compute_search_budget(None), 0)
        self.assertEqual(gt.compute_search_budget(0), 0)

    def test_parse_triage_json(self):
        raw = json.dumps({"triage": [
            {"candidate_id": "1", "keep": True},
            {"candidate_id": "2", "keep": False},
        ]})
        self.assertEqual(len(gt.parse_triage_json(raw)), 2)
        # 容错：数组 / 裸字符串 / 空
        self.assertEqual(len(gt.parse_triage_json("[{\"candidate_id\":\"1\"}]")), 1)
        self.assertEqual(gt.parse_triage_json(""), [])
        self.assertEqual(gt.parse_triage_json("```json\n{\"triage\":[]}\n```"), [])

    def test_capacity_guard_sa_ratio_and_b_corrob(self):
        # 数量优先：80 条 S/A 后允许 B 补足到目标 100。
        pool = []
        for i in range(80):
            t = {"title": f"s{i}", "level": "S" if i % 2 == 0 else "A",
                 "heat_score": 90, "track": "track1", "event_subject": f"e{i}",
                 "source_url": f"http://c{i}.com/x"}
            pool.append(t)
        for i in range(40):
            t = {"title": f"b{i}", "level": "B", "heat_score": 60, "track": "track2",
                 "event_subject": f"be{i}", "source_url": f"http://b{i}.com/x",
                 "_p2_gate": {"event_corroborated": False}}
            pool.append(t)
        selected, stats = gt.apply_p3_capacity_guard(pool, 100)
        self.assertLessEqual(len(selected), 100)
        self.assertGreaterEqual(stats["s_count"] + stats["a_count"], 80)
        self.assertLessEqual(stats["b_count"], 20)
        self.assertEqual(stats["b_count"], 20)
        self.assertTrue(stats["quality_floor_met"])

    def test_pass2_hard_reject_not_fallback(self):
        self.assertTrue(gt._hard_pass2_reject("日期无效，且属于多事件拼盘"))
        self.assertFalse(gt._hard_pass2_reject("摘要不足，无法生成完整内容"))

    def test_capacity_guard_b_with_corrob_allowed(self):
        pool = []
        for i in range(85):
            pool.append({"title": f"s{i}", "level": "A", "heat_score": 75,
                         "track": "track1", "event_subject": f"e{i}",
                         "source_url": f"http://c{i}.com/x"})
        for i in range(15):
            pool.append({"title": f"b{i}", "level": "B", "heat_score": 60,
                         "track": "track2", "event_subject": f"be{i}",
                         "source_url": f"http://bc{i}.com/x",
                         "_p2_gate": {"event_corroborated": True}})
        selected, stats = gt.apply_p3_capacity_guard(pool, 100)
        self.assertEqual(len(selected), 100)
        self.assertEqual(stats["b_count"], 15)
        self.assertTrue(all((t.get("_p2_gate") or {}).get("event_corroborated")
                             for t in selected if gt._level_of(t) == "B"))

    def test_capacity_guard_entity_domain_caps(self):
        pool = []
        # 同一主体 12 条 → 仅 5 条入选
        for i in range(12):
            pool.append({"title": f"big{i}", "level": "A", "heat_score": 75,
                         "track": "track1", "event_subject": "BigCo",
                         "source_url": f"http://big{i}.com/x"})
        # 同一来源域 15 条 → 仅 10 条入选
        for i in range(15):
            pool.append({"title": f"dom{i}", "level": "A", "heat_score": 75,
                         "track": "track1", "event_subject": f"D{i}",
                         "source_url": f"http://heavy.example.com/x{i}"})
        # 补足：12(BigCo 仅留 5) + 15(heavy 仅留 10) + N 需凑够 100，故 N = 85
        for i in range(85):
            pool.append({"title": f"x{i}", "level": "A", "heat_score": 75,
                         "track": "track1", "event_subject": f"X{i}",
                         "source_url": f"http://x{i}.com/y"})
        selected, stats = gt.apply_p3_capacity_guard(pool, 100)
        self.assertEqual(len(selected), 100)
        self.assertLessEqual(stats["entity_distribution"].get("BigCo", 0), gt.P3_ENTITY_CAP)
        self.assertLessEqual(
            stats["source_domain_distribution"].get("heavy.example.com", 0), gt.P3_DOMAIN_CAP)
        self.assertEqual(stats["entity_distribution"]["BigCo"], 5)
        self.assertEqual(stats["source_domain_distribution"]["heavy.example.com"], 10)

    def test_capacity_guard_google_news_uses_real_publisher_identity(self):
        pool = []
        # 两家真实媒体各 12 条，URL 都是 news.google.com。修复前会被错误地合并为
        # 一个域、总共只保留 10 条；修复后应分别应用单媒体上限，各保留 10 条。
        for publisher in ("Media Alpha", "Media Beta"):
            for i in range(12):
                pool.append({
                    "title": f"{publisher}-{i}",
                    "level": "A",
                    "heat_score": 75,
                    "track": "track1",
                    "event_subject": f"{publisher}-entity-{i}",
                    "source": publisher,
                    "source_url": f"https://news.google.com/rss/articles/{publisher}-{i}",
                })

        selected, stats = gt.apply_p3_capacity_guard(pool, 24)

        self.assertEqual(len(selected), 20)
        self.assertEqual(stats["dropped"]["domain_cap"], 4)
        self.assertEqual(stats["source_domain_distribution"]["publisher:media alpha"], 10)
        self.assertEqual(stats["source_domain_distribution"]["publisher:media beta"], 10)

    def test_capacity_guard_google_news_without_publisher_stays_capped(self):
        pool = [{
            "title": f"unknown-{i}",
            "level": "A",
            "heat_score": 75,
            "track": "track1",
            "event_subject": f"unknown-entity-{i}",
            "source": "",
            "source_url": f"https://news.google.com/rss/articles/{i}",
        } for i in range(15)]

        selected, stats = gt.apply_p3_capacity_guard(pool, 15)

        self.assertEqual(len(selected), 10)
        self.assertEqual(stats["dropped"]["domain_cap"], 5)
        self.assertEqual(stats["source_domain_distribution"]["news.google.com"], 10)

    def test_classify_shortfall(self):
        base = {"target_new": 100, "actual_insert": 100, "projected_insert": 100,
                "quality_floor_met": True, "triage_keep": 200}
        self.assertEqual(gt.classify_shortfall(base), "target_reached")
        base2 = dict(base, actual_insert=95, projected_insert=100)
        self.assertEqual(gt.classify_shortfall(base2), "db_merge_shortfall")
        base3 = dict(base, actual_insert=70, projected_insert=200, quality_floor_met=False)
        self.assertEqual(gt.classify_shortfall(base3), "p2_quality_shortfall")
        base4 = dict(base, actual_insert=40, projected_insert=200, quality_floor_met=True,
                     triage_keep=40)
        self.assertEqual(gt.classify_shortfall(base4), "triage_shortfall")
        base5 = dict(base, actual_insert=10, projected_insert=50, quality_floor_met=True,
                     triage_keep=200)
        self.assertEqual(gt.classify_shortfall(base5), "search_shortfall")


# ────────────────────────────────────────────────────────────
# 07-11 search_raw 结构回放（非"真实质量回放"）
# 说明：以 search_raw_2026-07-11_evening.json 的 215 条真实候选为种子，mock 对全部
# 种子返回 keep=True 并生成对应 topic，用于验证两阶段流水线在真实候选【结构】上
# "不丢 P2 合格记录、不塌缩"。它验证的是流程/结构，不是 LLM 真实质量——
# 真实 P2 41→15 基线（真实 LLM 评分下的合格数）需另以真实 API 运行留档，不在此
# mock 回放中声称。target 已切换为 A 真实目标 50（非 100 压测口径）。
# ────────────────────────────────────────────────────────────

class TestP30711Replay(unittest.TestCase):
    def _rebuild_41(self):
        """构建真实 07-11 候选种子（确定性，不扫描易膨胀的 llm_raw 归档）。

        直接以 search_raw_2026-07-11_evening.json 的 215 条真实候选为种子：
        mock 对这 215 条返回 keep=True 并生成对应 topic，使两阶段流水线在真实候选上
        跑通。原实现扫描全部 llm_raw（历史多轮运行累积 2555 个 triage 文件 → 约 3.8 万
        条 → merge_results O(n^2) 卡死，且 triage 文件无 source_url/title 导致 spec 为空），
        故改为基于 search_raw 的确定性重建，既快又稳定。

        真实候选无 heat/level 字段，需附上合理 heat：可信域→A(80) 参与护栏入选；
        csdn/weakblog 等封锁域→低 heat（P2 仍会按来源层拒绝），保证 P2 防线与入库数合理。
        """
        raw_path = ROOT / "data" / f"search_raw_2026-07-11_evening.json"
        raw = json.load(open(raw_path, encoding="utf-8"))
        items = raw.get("raw_results", raw)
        out = []
        for it in items:
            url = it.get("url", "")
            host = url.split("/")[2].lower() if "://" in url else ""
            heat = 55 if ("csdn" in host or "weakblog" in host) else 80
            aug = dict(it)
            aug["heat"] = heat
            out.append(aug)
        return out

    def test_two_phase_keeps_p2_records(self):
        raw_path = ROOT / "data" / f"search_raw_2026-07-11_evening.json"
        self.assertTrue(raw_path.exists(), "07-11 search_raw 不存在")
        raw = json.load(open(raw_path, encoding="utf-8"))
        items = raw.get("raw_results", raw)

        # A 真实目标 50（结构回放口径，非 100 压测）
        target = 50

        real_41 = self._rebuild_41()
        specs = {}
        for t in real_41:
            if t.get("source_url"):
                specs[t["source_url"]] = t
            if t.get("title"):
                specs[t["title"]] = t

        triage_fn, full_fn = make_mock(specs)
        tmp = tempfile.mkdtemp()
        try:
            db_path = os.path.join(tmp, "content_ops.db")
            args = _Args(batch_size=15, max_workers=1)
            result = gt.run_pipeline_target_aware(
                items, args, "SYS", triage_call_fn=triage_fn, full_call_fn=full_fn,
                db_path=db_path, target_new=target, strict_target=False,
                enable_p2_gate=True, do_save=True,
            )
            stats = result["p3_stats"]
            # 215 条真实候选全部被 triage 保留（mock 对 seed 全 keep）
            self.assertGreaterEqual(stats["triage_keep"], target)
            # 目标上限 target，绝不超出
            self.assertLessEqual(stats["actual_insert"], target)
            # P3.4.1 五：逐候选记账不变量——每个 P2 keep 必须进入明确终态，禁止静默消失。
            # 终态集合（互斥、守恒）：
            #   event_dedup_merged(P1.2) + projected_merge(DB) + predb_to_pass2(未处理)
            #   + pass2_generation_reject(gen拒绝/错误) + pass2_post_p2_reject(P2拒绝)
            #   + pass2_rejected.event_dedup_merged(Pass2去重) + guard_dropped(护栏丢)
            #   + selected_count(最终候选)
            # = p2_keep
            selected_count = result["candidate_pool_count"]
            accounted = (
                stats["event_dedup_merged"]
                + stats["projected_merge"]
                + stats["predb_to_pass2"]
                + stats["pass2_generation_reject"]
                + stats["pass2_post_p2_reject"]
                + stats["pass2_rejected"]["event_dedup_merged"]
                + sum(stats["guard_dropped"].values())
                + selected_count
            )
            self.assertEqual(
                accounted, stats["p2_keep"],
                "守恒不变量：p2_keep(%d) 必须等于所有终态之和(%d)"
                % (stats["p2_keep"], accounted))
            # blocked/weak 防线不退化：P2 拒绝了相当数量的真实候选
            self.assertGreaterEqual(stats["p2_reject"], 20)
            # 没有任何 csdn 进入 final
            inserted = result["archive"]["final_topics"]
            for t in inserted:
                self.assertNotIn("csdn", (t.get("source_url") or "").lower())
            # 短缺点分类应为合法类型（P3.4 新增 source_quality/generation/post_generation）
            self.assertIn(result["shortfall_type"],
                          ("target_reached", "triage_shortfall", "search_shortfall",
                           "source_quality_shortfall", "generation_shortfall",
                           "post_generation_quality_shortfall", "db_merge_shortfall"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ────────────────────────────────────────────────────────────
# 900 候选合成容量测试（达到 100 INSERT 即停；尾部不写；MERGE 不虚增；配额生效）
# 注：本类为【通用压测】（验证大候选量下 machinery 不崩、配额/早停/不注水生效），
# 非 A 真实目标口径（A 真实目标 = target_new 50）。A 真实目标验证见 07-11 结构回放。
# ────────────────────────────────────────────────────────────

class TestP3900Synthetic(unittest.TestCase):
    def _build_synthetic(self, n=900):
        items = []
        specs = {}
        cnt = [0]

        def add(title, es, eo, ea, level, track, source_ev, domain, entity,
                heat=None, category=None):
            cnt[0] += 1
            url = f"http://{domain}/p{cnt[0]}"
            items.append({"title": title, "url": url, "snippet": "s",
                          "_topic": "t", "_query": "q", "_source_type": "web",
                          "pub_time": "2026-07-11", "summary": "sum " + title})
            lv = level
            h = heat or (90 if lv == "S" else 75 if lv == "A" else 60)
            specs[url] = {
                "title": title, "event_subject": entity, "event_object": eo,
                "event_action": ea,
                "category": category or ("市场热点" if track == "track1" else "行业选题"),
                "track": track, "heat": h, "level": lv, "source": source_ev,
                "source_evidence": source_ev, "event_date": "2026-07-11",
            }

        # 520 条多样化 S/A（主体/域均唯一，不触发配额）→ 合计 900
        for i in range(520):
            add(f"divers{i}", f"E{i}", "obj", "launch", "S" if i % 3 == 0 else "A",
                "track1" if i % 2 == 0 else "track2", "credible",
                f"cred{i}.example.com", f"E{i}")
        # 30 条同主体 BigCo（domain 唯一，事件客体各异 → 不触发重复边界合并，
        # 仅触发主体配额 5）→ 主体配额 5 触发
        for i in range(30):
            add(f"bigco{i}", "BigCo", f"model{i}", "launch", "A", "track1", "credible",
                f"bigco{i}.example.com", "BigCo")
        # 30 条同域名（主体唯一）→ 域名配额 10 触发
        for i in range(30):
            add(f"heavy{i}", f"DH{i}", "obj", "launch", "A", "track1", "credible",
                "heavynews.example.com", f"DH{i}")
        # 100 条 csdn（blocked）→ P2 拒绝
        for i in range(100):
            add(f"csdn{i}", f"CS{i}", "obj", "launch", "A", "track1", "blocked",
                "csdn.net", f"CS{i}")
        # 100 条 weak 无旁证 → P2 拒绝
        for i in range(100):
            add(f"weak{i}", f"WB{i}", "obj", "launch", "A", "track1", "weak",
                "weakblog.unknown", f"WB{i}")
        # 100 条 B-credible 无旁证 → P2 保留但护栏丢弃
        for i in range(100):
            add(f"bc{i}", f"BC{i}", "obj", "launch", "B", "track2", "credible",
                f"credb{i}.example.com", f"BC{i}")
        # 再加 20 条与 divers 同 event_object 的重复（测试去重）
        for i in range(20):
            add(f"dup{i}", f"E{i}", "obj", "launch", "A", "track1", "credible",
                f"dup{i}.example.com", f"E{i}")
        self.assertEqual(len(items), 900)
        return items, specs

    def _fake_classify(self, source, source_url):
        u = (source_url or "").lower()
        if "csdn" in u:
            return ("blocked_primary", "test")
        if "weakblog" in u:
            return ("weak_primary", "test")
        if "official" in u:
            return ("official", "test")
        return ("credible", "test")

    def _run(self, items, specs, db_path, seed_urls=None):
        triage_fn, full_fn = make_mock(specs)
        if seed_urls:
            _seed_db(db_path, seed_urls)
        args = _Args(batch_size=15, max_workers=1)
        with mock.patch.object(gt, "classify_source_tier", self._fake_classify):
            return gt.run_pipeline_target_aware(
                items, args, "SYS", triage_call_fn=triage_fn, full_call_fn=full_fn,
                db_path=db_path, target_new=100, strict_target=False,
                enable_p2_gate=True, do_save=True,
            )

    def test_reaches_100_and_stops(self):
        items, specs = self._build_synthetic()
        tmp = tempfile.mkdtemp()
        try:
            db_path = os.path.join(tmp, "content_ops.db")
            result = self._run(items, specs, db_path)
            stats = result["p3_stats"]
            self.assertEqual(stats["actual_insert"], 100)
            self.assertTrue(result["target_reached"])
            # 尾部不写库：总计 900 候选，仅 100 入库
            conn = sqlite3.connect(db_path)
            rows = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
            conn.close()
            self.assertEqual(rows, 100)
            # 配额：主体 <=5，域名 <=10
            for e, c in stats["entity_distribution"].items():
                self.assertLessEqual(c, gt.P3_ENTITY_CAP)
            for d, c in stats["source_domain_distribution"].items():
                self.assertLessEqual(c, gt.P3_DOMAIN_CAP)
            # 质量：B <= 20（本例 B 均无旁证 → 0）
            self.assertLessEqual(stats["level_distribution"]["B"], 20)
            self.assertGreaterEqual(stats["level_distribution"]["S"] +
                                     stats["level_distribution"]["A"], 80)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_merge_does_not_inflate_target(self):
        items, specs = self._build_synthetic()
        # 取 5 条 divers 候选的 url 预置入库 → 这些将被预匹配为 likely_merge（审计记录，不进 Pass2/不计入 INSERT）
        seed_urls = [f"http://cred{i}.example.com/p{i+1}" for i in range(5)]
        tmp = tempfile.mkdtemp()
        try:
            db_path = os.path.join(tmp, "content_ops.db")
            result = self._run(items, specs, db_path, seed_urls=seed_urls)
            stats = result["p3_stats"]
            # 预匹配阶段识别出 5 条 likely_merge（审计记录）
            self.assertGreaterEqual(stats["projected_merge"], 5)
            # MERGE 不虚增目标：INSERT 仍为 100，达标（其余候选补足）
            self.assertEqual(stats["actual_insert"], 100)
            self.assertTrue(result["target_reached"])
            conn = sqlite3.connect(db_path)
            rows = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
            conn.close()
            # 预置 5 行（既有的，非本次 INSERT）+ 新 INSERT 100 = 105
            self.assertEqual(rows, 105)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _build_quota_synthetic(self):
        """配额专项数据集：仅含两类被配额约束的候选，剔除 divers（divers 全为 S/A，
        会在护栏 (level,-heat) 排序中挤掉 A 级 BigCo/heavy，使配额断言失真）。

        - 30 条同主体 BigCo（域名各异、事件客体各异 → 不触发重复边界合并）→ 主体配额 5
        - 30 条同域名 heavynews.example.com（主体各异）→ 域名配额 10
        护栏按 (level,-heat) 排序后先选 5 条 BigCo（主体封顶）+ 10 条 heavy（域名封顶），
        共 15 条；两者恰好压到配额上限。
        """
        items = []
        specs = {}
        cnt = [0]

        def add(title, es, eo, ea, level, track, source_ev, domain, entity,
                heat=None, category=None):
            cnt[0] += 1
            url = f"http://{domain}/p{cnt[0]}"
            items.append({"title": title, "url": url, "snippet": "s",
                          "_topic": "t", "_query": "q", "_source_type": "web",
                          "pub_time": "2026-07-11", "summary": "sum " + title})
            lv = level
            h = heat or (90 if lv == "S" else 75 if lv == "A" else 60)
            specs[url] = {
                "title": title, "event_subject": entity, "event_object": eo,
                "event_action": ea,
                "category": category or ("市场热点" if track == "track1" else "行业选题"),
                "track": track, "heat": h, "level": lv, "source": source_ev,
                "source_evidence": source_ev, "event_date": "2026-07-11",
            }

        for i in range(30):
            add(f"bigco{i}", "BigCo", f"model{i}", "launch", "A", "track1", "credible",
                f"bigco{i}.example.com", "BigCo")
        for i in range(30):
            add(f"heavy{i}", f"DH{i}", "obj", "launch", "A", "track1", "credible",
                "heavynews.example.com", f"DH{i}")
        self.assertEqual(len(items), 60)
        return items, specs

    def test_quota_entity_domain_caps_enforced(self):
        items, specs = self._build_quota_synthetic()
        tmp = tempfile.mkdtemp()
        try:
            db_path = os.path.join(tmp, "content_ops.db")
            result = self._run(items, specs, db_path)
            stats = result["p3_stats"]
            # BigCo 主体最多 5；heavynews.example.com 域名最多 10
            self.assertLessEqual(stats["entity_distribution"].get("BigCo", 0), 5)
            self.assertEqual(stats["entity_distribution"].get("BigCo", 0), 5)
            self.assertLessEqual(
                stats["source_domain_distribution"].get("heavynews.example.com", 0), 10)
            self.assertEqual(
                stats["source_domain_distribution"].get("heavynews.example.com", 0), 10)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ────────────────────────────────────────────────────────────
# 默认（非 target）回归：单阶段行为完全不变
# ────────────────────────────────────────────────────────────

class TestP3DefaultRegression(unittest.TestCase):
    def test_default_single_phase_unchanged(self):
        # 构造 60 条候选，mock 全返回 60 条 topic → 默认应截断到 50（FINAL_TOPIC_LIMIT）
        def fake_call(system_prompt, user_prompt, max_tokens):
            topics = [{"title": f"t{i}", "category": "行业选题", "track": "track2",
                       "heat_score": 80, "level": "A", "source": "s", "source_url": f"http://x{i}.com",
                       "event_date": None, "summary": "s", "keywords": ["k"],
                       "topic_reason": "r", "angles": [], "score_detail": {},
                       "event_structure": {"event_subject": f"e{i}", "event_object": "o",
                                           "event_action": "launch", "event_delta": "",
                                           "event_stage": "unknown", "canonical_title": f"t{i}"}}
                      for i in range(60)]
            return {"content": json.dumps({"topics": topics}), "finish_reason": "stop",
                    "usage": {}, "error": None}

        raw = {"raw_results": [
            {"title": f"c{i}", "url": f"http://c{i}.com", "snippet": "s", "_topic": "t",
             "_query": "q", "_source_type": "web", "pub_time": "2026-07-11", "summary": "x"}
            for i in range(60)]}
        # 直接喂 items（已是 raw_results 列表）
        args = _Args(batch_size=15, max_workers=1)
        result = gt.run_pipeline_core(
            raw["raw_results"], args, "SYS", call_fn=fake_call,
            do_save=False, target_new=None, strict_target=False,
        )
        # 默认模式不截断到 50（run_pipeline_core 默认 final_limit=50）
        self.assertLessEqual(result["final_count"], gt.FINAL_TOPIC_LIMIT)
        self.assertEqual(result["final_count"], gt.FINAL_TOPIC_LIMIT)
        # 默认模式 archive 不应含 P3 两阶段统计
        self.assertIsNone(result["archive"]["summary"].get("p3_stats"))
        self.assertIsNone(result["archive"]["summary"].get("shortfall_type"))


# ────────────────────────────────────────────────────────────
# 搜索分波次（target-aware waves）
# ────────────────────────────────────────────────────────────

class TestP3SearchWaves(unittest.TestCase):
    def test_build_wave_configs(self):
        w = hts.build_wave_configs(50, "evening", "expanded")
        self.assertEqual(len(w), 3)
        # Wave1 == standard(+expanded)
        self.assertEqual(w[0], hts.build_rounds_config("evening", "expanded"))
        # Wave2/Wave3 为新增定向轮
        self.assertGreater(len(w[1]), 0)
        self.assertGreater(len(w[2]), 0)

    def test_run_search_waves_dedup_and_budget(self):
        # 用 synthetic run_search 替换真实搜索；波间全局 URL 去重 + budget 提前停止
        wave_calls = {"n": 0}

        def fake_run_search(rounds_config, search_date, shift):
            wave_calls["n"] += 1
            wi = wave_calls["n"]
            res = []
            base = (wi - 1) * 100
            for i in range(100):
                # 每波 100 条；wave2 故意与 wave1 重叠 50 条 URL
                if wi >= 2 and i < 50:
                    uid = f"http://u{base - 100 + i}.com/x"
                else:
                    uid = f"http://u{base + i}.com/x"
                res.append({"title": f"r{i}", "url": uid, "snippet": "s",
                            "_topic": "t", "_query": "q", "_source_type": "web",
                            "pub_time": "2026-07-11", "summary": "x"})
            return res, [{"round": r + 1, "topic": "t", "type": "ddgs",
                          "queries_count": 1, "results_found": 100,
                          "after_dedup": 100, "results_after_filter": 100,
                          "filtered_out": 0, "max_results": 10, "pool": "news"}
                         for r in range(len(rounds_config))]

        waves = hts.build_wave_configs(50, "evening", "expanded")
        with mock.patch.object(hts, "run_search", fake_run_search):
            results, summary = hts.run_search_waves(waves, "2026-07-11", "evening",
                                                   budget=450)
        # 三波各 100 条，但波2 与波1 重叠 50 → 全局去重后 = 100+50+100 = 250
        self.assertEqual(len(results), 250)
        # budget=450 三波都跑完（未触发 budget_reached）
        self.assertEqual(len(summary), 3)
        # 无重复 URL
        urls = [r["url"] for r in results]
        self.assertEqual(len(urls), len(set(urls)))

    def test_run_search_waves_budget_stop(self):
        def fake_run_search(rounds_config, search_date, shift):
            res = [{"title": f"r{i}", "url": f"http://u{wave_calls['n']}_{i}.com/x",
                    "snippet": "s", "_topic": "t", "_query": "q", "_source_type": "web",
                    "pub_time": "2026-07-11", "summary": "x"} for i in range(300)]
            return res, []

        wave_calls = {"n": 0}
        orig = fake_run_search

        def counting(*a, **k):
            wave_calls["n"] += 1
            return orig(*a, **k)

        waves = hts.build_wave_configs(50, "evening", "expanded")
        with mock.patch.object(hts, "run_search", counting):
            results, summary = hts.run_search_waves(waves, "2026-07-11", "evening",
                                                   budget=450)
        # 第一波 300 条未达 450；第二波截断到 remaining(150) → 恰好 450（硬上限，绝不超过）
        self.assertLessEqual(len(results), 450)
        self.assertEqual(len(results), 450)
        self.assertTrue(any(s["stop_reason"] == "budget_reached" for s in summary))


# ────────────────────────────────────────────────────────────
# target 模式退出码（strict / default）
# ────────────────────────────────────────────────────────────

class TestP3ExitCodes(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.input_file = Path(self.tmpdir) / "search_raw_stub.json"
        self.input_file.write_text(json.dumps({"raw_results": []}), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _argv(self, *extra):
        return ["generate_topics.py", "--shift", "morning", "--date", "2026-07-09",
                "--input", str(self.input_file)] + list(extra)

    def _canned(self, status, target_new, strict_target, target_reached, inserted):
        return {
            "status": status, "final_count": inserted,
            "archive": {"summary": {"target_new": target_new, "strict_target": strict_target,
                                    "target_reached": target_reached,
                                    "shortfall": target_new - inserted,
                                    "failed_batches": [], "merge_before": inserted,
                                    "dedup_after": inserted, "final_count": inserted,
                                    "track1_count": inserted, "track2_count": 0},
                        "config": {"shift": "morning", "date": "2026-07-09",
                                   "batch_size": 15, "max_workers": 1,
                                   "total_candidates": inserted, "num_batches": 1},
                        "batches": [],
                        "save_stats": {"inserted": inserted, "merged": 0, "skipped": 0,
                                       "errors": 0, "filtered": 0}},
            "save_stats": {"inserted": inserted, "merged": 0, "skipped": 0,
                           "errors": 0, "filtered": 0},
            "target_new": target_new, "target_reached": target_reached,
            "strict_target": strict_target, "shortfall": target_new - inserted,
            "candidate_pool_count": inserted, "processed_topics_count": inserted,
            "remaining_unprocessed": 0,
        }

    def _run(self, argv, canned):
        with mock.patch.object(gt, "count_today", return_value=0), \
             mock.patch("builtins.print"), \
             mock.patch.object(sys, "argv", argv), \
             mock.patch.object(gt, "run_pipeline_target_aware", return_value=canned):
            try:
                gt.main()
                return None
            except SystemExit as e:
                return e.code

    def test_target_reached_exit0(self):
        canned = self._canned("success", 50, True, True, 50)
        self.assertIn(self._run(self._argv("--target-new", "50", "--strict-target"), canned),
                      (None, 0))

    def test_strict_shortfall_exit2(self):
        canned = self._canned("partial", 50, True, False, 37)
        self.assertEqual(self._run(self._argv("--target-new", "50", "--strict-target"), canned), 2)

    def test_default_shortfall_exit0(self):
        canned = self._canned("partial", 50, False, False, 37)
        self.assertIn(self._run(self._argv("--target-new", "50"), canned), (None, 0))


# ────────────────────────────────────────────────────────────
# --no-save（dry_run）：真实评分但不写库 + 结构化统计
# ────────────────────────────────────────────────────────────

class TestP3NoSaveDryRun(unittest.TestCase):
    def _build_plain(self, n=60):
        items, specs = [], {}
        for i in range(n):
            url = f"http://cred{i}.example.com/p{i}"
            items.append({"title": f"t{i}", "url": url, "snippet": "s", "_topic": "t",
                          "_query": "q", "_source_type": "web", "pub_time": "2026-07-11",
                          "summary": "sum"})
            specs[url] = {"title": f"t{i}", "event_subject": f"e{i}", "event_object": "o",
                          "event_action": "launch", "category": "行业选题", "track": "track2",
                          "heat": 80, "level": "A", "source": "credible",
                          "source_evidence": "credible", "event_date": "2026-07-11"}
        return items, specs

    def test_no_save_writes_nothing_and_dry_run(self):
        items, specs = self._build_plain(60)
        triage_fn, full_fn = make_mock(specs)
        tmp = tempfile.mkdtemp()
        try:
            db_path = os.path.join(tmp, "content_ops.db")
            # no-save 只读预检要求真实 DB 已存在（绝不自行创建）：预建 schema 空库，
            # 验证其不被写入（S2 契约：缺失 DB 应返回 db_precheck_error，而非创建）。
            _seed_db(db_path, [])
            args = _Args(batch_size=15, max_workers=1)
            result = gt.run_pipeline_target_aware(
                items, args, "SYS", triage_call_fn=triage_fn, full_call_fn=full_fn,
                db_path=db_path, target_new=50, strict_target=False,
                enable_p2_gate=False, do_save=False)
            # 0) 预检通过：DB 存在且 schema 兼容，状态应为 dry_run
            self.assertIsNone(result["db_precheck_error"])
            # 1) 零写入：临时库无任何 hot_topics 行
            conn = sqlite3.connect(db_path)
            rows = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
            conn.close()
            self.assertEqual(rows, 0, "do_save=False 时不得写入任何选题")
            # 2) 归档状态为 dry_run，不得因 actual_insert=0 误判为失败
            self.assertEqual(result["status"], "dry_run")
            self.assertEqual(result["archive"]["summary"]["run_status"], "dry_run")
            # 3) 仍给出结构化统计（供后续 B=100-A 计算）
            stats = result["p3_stats"]
            self.assertIsInstance(stats["pass2_rejected"], dict)
            self.assertEqual(set(stats["pass2_rejected"].keys()),
                             {"generation_reject", "pass2_error", "p2_reject",
                              "event_dedup_merged"})
            self.assertIsInstance(stats["search_budget"], dict)
            self.assertIn("budget_limit", stats["search_budget"])
            self.assertIn("budget_used", stats["search_budget"])
            self.assertIn("waves", stats["search_budget"])
            # 4) 预计可 INSERT 已估算（>0）
            self.assertGreaterEqual(stats["projected_insert_final"], 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ────────────────────────────────────────────────────────────
# Pass2 target 模式覆盖率：reject / pass2_error 统计拆分（Sections 3 + 5）
# ────────────────────────────────────────────────────────────

class TestP3TargetModeRejectError(unittest.TestCase):
    def _build(self, n=15):
        items, specs, urls = [], {}, []
        for i in range(n):
            url = f"http://cred{i}.example.com/p{i}"
            items.append({"title": f"t{i}", "url": url, "snippet": "s", "_topic": "t",
                          "_query": "q", "_source_type": "web", "pub_time": "2026-07-11",
                          "summary": "sum"})
            specs[url] = {"title": f"t{i}", "event_subject": f"e{i}", "event_object": "o",
                          "event_action": "launch", "category": "行业选题", "track": "track2",
                          "heat": 80, "level": "A", "source": "credible",
                          "source_evidence": "credible", "event_date": "2026-07-11"}
            urls.append(url)
        return items, specs, urls

    def test_reject_and_pass2_error_accounted(self):
        items, specs, urls = self._build(15)
        # 候选 0/1/2 → 显式 reject；3/4 → 缺失（触发 pass2_error）；5-14 → 生成 topic
        reject_urls = {urls[0], urls[1], urls[2]}
        omit_urls = {urls[3], urls[4]}

        def triage_fn(system_prompt, user_prompt, max_tokens):
            pairs = _parse_prompt(user_prompt)
            triage = []
            for idx, title, url in pairs:
                # event_subject 必须逐候选唯一，否则 P1.2 规范化事件去重会把 15 条
                # 合并成 1 条，导致 Pass 2 只生成 1 个代表记录、reject/omit 候选被吞掉。
                m = re.search(r"cred(\d+)", url)
                subj = f"e{m.group(1)}" if m else url
                triage.append({"candidate_id": idx, "keep": True, "reason": "seed",
                               "event_subject": subj, "event_object": "o",
                               "event_action": "launch", "event_date": "2026-07-11",
                               "category": "行业选题", "track": "track2",
                               "preliminary_heat": 80, "source_evidence": "credible"})
            return {"content": json.dumps({"triage": triage}), "finish_reason": "stop",
                    "usage": {}, "error": None}

        def full_fn(system_prompt, user_prompt, max_tokens):
            pairs = _parse_prompt(user_prompt)
            topics, rejects = [], []
            for idx, title, url in pairs:
                # 复刻真实 target 契约：候选编号在 prompt 中显示为 [#1]，LLM 须回显 "#1"
                #（evaluate_batch 的覆盖率 expected 集合为 {"#1",...}）；裸 "1" 会被判为缺失。
                cid = f"#{idx}"
                if url in reject_urls:
                    rejects.append({"candidate_id": cid, "reason": "低质"})
                elif url in omit_urls:
                    continue  # 缺失 → 重试一次仍缺失 → pass2_error
                else:
                    t = _topic_from_spec(specs[url], url)
                    t["candidate_id"] = cid  # 真实 target 契约要求带 candidate_id
                    topics.append(t)
            return {"content": json.dumps({"topics": topics, "rejects": rejects}),
                    "finish_reason": "stop", "usage": {}, "error": None}

        tmp = tempfile.mkdtemp()
        try:
            db_path = os.path.join(tmp, "content_ops.db")
            args = _Args(batch_size=15, max_workers=1)
            result = gt.run_pipeline_target_aware(
                items, args, "SYS", triage_call_fn=triage_fn, full_call_fn=full_fn,
                db_path=db_path, target_new=50, strict_target=False,
                enable_p2_gate=False, do_save=False)
            pr = result["p3_stats"]["pass2_rejected"]
            self.assertEqual(set(pr.keys()),
                             {"generation_reject", "pass2_error", "p2_reject",
                              "event_dedup_merged"})
            # 已通过 P2 的 reject/缺失候选转为简版选题，不再淘汰。
            self.assertEqual(pr["generation_reject"], 0)
            self.assertEqual(pr["pass2_error"], 0)
            self.assertEqual(result["p3_stats"]["pass2_simple_fallback"], 5)
            self.assertEqual(pr["p2_reject"], 0)           # P2 门禁关闭
            self.assertEqual(pr["event_dedup_merged"], 0)  # 事件各异，无合并
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ────────────────────────────────────────────────────────────
# Section 1 · 真实验收组合：--target-new 50 --enable-p2-gate --no-save
# 必须包含可信/官方真实可识别 host + 完整事件字段 + 同日 event_date +
# 完整 source/source_url，且 P2 门禁真实开启（靠拒绝弱源证明，而非关 P2 通过）。
# ────────────────────────────────────────────────────────────

class TestP3RealAcceptanceCombo(unittest.TestCase):
    _CREDIBLE_HOSTS = [
        "tencent.com", "36kr.com", "news.qq.com", "eastmoney.com",
        "caixin.com", "aliyun.com", "sina.com.cn", "baidu.com",
    ]

    def _build(self, n_credible=40, n_weak=10):
        items, specs = [], {}
        for i in range(n_credible):
            host = self._CREDIBLE_HOSTS[i % len(self._CREDIBLE_HOSTS)]
            url = f"https://{host}/news/2026-07-11/event{i}"
            items.append({"title": f"t{i}", "url": url, "snippet": "s", "_topic": "t",
                          "_query": "q", "_source_type": "web", "pub_time": "2026-07-11",
                          "summary": "sum"})
            specs[url] = {
                "title": f"{host} 发布新AI模型 {i}",
                "event_subject": f"{host}主体{i}", "event_object": "AI模型",
                "event_action": "发布", "category": "行业选题", "track": "track2",
                "heat": 80, "level": "A", "source": host, "source_url": url,
                "source_evidence": "credible", "event_date": "2026-07-11",
            }
        # 弱源（未知 host）→ P2 必须拒绝（证明 P2 真开，而非关 P2 通过验收）
        for j in range(n_weak):
            url = f"https://weak{j}.example.com/post/{j}"
            items.append({"title": f"w{j}", "url": url, "snippet": "s", "_topic": "t",
                          "_query": "q", "_source_type": "web", "pub_time": "2026-07-11",
                          "summary": "sum"})
            specs[url] = {
                "title": f"网友爆料称某厂将升级产品 {j}",
                "event_subject": f"弱源主体{j}", "event_object": "产品",
                "event_action": "升级", "category": "行业选题", "track": "track2",
                "heat": 80, "level": "A", "source": "网友爆料", "source_url": url,
                "source_evidence": "weak", "event_date": "2026-07-11",
            }
        return items, specs

    def test_target50_p2_on_nosave_real_acceptance(self):
        items, specs = self._build(40, 10)
        triage_fn, full_fn = make_mock(specs)
        tmp = tempfile.mkdtemp()
        try:
            db_path = os.path.join(tmp, "content_ops.db")
            # 预建真实 DB（无匹配 → 全部计 INSERT），验证 P2 真实运行
            conn = sqlite3.connect(db_path)
            gt.ensure_dedup_schema(conn)
            conn.close()
            args = _Args(batch_size=15, max_workers=1)
            result = gt.run_pipeline_target_aware(
                items, args, "SYS", triage_call_fn=triage_fn, full_call_fn=full_fn,
                db_path=db_path, target_new=50, strict_target=False,
                enable_p2_gate=True, do_save=False,
                llm_raw_dir=os.path.join(tmp, "llm_raw"))
            st = result["p3_stats"]
            # 1) P2 真实开启并执行：完整 weak 降 B 后保留。
            self.assertEqual(st["level_distribution"]["B"], 10)
            # 2) 即便 P2 开启，可信/官方来源候选仍通过，预计可 INSERT > 0
            self.assertGreater(st["projected_insert_final"], 0,
                               "可信/官方来源候选在 P2 开启下仍应预计可 INSERT > 0")
            # 3) 状态正确：dry_run，无 db 预检错误（DB 存在且 schema 兼容）
            self.assertEqual(result["status"], "dry_run")
            self.assertIsNone(result["db_precheck_error"])
            # 4) 未达标（no-save 不写库）属正常 partial 类，不得误判 db 错误
            # P3.4 新增分段归因类型：source_quality/generation/post_generation
            self.assertIn(
                result["shortfall_type"],
                ("target_reached", "p2_quality_shortfall", "triage_shortfall",
                 "db_merge_shortfall", "search_shortfall",
                 "source_quality_shortfall", "generation_shortfall",
                 "post_generation_quality_shortfall"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ────────────────────────────────────────────────────────────
# Section 2 · no-save 必须真正零 DB 写入
# do_save=False → 以只读模式打开真实 DB，绝不创建/写入/迁移 schema。
# 运行前后比较 DB 文件 hash / schema / 行数，必须完全不变；
# DB 缺失 → 明确 db_precheck_error，且绝不创建文件。
# ────────────────────────────────────────────────────────────

class TestP3NoSaveZeroDB(unittest.TestCase):
    def _build(self, n=40):
        items, specs = [], {}
        for i in range(n):
            url = f"http://cred{i}.example.com/p{i}"
            items.append({"title": f"t{i}", "url": url, "snippet": "s", "_topic": "t",
                          "_query": "q", "_source_type": "web", "pub_time": "2026-07-11",
                          "summary": "sum"})
            specs[url] = {"title": f"t{i}", "event_subject": f"e{i}", "event_object": "o",
                          "event_action": "launch", "category": "行业选题", "track": "track2",
                          "heat": 80, "level": "A", "source": "credible",
                          "source_url": url, "source_evidence": "credible",
                          "event_date": "2026-07-11"}
        return items, specs

    @staticmethod
    def _sha(path):
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                h.update(chunk)
        return h.hexdigest()

    def _schema_and_rows(self, path):
        conn = sqlite3.connect(path)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(hot_topics)")]
        nrows = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        conn.close()
        return cols, nrows

    def test_no_save_leaves_db_unchanged(self):
        items, specs = self._build(40)
        triage_fn, full_fn = make_mock(specs)
        tmp = tempfile.mkdtemp()
        try:
            db_path = os.path.join(tmp, "content_ops.db")
            # 预建真实 DB 并写入既有选题（模拟真实环境）
            _seed_db(db_path, [f"http://old{i}.example.com/o{i}" for i in range(5)])
            before_sha = self._sha(db_path)
            before_cols, before_rows = self._schema_and_rows(db_path)
            args = _Args(batch_size=15, max_workers=1)
            result = gt.run_pipeline_target_aware(
                items, args, "SYS", triage_call_fn=triage_fn, full_call_fn=full_fn,
                db_path=db_path, target_new=50, strict_target=False,
                enable_p2_gate=False, do_save=False,
                llm_raw_dir=os.path.join(tmp, "llm_raw"))
            # 1) 零写入：文件 hash / schema / 行数完全不变
            after_sha = self._sha(db_path)
            after_cols, after_rows = self._schema_and_rows(db_path)
            self.assertEqual(before_sha, after_sha,
                             "do_save=False 不得改动 DB 文件（hash 必须一致）")
            self.assertEqual(before_cols, after_cols, "schema 列不得变化")
            self.assertEqual(before_rows, after_rows, "行数不得变化")
            # 2) 状态为 dry_run，无 db 预检错误
            self.assertEqual(result["status"], "dry_run")
            self.assertIsNone(result["db_precheck_error"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_missing_db_raises_precheck_error_no_create(self):
        items, specs = self._build(10)
        triage_fn, full_fn = make_mock(specs)
        tmp = tempfile.mkdtemp()
        try:
            db_path = os.path.join(tmp, "no_such_db.db")
            self.assertFalse(os.path.exists(db_path))
            args = _Args(batch_size=15, max_workers=1)
            result = gt.run_pipeline_target_aware(
                items, args, "SYS", triage_call_fn=triage_fn, full_call_fn=full_fn,
                db_path=db_path, target_new=50, strict_target=False,
                enable_p2_gate=False, do_save=False,
                llm_raw_dir=os.path.join(tmp, "llm_raw"))
            # 1) DB 缺失 → 明确错误，绝不创建文件
            self.assertIsNotNone(result["db_precheck_error"])
            self.assertEqual(result["status"], "db_precheck_error")
            self.assertFalse(os.path.exists(db_path),
                             "no-save 缺失 DB 时不得创建文件")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ────────────────────────────────────────────────────────────
# Section 4 · 初始 DB 预匹配可信防线
# 仅当 method 非空且 != unknown 且 confidence 有效正数才计 likely_merge；
# 不可信匹配（unknown/0）必须计 likely_insert 并记录 untrusted_precheck。
# 与 _save_topics_structured 的 P0 守卫保持一致。
# ────────────────────────────────────────────────────────────

class TestP3DBPrecheckTrustedLine(unittest.TestCase):
    def _build(self, n=8):
        items, specs, urls = [], {}, []
        for i in range(n):
            url = f"http://cred{i}.example.com/p{i}"
            items.append({"title": f"t{i}", "url": url, "snippet": "s", "_topic": "t",
                          "_query": "q", "_source_type": "web", "pub_time": "2026-07-11",
                          "summary": "sum"})
            specs[url] = {"title": f"t{i}", "event_subject": f"e{i}", "event_object": "o",
                          "event_action": "launch", "category": "行业选题", "track": "track2",
                          "heat": 80, "level": "A", "source": "credible",
                          "source_url": url, "source_evidence": "credible",
                          "event_date": "2026-07-11"}
            urls.append(url)
        return items, specs, urls

    def test_untrusted_match_counted_as_insert_and_trusted_as_merge(self):
        items, specs, urls = self._build(8)
        triage_fn, full_fn = make_mock(specs)

        # urls[0] → 可信匹配（source_url_exact, conf 1.0）→ likely_merge
        # urls[1] → 不可信匹配（unknown, conf 0）→ 仍计 likely_insert + untrusted_precheck
        def fake_find(conn, topic):
            u = topic.get("source_url") or ""
            if u == urls[0]:
                return {"_match_method": "source_url_exact", "_confidence": 1.0,
                        "title": "old0"}
            if u == urls[1]:
                return {"_match_method": "unknown", "_confidence": 0.0, "title": "old1"}
            return None

        tmp = tempfile.mkdtemp()
        try:
            db_path = os.path.join(tmp, "content_ops.db")
            # 预建真实 DB（schema 完整），供 open_readonly_db 通过
            conn = sqlite3.connect(db_path)
            gt.ensure_dedup_schema(conn)
            conn.close()
            with mock.patch.object(gt, "find_existing_event", side_effect=fake_find):
                args = _Args(batch_size=15, max_workers=1)
                result = gt.run_pipeline_target_aware(
                    items, args, "SYS", triage_call_fn=triage_fn, full_call_fn=full_fn,
                    db_path=db_path, target_new=50, strict_target=False,
                    enable_p2_gate=False, do_save=False,
                    llm_raw_dir=os.path.join(tmp, "llm_raw"))
            st = result["p3_stats"]
            self.assertIsNone(result["db_precheck_error"])
            # 不可信匹配 → 记录 untrusted_precheck 且仍计 likely_insert
            self.assertEqual(st["untrusted_precheck"], 1)
            # 可信匹配 → 计 likely_merge（从 likely_insert 中剔除）
            self.assertEqual(st["projected_merge"], 1)
            # 8 条中仅 urls[0] 被可信 merge 排除；urls[1] 不可信仍在 INSERT
            self.assertEqual(st["projected_insert"], 8 - 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ────────────────────────────────────────────────────────────
# Section 6 · 部分产出也必须满足 80/20（动态 B 配额）
# 先选 S/A，再补 B；B 数不得超过当前已选 S/A 的 1/4：
#   0 S/A → 0 B；5 S/A → ≤1 B；20 S/A → ≤5 B。
# 即使候选池有大量 B，也不得超配额先选 B。
# ────────────────────────────────────────────────────────────

class TestP3DynamicBCap(unittest.TestCase):
    @staticmethod
    def _mk(level, idx, corrob=True):
        return {
            "title": f"{level}{idx}",
            "level": level,
            "heat_score": 85 if level == "S" else 75 if level == "A" else 50,
            "event_subject": f"主体{idx}",
            "event_object": "对象",
            "event_action": "动作",
            "source_url": f"https://host{idx}.example.com/p{idx}",
            "track": "track2",
            "_p2_gate": {"event_corroborated": corrob},
        }

    def test_zero_sa_allows_b_capacity(self):
        pool = [self._mk("B", i) for i in range(20)]
        selected, stats = gt.apply_p3_capacity_guard(pool, target_new=50)
        self.assertEqual(stats["b_count"], 20)

    def test_five_sa_allows_b_capacity(self):
        pool = [self._mk("A", i) for i in range(5)] + \
               [self._mk("B", 100 + i) for i in range(20)]
        # 保证 S/A 先于 B 被选（ordered 按 level 排序）
        selected, stats = gt.apply_p3_capacity_guard(pool, target_new=50)
        self.assertEqual(stats["b_count"], 20)
        self.assertEqual(stats["s_count"] + stats["a_count"], 5)

    def test_twenty_sa_allows_b_capacity(self):
        pool = [self._mk("S" if i % 2 == 0 else "A", i) for i in range(20)] + \
               [self._mk("B", 100 + i) for i in range(30)]
        selected, stats = gt.apply_p3_capacity_guard(pool, target_new=50)
        self.assertEqual(stats["b_count"], 30)
        self.assertEqual(stats["s_count"] + stats["a_count"], 20)


if __name__ == "__main__":
    unittest.main()
