#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_systema_event_merge_regression.py — System A P0 入库去重错配回归测试
============================================================================
复现并阻断 id=642 坏例（LongCat 标题 + Kimi summary/source 混合记录）。

三个核心回归场景（全部使用临时 DB，不碰真实 content_ops.db，不调任何 API）：

  1. Kimi K2.6 / SkillsBot  vs  LongCat-2.0 / CSDN
     → 绝不可合并（真正阻断 id=642 的复现路径）

  2. 阶跃星辰 AI 智能体手机 的两个标题变体
     → 必须识别为同一事件（不重复 INSERT）

  3. merge_topic_fields 字段一致性防线
     → 不同事件不得混合 title / summary / source

另含：actor_object_date 自动 UPDATE 已禁用验证
     （events_compatible 对 0.80 误匹配返回 False，宁可不合并）。

运行时：python -m pytest tests/test_systema_event_merge_regression.py -v
       或 python tests/test_systema_event_merge_regression.py
"""
import os
import sys
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from datetime import datetime
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate_topics as gt
import topic_dedup as td

# 基础 schema（dedup 列由 ensure_dedup_schema 在 save_topics 内 / setUp 中补齐）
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


def _topic(title, heat=80, track="track1", url="", source="", level="A",
           summary=None, angles=None, keywords=None, topic_reason="x",
           event_date="", event_structure=None):
    """构造一条 System A 选题（含可选 LLM event_structure）。"""
    return {
        "title": title,
        "heat_score": heat,
        "level": level,
        "track": track,
        "source_url": url,
        "source": source,
        "summary": summary if summary is not None else ("摘要 " + title) * 3,
        "angles": angles if angles is not None else [f"角度:{title}"],
        "keywords": keywords if keywords is not None else ["GEO", "AI"],
        "topic_reason": topic_reason,
        "event_date": event_date,
        "category": "市场热点" if track == "track1" else "行业选题",
        "event_structure": event_structure or {},
    }


class TestSystemAEventMergeRegression(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.db_path = tmp.name
        conn = sqlite3.connect(self.db_path)
        conn.execute(BASE_SCHEMA)
        # 提前补齐 dedup 列，便于直接 seed 带 event_* 的记录
        gt.ensure_dedup_schema(conn)
        conn.commit()
        conn.close()
        self.today = datetime(2026, 7, 9)
        self.fetched = "2026-07-09T00:00:00.000000"

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    # ── 辅助 ──
    def _insert_seed_with_event(self, title, source, source_url,
                                event_structure, summary="种子摘要",
                                heat=80, keywords=None, event_date="",
                                level="A", category="市场热点"):
        """插入一条带完整 event_* / event_key 的种子记录。"""
        ev = event_structure or {}
        topic_dict = {
            "title": title,
            "source": source,
            "source_url": source_url,
            "summary": summary,
            "keywords": keywords if keywords is not None else ["AI", "GEO"],
            "event_date": event_date,
            "published_at": event_date,
            "event_subject": ev.get("event_subject", ""),
            "event_object": ev.get("event_object", ""),
            "event_action": ev.get("event_action", ""),
            "event_delta": ev.get("event_delta", ""),
            "event_stage": ev.get("event_stage", ""),
            "canonical_title": ev.get("canonical_title", title),
        }
        event_key = td.build_event_key(topic_dict)
        fp = td.extract_event_fingerprint(topic_dict)
        conn = sqlite3.connect(self.db_path)
        cur = conn.execute(
            """INSERT INTO hot_topics
               (title, source, source_url, heat_score, level, category,
                summary, keywords, published_at, event_key,
                event_subject, event_object, event_action,
                event_delta, event_stage, canonical_title, supporting_sources)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (title, source, source_url, heat, level, category, summary,
             json.dumps(topic_dict["keywords"], ensure_ascii=False),
             event_date, event_key,
             fp["event_subject"] or ev.get("event_subject", ""),
             fp["event_object"] or ev.get("event_object", ""),
             fp["event_action"] or ev.get("event_action", ""),
             fp["event_delta"] or ev.get("event_delta", ""),
             fp["event_stage"] or ev.get("event_stage", ""),
             ev.get("canonical_title", title),
             "[]"),
        )
        conn.commit()
        seed_id = cur.lastrowid
        conn.close()
        return seed_id

    def _call_save_real(self, topics):
        """用真实 find_existing_event（不 mock），仅把 sqlite 连接重定向到临时库。"""
        real_connect = sqlite3.connect

        def _fake_connect(path, *a, **k):
            return real_connect(self.db_path, *a, **k)

        with mock.patch.object(gt.sqlite3, "connect", side_effect=_fake_connect), \
             mock.patch("builtins.print"):
            stats = gt.save_topics(topics, self.fetched, self.today,
                                   db_path=self.db_path)
        return stats

    def _get_row(self, topic_id):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM hot_topics WHERE id=?",
                           (topic_id,)).fetchone()
        conn.close()
        return dict(row) if row else None

    def _all_rows(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM hot_topics ORDER BY id").fetchall()]
        conn.close()
        return rows

    def _count_rows(self):
        conn = sqlite3.connect(self.db_path)
        n = conn.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        conn.close()
        return n

    # ════════════════════════════════════════════════════════════
    # 场景 1: Kimi K2.6/SkillsBot vs LongCat-2.0/CSDN → 不可合并
    #         （阻断 id=642 复现）
    # ════════════════════════════════════════════════════════════
    def test_kimi_vs_longcat_no_merge_id642_blocked(self):
        """同款 id=642 触发的「跨产品误合并」在修复后绝不发生。"""
        # 种子：一条正常的 Kimi 记录（事件指纹正确）
        kimi_ev = {
            "event_subject": "月之暗面",
            "event_object": "Kimi K2.6",
            "event_action": "update",
            "event_delta": "推理与 agentic coding 能力提升",
            "event_stage": "feature_update",
            "canonical_title": "月之暗面发布 Kimi K2.6 升级推理能力",
        }
        kimi_id = self._insert_seed_with_event(
            title="月之暗面发布 Kimi K2.6 升级推理能力",
            source="SkillsBot",
            source_url="https://skillsbot.example.com/kimi-k2-6",
            event_structure=kimi_ev,
            summary="月之暗面（Moonshot AI）发布 Kimi K2.6，重点提升长上下文推理与 agentic coding 能力。",
            keywords=["月之暗面", "Kimi", "推理"],
            event_date="2026-07-08",
        )

        # 入站：一条 LongCat 记录，含正确 event_structure（主体/对象明确不同）
        longcat_topic = _topic(
            title="MiniMax 开源 LongCat-2.0 多模态智能体 多项基准超越 GPT-5",
            heat=88,
            url="https://blog.csdn.net/minimax/longcat-2-0",
            source="CSDN",
            summary="MiniMax（稀宇科技）推出 LongCat-2.0 多模态智能体，具备端到端任务执行能力。",
            keywords=["MiniMax", "LongCat", "多模态"],
            event_date="2026-07-09",
            event_structure={
                "event_subject": "MiniMax",
                "event_object": "LongCat-2.0",
                "event_action": "launch",
                "event_delta": "多模态智能体端到端任务执行",
                "event_stage": "self_service_launch",
                "canonical_title": "MiniMax 开源 LongCat-2.0 多模态智能体",
            },
        )

        # (a) 真实 find_existing_event 不应把 LongCat 匹配到 Kimi 种子
        conn = sqlite3.connect(self.db_path)
        matched = td.find_existing_event(conn, {
            "title": longcat_topic["title"],
            "source_url": longcat_topic["source_url"],
            "event_subject": "MiniMax",
            "event_object": "LongCat-2.0",
            "event_action": "launch",
        })
        conn.close()
        self.assertIsNone(matched,
            "修复后 find_existing_event 不应将 LongCat 误匹配到 Kimi 种子"
            "（原 actor_object_date 0.80 路径已移除）")

        # (b) 即便强行用旧的 0.80 actor_object_date 匹配，guard 也必须拒绝混合
        kimi_row = self._get_row(kimi_id)
        guard_ok = td.events_compatible(
            kimi_row,
            {"event_subject": "MiniMax", "event_object": "LongCat-2.0",
             "event_action": "launch"},
            match_method="actor_object_date", confidence=0.80)
        self.assertFalse(guard_ok,
            "events_compatible 对 0.80 actor_object_date 跨产品匹配应返回 False")

        # (c) 真实 save_topics：两条独立记录，不混合
        stats = self._call_save_real([longcat_topic])
        inserted, merged, skipped, errors, filtered = stats
        self.assertEqual(merged, 0, "Kimi/LongCat 不应合并 (merged=0)")
        self.assertEqual(inserted, 1, "LongCat 应作为新记录插入 (inserted=1)")
        self.assertEqual(self._count_rows(), 2, "应有 2 条独立记录，无混合")

        # Kimi 种子保持原样（未被污染）
        kimi_after = self._get_row(kimi_id)
        self.assertEqual(kimi_after["title"], "月之暗面发布 Kimi K2.6 升级推理能力")
        self.assertEqual(kimi_after["source"], "SkillsBot")
        self.assertIn("Kimi K2.6", kimi_after["summary"])
        self.assertEqual(kimi_after["heat_score"], 80)

        # LongCat 新记录：标题/摘要/来源一致，无 Kimi 残留
        longcat_rows = [r for r in self._all_rows()
                        if r["source_url"] == longcat_topic["source_url"]]
        self.assertEqual(len(longcat_rows), 1, "应仅 1 条 LongCat 记录")
        lc = longcat_rows[0]
        self.assertIn("LongCat-2.0", lc["title"])
        self.assertEqual(lc["source"], "CSDN")
        self.assertIn("MiniMax", lc["summary"])
        self.assertNotIn("Kimi K2.6", lc["title"],
                         "id=642 坏例（LongCat 标题 + Kimi 摘要）未被复现")
        self.assertNotIn("Kimi K2.6", lc["summary"],
                         "id=642 坏例（LongCat 标题 + Kimi 摘要）未被复现")

    # ════════════════════════════════════════════════════════════
    # 场景 2: 阶跃星辰 AI 智能体手机 两标题变体 → 同一事件（不重复 INSERT）
    # ════════════════════════════════════════════════════════════
    def test_step_phone_variants_same_event_no_double_insert(self):
        """即使来源 URL 不同，同一事件的两个标题变体也应合并而非双插。"""
        step_ev = {
            "event_subject": "阶跃星辰",
            "event_object": "Step-Phone",
            "event_action": "launch",
            "event_delta": "端侧 AI 智能体手机",
            "event_stage": "self_service_launch",
            "canonical_title": "阶跃星辰发布 AI 智能体手机 Step-Phone",
        }
        # 种子：标题变体 A，URL_A
        seed_id = self._insert_seed_with_event(
            title="阶跃星辰发布 AI 智能体手机 Step-Phone 内置 Agent OS",
            source="36氪",
            source_url="https://36kr.example.com/step-phone-a",
            event_structure=step_ev,
            summary="阶跃星辰推出 AI 智能体手机 Step-Phone，内置 Agent OS 可端侧执行任务。",
            keywords=["阶跃星辰", "Step-Phone", "AI手机"],
            event_date="2026-07-07",
        )

        # 入站：标题变体 B，URL_B（不同 URL，验证真正的同事件识别而非 URL 去重）
        variant_b = _topic(
            title="阶跃星辰 AI 智能体手机 Step-Phone 正式开售 主打端侧 Agent",
            heat=84,
            url="https://ithome.example.com/step-phone-b",
            source="IT之家",
            summary="阶跃星辰 Step-Phone 正式开售，主打端侧 AI Agent 与多模态交互。",
            keywords=["阶跃星辰", "Step-Phone", "AI手机", "Agent"],
            event_date="2026-07-08",
            event_structure=step_ev,  # 同一事件指纹
        )

        stats = self._call_save_real([variant_b])
        inserted, merged, skipped, errors, filtered = stats

        # 应合并（或至少不双插）。优先期望 merged=1。
        self.assertEqual(inserted, 0, "同事件变体不应再 INSERT (inserted=0)")
        self.assertEqual(merged, 1, "同事件两变体应通过 event_key 合并 (merged=1)")
        self.assertEqual(self._count_rows(), 1,
                         "总记录应为 1（合并，非双插），不重复 INSERT")

        row = self._get_row(seed_id)
        self.assertEqual(row["event_subject"], "阶跃星辰")
        self.assertEqual(row["event_object"], "Step-Phone")
        self.assertEqual(row["event_action"], "launch")
        # heat 取更高（84 > 80）
        self.assertEqual(row["heat_score"], 84)
        # supporting_sources 应包含两个 URL
        sup = json.loads(row["supporting_sources"] or "[]")
        self.assertIn("https://36kr.example.com/step-phone-a", sup)
        self.assertIn("https://ithome.example.com/step-phone-b", sup)

    # ════════════════════════════════════════════════════════════
    # 场景 3: merge_topic_fields 字段一致性防线
    #         （不同事件不得混合 title / summary / source）
    # ════════════════════════════════════════════════════════════
    def test_merge_fields_guard_no_mixed_event(self):
        """不同事件：merge_topic_fields 仅追加来源，绝不混合身份字段。"""
        # existing = Kimi 记录
        kimi_row = {
            "id": 642,
            "title": "月之暗面发布 Kimi K2.6 升级推理能力",
            "source": "SkillsBot",
            "source_url": "https://skillsbot.example.com/kimi-k2-6",
            "summary": "Kimi K2.6 提升长上下文推理与 agentic coding。",
            "heat_score": 80,
            "level": "A",
            "keywords": json.dumps(["月之暗面", "Kimi"]),
            "supporting_sources": "[]",
            "event_subject": "月之暗面",
            "event_object": "Kimi K2.6",
            "event_action": "update",
            "event_delta": "推理提升",
            "event_stage": "feature_update",
            "canonical_title": "月之暗面发布 Kimi K2.6",
        }
        # incoming = LongCat，显式 event_structure（与 Kimi 冲突）
        longcat_incoming = {
            "title": "MiniMax 开源 LongCat-2.0 多模态智能体 超越 GPT-5",
            "source": "CSDN",
            "source_url": "https://blog.csdn.net/minimax/longcat-2-0",
            "summary": "MiniMax 推出 LongCat-2.0 多模态智能体。",
            "heat_score": 88,
            "level": "A",
            "keywords": ["MiniMax", "LongCat"],
            "event_subject": "MiniMax",
            "event_object": "LongCat-2.0",
            "event_action": "launch",
            "event_delta": "多模态智能体",
            "event_stage": "self_service_launch",
            "canonical_title": "MiniMax 开源 LongCat-2.0",
        }

        # 即便传入旧 0.80 actor_object_date 匹配，guard 必须返回安全记录
        safe = td.merge_topic_fields(kimi_row, longcat_incoming,
                                     match_method="actor_object_date",
                                     confidence=0.80)

        # 身份字段全部保留为 existing（Kimi），无任何 LongCat 字段混入
        self.assertEqual(safe["title"], kimi_row["title"],
                         "不同事件合并不得改写 title（应保持 Kimi 标题）")
        self.assertEqual(safe["summary"], kimi_row["summary"],
                         "不同事件合并不得改写 summary（应保持 Kimi 摘要）")
        self.assertEqual(safe["source"], kimi_row["source"],
                         "不同事件合并不得改写 source（应保持 SkillsBot）")
        self.assertEqual(safe["event_subject"], "月之暗面",
                         "event_subject 不得被 LongCat 覆盖")
        self.assertEqual(safe["event_object"], "Kimi K2.6")
        self.assertNotIn("LongCat", safe["title"], "不得出现混合标题")
        # supporting_sources 应追加 LongCat 的 URL（允许，仅链接聚合）
        sup = json.loads(safe.get("supporting_sources") or "[]")
        self.assertIn("https://blog.csdn.net/minimax/longcat-2-0", sup)

    def test_merge_fields_same_event_allows_consistent_merge(self):
        """同事件两记录合并：字段应一致（同一事件，mix 安全）。"""
        existing = {
            "id": 10,
            "title": "阶跃星辰发布 AI 智能体手机 Step-Phone 内置 Agent OS",
            "source": "36氪",
            "source_url": "https://36kr.example.com/step-phone-a",
            "summary": "阶跃星辰推出 AI 智能体手机 Step-Phone，内置 Agent OS。",
            "heat_score": 80,
            "level": "A",
            "keywords": json.dumps(["阶跃星辰", "Step-Phone"]),
            "supporting_sources": "[]",
            "event_subject": "阶跃星辰",
            "event_object": "Step-Phone",
            "event_action": "launch",
            "event_delta": "端侧 AI 手机",
            "event_stage": "self_service_launch",
            "canonical_title": "阶跃星辰发布 AI 智能体手机 Step-Phone",
        }
        incoming = {
            "title": "阶跃星辰 AI 智能体手机 Step-Phone 正式开售 主打端侧 Agent",
            "source": "IT之家",
            "source_url": "https://ithome.example.com/step-phone-b",
            "summary": "阶跃星辰 Step-Phone 正式开售，主打端侧 AI Agent。",
            "heat_score": 84,
            "level": "A",
            "keywords": ["阶跃星辰", "Step-Phone", "Agent"],
            "event_subject": "阶跃星辰",
            "event_object": "Step-Phone",
            "event_action": "launch",
            "event_delta": "端侧 AI 手机",
            "event_stage": "self_service_launch",
            "canonical_title": "阶跃星辰发布 AI 智能体手机 Step-Phone",
        }
        merged = td.merge_topic_fields(existing, incoming,
                                      match_method="event_key_exact",
                                      confidence=0.95)
        # 同事件：event 指纹一致
        self.assertEqual(merged["event_subject"], "阶跃星辰")
        self.assertEqual(merged["event_object"], "Step-Phone")
        self.assertEqual(merged["event_action"], "launch")
        # heat 取更高
        self.assertEqual(merged["heat_score"], 84)
        # 摘要来自其中一条（不得跨事件拼装）
        self.assertTrue(
            merged["summary"] in (existing["summary"], incoming["summary"]),
            "同事件合并的 summary 应来自单一来源记录")

    # ════════════════════════════════════════════════════════════
    # P1 缺口确认（真实样本，红色测试）：阶跃星辰 AI 手机
    #   launch（阶跃星辰） vs partnership（阶跃星辰、中兴通讯）
    #   同一 object=AI智能体手机，应进入同事件合并或人工复核，
    #   不应直接双 INSERT。当前 should_merge_topics 因 subject/action
    #   差异直接判为不同事件 → 双插。本测试断言「不应双 INSERT」，
    #   故在 P1 修复前会失败，作为缺口的红色信号。
    # ════════════════════════════════════════════════════════════
    def test_step_phone_launch_vs_partnership_no_double_insert_p1_gap(self):
        t_launch = _topic(
            title="阶跃星辰即将发布AI智能体手机，GEO服务商需关注终端新入口",
            heat=80, url="https://sohu.example.com/step-phone-launch",
            source="搜狐网",
            summary="阶跃星辰将发布搭载自研大模型与智能体系统的AI终端手机。",
            keywords=["阶跃星辰", "AI智能体手机"],
            event_date="2026-07-09",
            event_structure={
                "event_subject": "阶跃星辰",
                "event_object": "AI智能体手机",
                "event_action": "launch",
                "event_delta": "将发布AI终端手机",
                "event_stage": "initial_test",
                "canonical_title": "阶跃星辰将发布AI智能体手机",
            },
        )
        t_partner = _topic(
            title="阶跃星辰×中兴将发布AI智能体手机：AI Agent终端化加速",
            heat=82, url="https://sohu.example.com/step-phone-zte",
            source="搜狐网",
            summary="阶跃星辰与中兴联合发布全球首款AI智能体手机。",
            keywords=["阶跃星辰", "中兴", "AI智能体手机"],
            event_date="2026-07-09",
            event_structure={
                "event_subject": "阶跃星辰、中兴通讯",
                "event_object": "AI智能体手机",
                "event_action": "partnership",
                "event_delta": "联合发布AI智能体手机",
                "event_stage": "self_service_launch",
                "canonical_title": "阶跃星辰与中兴将联合发布AI智能体手机",
            },
        )
        stats = self._call_save_real([t_launch, t_partner])
        # 同一 object=AI智能体手机 的阶跃星辰落地行数
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM hot_topics WHERE event_object='AI智能体手机'").fetchall()]
        conn.close()
        # P1 期望：不应出现 2 条独立 INSERT（应合并或流入人工复核）
        self.assertLess(
            len(rows), 2,
            "阶跃星辰 AI手机(launch) 与 阶跃星辰×中兴(partnership) 不应直接双 INSERT；"
            "当前因 subject(阶跃星辰 vs 阶跃星辰、中兴通讯) 与 action(launch vs "
            "partnership) 差异被 should_merge_topics 判为不同事件（P1 缺口，待修）")


    # ════════════════════════════════════════════════════════════
    # P1 真实样本回归（来自 2026-07-10 评估留档 final_topics）
    # ════════════════════════════════════════════════════════════
    def _load_real(self, idx):
        path = ROOT / "data" / "eval_result_system_a_2026-07-10_morning.json"
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return dict(d["final_topics"][idx - 1])

    def _seed_real(self, idx):
        t = self._load_real(idx)
        ev = t.get("event_structure") or {}
        return self._insert_seed_with_event(
            title=t["title"], source=t.get("source", ""),
            source_url=t.get("source_url", ""), event_structure=ev,
            summary=t.get("summary", ""), keywords=t.get("keywords"),
            event_date=(t.get("published_at") or t.get("event_date") or ""),
            heat=int(t.get("heat_score", 80)),
            category=t.get("category", "市场热点"))

    def test_deduplicate_deepseek_chip_real_sample(self):
        """DeepSeek 自研AI芯片 三变体（policy_update/partnership/financing）
        是同一新闻，同批应合并为 1，且身份纯净（不混合）。

        P1.1 代表记录模型：event_object 取代表变体（idx16 热度最高/摘要最完整）
        的原始值，可能是 'AI Chip' 或 'AI芯片'，但必须是某一真实变体的原始值，
        绝不跨变体拼装、绝不写入规范化比较值。
        """
        dd, log = td.deduplicate_topics(
            [self._load_real(i) for i in (16, 26, 39)])
        self.assertEqual(len(dd), 1, "DeepSeek 芯片三变体应合并为 1")
        titles = {t["title"] for t in dd}
        originals = [self._load_real(i)["title"] for i in (16, 26, 39)]
        self.assertTrue(any(o in titles for o in originals),
                        "合并后标题应来自原始变体之一")
        self.assertIn(dd[0].get("event_object"), {"AI Chip", "AI芯片"},
                      "合并后 event_object 必须是某一真实变体的原始值（不混合）")

    def test_deduplicate_alipay_launch_merges_partnership_separate_real(self):
        """支付宝 AI开放平台：#30/#32(launch) 合并；#43(纯合作) 不并入。"""
        dd, log = td.deduplicate_topics(
            [self._load_real(i) for i in (30, 32, 43)])
        self.assertEqual(len(dd), 2, "支付宝应为 2 行（发布合并，纯合作分离）")
        titles = " ".join(t["title"] for t in dd)
        self.assertIn("首批接入", titles, "#43 纯合作应保持独立")
        self.assertIn("AI开放平台", titles)

    def test_deduplicate_keling_funding_merges_rumor_valuation_separate_real(self):
        """可灵：#14/#31(融资) 合并；#41(上市传闻)/#49(估值) 分离。"""
        dd, log = td.deduplicate_topics(
            [self._load_real(i) for i in (14, 31, 41, 49)])
        self.assertEqual(len(dd), 3, "可灵应为 3 行（融资合并，传闻/估值分离）")
        titles = " ".join(t["title"] for t in dd)
        self.assertIn("上市传闻", titles, "#41 上市传闻应独立")
        self.assertIn("估值千亿", titles, "#49 估值应独立")

    def test_real_samples_cross_batch_save_topics(self):
        """跨批/跨运行路径：先 seed #2，再 save #24 → 应合并（merged=1）。"""
        seed_id = self._seed_real(2)
        stats = self._call_save_real([self._load_real(24)])
        inserted, merged, skipped, errors, filtered = stats
        self.assertEqual(inserted, 0, "跨批不应再 INSERT")
        self.assertEqual(merged, 1, "跨批 #2/#24 应合并")
        self.assertEqual(self._count_rows(), 1)
        row = self._get_row(seed_id)
        self.assertIn("阶跃星辰", row["event_subject"])
        self.assertEqual(row["event_object"], "AI智能体手机")

    def test_deepseek_cross_batch_save_topics(self):
        """跨批：seed #16，save #26 → 合并（merged=1）。"""
        self._seed_real(16)
        stats = self._call_save_real([self._load_real(26)])
        inserted, merged, skipped, errors, filtered = stats
        self.assertEqual(merged, 1, "DeepSeek #16/#26 跨批应合并")

    # ════════════════════════════════════════════════════════════
    # P1 反例（不应合并）
    # ════════════════════════════════════════════════════════════
    def test_counterexample_launch_then_weeks_later_cooperation_no_merge(self):
        """同产品发布数周后的纯合作（无发布语义）→ 不合并（同批 + 跨批）。"""
        launch = _topic(
            title="阶跃星辰发布AI智能体手机 Step-Phone",
            heat=85, url="https://ex.com/step-launch", source="36氪",
            summary="阶跃星辰推出 AI 智能体手机。",
            keywords=["阶跃星辰", "Step-Phone", "AI手机"],
            event_date="2026-07-09",
            event_structure={"event_subject": "阶跃星辰",
                             "event_object": "AI智能体手机",
                             "event_action": "launch",
                             "event_delta": "发布AI智能体手机",
                             "event_stage": "self_service_launch",
                             "canonical_title": "阶跃星辰发布AI智能体手机"})
        coop = _topic(
            title="阶跃星辰×中兴达成AI智能体手机渠道合作",
            heat=76, url="https://ex.com/step-coop", source="搜狐网",
            summary="阶跃星辰与中兴达成渠道合作，销售AI手机。",
            keywords=["阶跃星辰", "中兴", "AI手机", "合作"],
            event_date="2026-07-30",  # 数周后，超 3 天窗口
            event_structure={"event_subject": "阶跃星辰、中兴通讯",
                             "event_object": "AI智能体手机",
                             "event_action": "partnership",
                             "event_delta": "达成渠道合作销售AI手机",
                             "event_stage": "partnership",
                             "canonical_title": "阶跃星辰与中兴达成AI手机渠道合作"})
        dd, log = td.deduplicate_topics([launch, coop])
        self.assertEqual(len(dd), 2, "发布数周后的纯合作不应合并（同批）")
        # 跨批：seed launch，save coop
        self._insert_seed_with_event(
            title=launch["title"], source=launch["source"],
            source_url=launch["source_url"], event_structure=launch["event_structure"],
            summary=launch["summary"], keywords=launch["keywords"],
            event_date=launch["event_date"])
        stats = self._call_save_real([coop])
        inserted, merged, skipped, errors, filtered = stats
        self.assertEqual(merged, 0, "跨批：发布后数周纯合作不应合并")
        self.assertEqual(inserted, 1, "纯合作应作为新记录插入")

    def test_counterexample_same_subject_different_model_no_merge(self):
        """同主体不同型号/产品 → 不合并（保守归一化不泛化型号）。"""
        m1 = _topic(
            title="阶跃星辰发布 Step-Phone 智能体手机",
            heat=85, url="https://ex.com/step1", source="36氪",
            summary="阶跃星辰推出 Step-Phone。",
            keywords=["阶跃星辰", "Step-Phone"],
            event_date="2026-07-09",
            event_structure={"event_subject": "阶跃星辰",
                             "event_object": "Step-Phone",
                             "event_action": "launch",
                             "event_delta": "发布Step-Phone",
                             "event_stage": "self_service_launch",
                             "canonical_title": "阶跃星辰发布Step-Phone"})
        m2 = _topic(
            title="阶跃星辰发布 Step-Phone Pro 旗舰智能体手机",
            heat=84, url="https://ex.com/step2", source="IT之家",
            summary="阶跃星辰推出 Step-Phone Pro。",
            keywords=["阶跃星辰", "Step-Phone Pro"],
            event_date="2026-07-10",
            event_structure={"event_subject": "阶跃星辰",
                             "event_object": "Step-Phone Pro",
                             "event_action": "launch",
                             "event_delta": "发布Step-Phone Pro",
                             "event_stage": "self_service_launch",
                             "canonical_title": "阶跃星辰发布Step-Phone Pro"})
        dd, log = td.deduplicate_topics([m1, m2])
        self.assertEqual(len(dd), 2, "同主体不同型号不应合并")

    def test_counterexample_kimi_longcat_same_batch_no_merge(self):
        """P0 延续：Kimi / LongCat 同批也不合并（绝不混合）。"""
        kimi = _topic(
            title="月之暗面发布 Kimi K2.6",
            heat=85, url="https://ex.com/kimi", source="SkillsBot",
            summary="月之暗面发布 Kimi K2.6。",
            keywords=["月之暗面", "Kimi"],
            event_date="2026-07-08",
            event_structure={"event_subject": "月之暗面",
                             "event_object": "Kimi K2.6",
                             "event_action": "update",
                             "event_delta": "Kimi 升级",
                             "event_stage": "feature_update",
                             "canonical_title": "月之暗面发布Kimi K2.6"})
        longcat = _topic(
            title="MiniMax 开源 LongCat-2.0 多模态智能体",
            heat=88, url="https://ex.com/longcat", source="CSDN",
            summary="MiniMax 推出 LongCat-2.0。",
            keywords=["MiniMax", "LongCat"],
            event_date="2026-07-09",
            event_structure={"event_subject": "MiniMax",
                             "event_object": "LongCat-2.0",
                             "event_action": "launch",
                             "event_delta": "LongCat 多模态",
                             "event_stage": "self_service_launch",
                             "canonical_title": "MiniMax 开源LongCat-2.0"})
        dd, log = td.deduplicate_topics([kimi, longcat])
        self.assertEqual(len(dd), 2, "Kimi/LongCat 绝不可合并")

    def test_counterexample_same_url_exact_still_merges(self):
        """同 URL 精确匹配仍可正常合并（不被 P1 规范化破坏）。"""
        u = "https://ex.com/same-url-article"
        a = _topic(title="支付宝 AI 开放平台上线", heat=82, url=u, source="QQ新闻",
                   summary="支付宝 AI 开放平台上线。",
                   keywords=["支付宝", "AI开放平台"],
                   event_date="2026-07-07",
                   event_structure={"event_subject": "支付宝",
                                    "event_object": "AI开放平台",
                                    "event_action": "launch",
                                    "event_delta": "上线AI开放平台",
                                    "event_stage": "self_service_launch",
                                    "canonical_title": "支付宝AI开放平台上线"})
        b = _topic(title="支付宝AI开放平台正式上线 多端分发", heat=82, url=u,
                   source="腾讯新闻", summary="支付宝 AI 开放平台正式上线。",
                   keywords=["支付宝", "AI开放平台", "多端分发"],
                   event_date="2026-07-07",
                   event_structure={"event_subject": "支付宝",
                                    "event_object": "AI开放平台",
                                    "event_action": "launch",
                                    "event_delta": "上线AI开放平台多端分发",
                                    "event_stage": "self_service_launch",
                                    "canonical_title": "支付宝AI开放平台上线多端分发"})
        # find_existing_event 必须返回 source_url_exact
        conn = sqlite3.connect(self.db_path)
        self._insert_seed_with_event(
            title=a["title"], source=a["source"], source_url=u,
            event_structure=a["event_structure"], summary=a["summary"],
            keywords=a["keywords"], event_date=a["event_date"])
        matched = td.find_existing_event(conn, {
            "title": b["title"], "source_url": u,
            "event_subject": "支付宝", "event_object": "AI开放平台",
            "event_action": "launch"})
        conn.close()
        self.assertIsNotNone(matched, "同 URL 应命中")
        self.assertEqual(matched["_match_method"], "source_url_exact")
        # save_topics：第二条同 URL → 合并（merged=1，不双插）
        stats = self._call_save_real([b])
        inserted, merged, skipped, errors, filtered = stats
        self.assertEqual(merged, 1, "同 URL 第二条应通过 source_url_exact 合并")
        self.assertEqual(inserted, 0)
        self.assertEqual(self._count_rows(), 1)


    # ════════════════════════════════════════════════════════════
    # P1.1 #2: 动作互斥绕过修复（红测）
    #   同主体「支付宝」、同客体「AI开放平台」、同日；标题相似度 >= 0.65；
    #   existing action=launch，incoming action=financing。
    #   events_compatible / find_existing_event 的 title_similarity 路径必须拒绝
    #   UPDATE，最终为两条独立记录（merged=0）。
    # ════════════════════════════════════════════════════════════
    def test_title_similarity_rejects_action_incompatible(self):
        seed_title = "支付宝AI开放平台今日上线获众多企业接入"
        inc_title = "支付宝AI开放平台今日融资获众多企业接入"
        seed_ev = {
            "event_subject": "支付宝",
            "event_object": "AI开放平台",
            "event_action": "launch",
            "event_delta": "上线AI开放平台",
            "event_stage": "self_service_launch",
            "canonical_title": "支付宝AI开放平台今日上线",
        }
        inc_ev = {
            "event_subject": "支付宝",
            "event_object": "AI开放平台",
            "event_action": "financing",
            "event_delta": "完成AI开放平台融资",
            "event_stage": "financing",
            "canonical_title": "支付宝AI开放平台今日融资",
        }
        self._insert_seed_with_event(
            title=seed_title, source="腾讯新闻",
            source_url="https://news.example.com/alipay-launch",
            event_structure=seed_ev,
            summary="支付宝 AI 开放平台今日正式上线，获众多企业接入。",
            keywords=["支付宝", "AI开放平台"], event_date="2026-07-09")
        incoming = _topic(
            title=inc_title, heat=86,
            url="https://news.example.com/alipay-financing", source="36氪",
            summary="支付宝 AI 开放平台今日完成新一轮融资。",
            keywords=["支付宝", "AI开放平台", "融资"], event_date="2026-07-09",
            event_structure=inc_ev)

        # 0) 标题相似度确实 >= 0.65（证明会触发 title_similarity 分支）
        sim = td.title_similarity(seed_title, inc_title)
        self.assertGreaterEqual(
            sim, 0.65,
            "标题相似度应 >= 0.65 以触发 find_existing_event 的 title_similarity 分支")

        # 1) events_compatible 对非 source_url_exact 的动作互斥路径必须拒绝
        #    （生产路径中 incoming 已被 _flatten_event 提升 event_* 到顶层，这里同样处理）
        seed_row = self._all_rows()[0]
        incoming_flat = td._flatten_event(incoming)
        compat = td.events_compatible(seed_row, incoming_flat, "title_similarity", 0.70)
        self.assertFalse(
            compat, "launch vs financing 经 title_similarity 必须被 events_compatible 拒绝")

        # 2) find_existing_event 即便走 title_similarity 也必须拒绝 UPDATE（返回 None）
        conn = sqlite3.connect(self.db_path)
        matched = td.find_existing_event(conn, {
            "title": inc_title,
            "source_url": incoming["source_url"],
            "event_subject": "支付宝",
            "event_object": "AI开放平台",
            "event_action": "financing",
        })
        conn.close()
        self.assertIsNone(
            matched, "find_existing_event 不应在动作互斥时返回可合并匹配（已拒绝 UPDATE）")

        # 3) 入库后应为两条独立记录（merged=0）
        stats = self._call_save_real([incoming])
        inserted, merged, skipped, errors, filtered = stats
        self.assertEqual(merged, 0, "launch vs financing 不应合并 (merged=0)")
        self.assertEqual(inserted, 1, "融资方应作为新记录插入 (inserted=1)")
        self.assertEqual(self._count_rows(), 2, "应有 2 条独立记录，不混合")

    # ════════════════════════════════════════════════════════════
    # P1.1 #3: 生产路径（merge_results -> deduplicate_topics -> select_final）
    #   最终 final_topics 本身不再同时包含 阶跃星辰 / DeepSeek / 支付宝 / 可灵
    #   的已确认重复变体（规范化可合并的两条不得共存）。
    # ════════════════════════════════════════════════════════════
    def test_pipeline_final_no_confirmed_duplicate_variants(self):
        path = ROOT / "data" / "eval_result_system_a_2026-07-10_morning.json"
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        final_topics = [dict(t) for t in data["final_topics"]]

        # 复刻生产路径（与 run_pipeline_core 一致）
        base = gt.merge_results(final_topics)
        deduped, _log = td.deduplicate_topics(base)
        final = gt.select_final(deduped)

        clusters = {
            "阶跃星辰": "阶跃星辰",
            "DeepSeek": "DeepSeek",
            "支付宝": "支付宝",
            "可灵": "可灵",
        }
        for name, kw in clusters.items():
            group = [t for t in final if kw in (t.get("title") or "")]
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    ok, reason, _ = td.normalized_events_mergeable(
                        td._flatten_event(group[i]), td._flatten_event(group[j]))
                    self.assertFalse(
                        ok,
                        f"{name} 集群在最终选题中仍存在已确认重复变体: "
                        f"{group[i].get('title', '')!r} vs "
                        f"{group[j].get('title', '')!r} ({reason})")


    # ════════════════════════════════════════════════════════════
    # P1.2 #1: 可灵跨保存层误合并修复（真实样本集成测试）
    #   save_topics([#14,#31,#41,#49]) → 3 行：融资(合并)、上市传闻、估值。
    #   修复前：#41 经 event_key_exact(conf=0.95) 误并进融资记录（3→2）。
    # ════════════════════════════════════════════════════════════
    def test_keling_cross_batch_no_false_merge_real(self):
        """可灵 #14/#31(融资) 合并；#41(上市传闻)/#49(估值) 不被 event_key_exact 误并。"""
        topics = [self._load_real(i) for i in (14, 31, 41, 49)]
        stats = self._call_save_real(topics)
        inserted, merged, skipped, errors, filtered = stats
        rows = self._all_rows()
        self.assertEqual(len(rows), 3,
                         "可灵 4 条应为 3 行（融资合并，传闻/估值独立）")
        self.assertTrue(any("上市传闻" in r["title"] for r in rows),
                        "#41 上市传闻必须独立存在")
        self.assertTrue(any("估值千亿" in r["title"] for r in rows),
                        "#49 估值必须独立存在")
        self.assertTrue(any("融资" in r["title"] for r in rows),
                        "融资记录必须存在")
        # DB merged=0（#14/#31 合并发生在内存层 deduplicate_topics，不经 DB UPDATE）
        self.assertEqual(merged, 0,
                         "不应有跨批 DB UPDATE 误并（merged 应为 0）")
        self.assertEqual(inserted, 3,
                         "3 条独立记录均应 INSERT")

    # ════════════════════════════════════════════════════════════
    # P1.2 #2: 代表记录 SQL 落地（incoming 为代表 → UPDATE 身份字段全部来自 incoming）
    # ════════════════════════════════════════════════════════════
    def test_representative_sql_landing_incoming_is_rep(self):
        """incoming 成为代表记录时，UPDATE 落库的 title/summary/source/source_url/
        event_*/event_key 全部来自 incoming（代表记录），且 supporting_sources 保留双方 URL。"""
        existing_ev = {
            "event_subject": "阶跃星辰", "event_object": "Step-Phone",
            "event_action": "launch", "event_delta": "端侧AI手机",
            "event_stage": "self_service_launch",
            "canonical_title": "阶跃星辰发布Step-Phone",
        }
        self._insert_seed_with_event(
            title="阶跃星辰Step-Phone发布",
            source="36氪", source_url="https://ex.com/rep-existing",
            event_structure=existing_ev,
            summary="短摘要",  # < 50 chars → 低代表性
            keywords=["阶跃星辰", "Step-Phone"],
            event_date="2026-07-09", heat=70)
        incoming = _topic(
            title="阶跃星辰发布AI智能体手机Step-Phone正式开售主打端侧Agent能力",
            heat=90, url="https://ex.com/rep-incoming", source="IT之家",
            summary="阶跃星辰推出AI智能体手机Step-Phone，正式开售，主打端侧Agent能力与多模态交互。",
            keywords=["阶跃星辰", "Step-Phone", "Agent"],
            event_date="2026-07-09",
            event_structure={
                "event_subject": "阶跃星辰", "event_object": "Step-Phone",
                "event_action": "launch", "event_delta": "正式开售端侧AI手机",
                "event_stage": "self_service_launch",
                "canonical_title": "阶跃星辰Step-Phone正式开售",
            })
        stats = self._call_save_real([incoming])
        inserted, merged, skipped, errors, filtered = stats
        self.assertEqual(merged, 1, "应通过 event_key_exact 合并")
        self.assertEqual(inserted, 0)
        rows = self._all_rows()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        # 身份字段全部来自 incoming（代表记录）
        self.assertEqual(row["title"], incoming["title"])
        self.assertEqual(row["summary"], incoming["summary"])
        self.assertEqual(row["source"], "IT之家")
        self.assertEqual(row["source_url"], "https://ex.com/rep-incoming")
        self.assertEqual(row["event_subject"], "阶跃星辰")
        self.assertEqual(row["event_object"], "Step-Phone")
        self.assertEqual(row["event_action"], "launch")
        self.assertEqual(row["canonical_title"], "阶跃星辰Step-Phone正式开售")
        # event_key 从代表记录重新计算
        inc_flat = td._flatten_event(incoming)
        expected_ek = td.build_event_key(inc_flat)
        self.assertEqual(row["event_key"], expected_ek,
                         "event_key 必须从代表记录重新计算")
        # heat 取更高
        self.assertEqual(row["heat_score"], 90)
        # supporting_sources 包含 existing 的旧 URL
        sup = json.loads(row["supporting_sources"] or "[]")
        self.assertIn("https://ex.com/rep-existing", sup)
        self.assertIn("https://ex.com/rep-incoming", sup)

    def test_representative_sql_landing_existing_is_rep(self):
        """existing 成为代表记录时，UPDATE 落库后身份字段全部保持 existing
        （incoming 仅为补充来源，身份不被覆写）。"""
        existing_ev = {
            "event_subject": "阶跃星辰", "event_object": "Step-Phone",
            "event_action": "launch", "event_delta": "端侧AI手机正式开售",
            "event_stage": "self_service_launch",
            "canonical_title": "阶跃星辰发布AI智能体手机Step-Phone",
        }
        # existing: 高代表性（长摘要、高热度、长标题）
        self._insert_seed_with_event(
            title="阶跃星辰发布AI智能体手机Step-Phone内置Agent OS端侧执行任务",
            source="36氪", source_url="https://ex.com/rep-existing-strong",
            event_structure=existing_ev,
            summary="阶跃星辰推出AI智能体手机Step-Phone，内置Agent OS可端侧执行任务，正式开售。",
            keywords=["阶跃星辰", "Step-Phone", "AI手机"],
            event_date="2026-07-09", heat=90)
        # incoming: 低代表性（短摘要、低热度）
        incoming = _topic(
            title="阶跃星辰Step-Phone开售",
            heat=72, url="https://ex.com/rep-incoming-weak", source="IT之家",
            summary="短摘要",
            keywords=["阶跃星辰", "Step-Phone"],
            event_date="2026-07-09",
            event_structure={
                "event_subject": "阶跃星辰", "event_object": "Step-Phone",
                "event_action": "launch", "event_delta": "开售",
                "event_stage": "self_service_launch",
                "canonical_title": "阶跃星辰Step-Phone开售",
            })
        stats = self._call_save_real([incoming])
        inserted, merged, skipped, errors, filtered = stats
        self.assertEqual(merged, 1, "应合并")
        self.assertEqual(inserted, 0)
        rows = self._all_rows()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        # 身份字段全部保持 existing（代表记录）
        self.assertIn("Agent OS", row["title"],
                      "title 应保持 existing（代表记录）")
        self.assertEqual(row["source"], "36氪")
        self.assertEqual(row["source_url"], "https://ex.com/rep-existing-strong")
        self.assertEqual(row["event_delta"], "端侧AI手机正式开售")
        self.assertEqual(row["canonical_title"],
                         "阶跃星辰发布AI智能体手机Step-Phone")
        # event_key 保持 existing（代表记录的 event_key）
        self.assertEqual(row["event_key"],
                         td.build_event_key(td._flatten_event({
                             "event_subject": "阶跃星辰",
                             "event_object": "Step-Phone",
                             "event_action": "launch",
                             "event_delta": "端侧AI手机正式开售",
                             "event_date": "2026-07-09"})))
        # heat 取更高
        self.assertEqual(row["heat_score"], 90)
        # supporting_sources 包含 incoming 的 URL
        sup = json.loads(row["supporting_sources"] or "[]")
        self.assertIn("https://ex.com/rep-incoming-weak", sup)

    # ════════════════════════════════════════════════════════════
    # P1.2 #3: 收紧 _has_explicit_event（主体+客体+动作三者均明确）
    # ════════════════════════════════════════════════════════════
    def test_has_explicit_event_requires_all_three(self):
        """部分缺失 event_structure（有 subject+object 但无 action）→
        _has_explicit_event 返回 False，normalized_events_mergeable 不自动归并。"""
        full = _topic(
            title="阶跃星辰发布Step-Phone",
            heat=85, url="https://ex.com/full", source="36氪",
            summary="阶跃星辰发布Step-Phone。",
            keywords=["阶跃星辰", "Step-Phone"],
            event_date="2026-07-09",
            event_structure={"event_subject": "阶跃星辰",
                             "event_object": "Step-Phone",
                             "event_action": "launch",
                             "event_delta": "发布",
                             "event_stage": "self_service_launch",
                             "canonical_title": "阶跃星辰发布Step-Phone"})
        partial = _topic(
            title="阶跃星辰Step-Phone正式开售",
            heat=84, url="https://ex.com/partial", source="IT之家",
            summary="阶跃星辰Step-Phone开售。",
            keywords=["阶跃星辰", "Step-Phone"],
            event_date="2026-07-09",
            event_structure={"event_subject": "阶跃星辰",
                             "event_object": "Step-Phone",
                             # 缺 event_action
                             "event_delta": "开售",
                             "event_stage": "self_service_launch",
                             "canonical_title": "阶跃星辰Step-Phone开售"})
        # _has_explicit_event: full=True (三者齐全), partial=False (缺 action)
        self.assertTrue(td._has_explicit_event(td._flatten_event(full)))
        self.assertFalse(td._has_explicit_event(td._flatten_event(partial)))
        # normalized_events_mergeable 返回 False（双方缺乏显式 event_*）
        ok, reason, _ = td.normalized_events_mergeable(
            td._flatten_event(full), td._flatten_event(partial))
        self.assertFalse(ok, "部分缺失 event_* 不应自动归并")
        self.assertIn("缺乏显式", reason)
        # 同批不合并
        dd, _ = td.deduplicate_topics([full, partial])
        self.assertEqual(len(dd), 2, "部分缺失 event_* 不应同批合并")


if __name__ == "__main__":
    unittest.main(verbosity=2)
