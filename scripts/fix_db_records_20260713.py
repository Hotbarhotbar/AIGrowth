#!/usr/bin/env python3
"""
数据库修复脚本 (2026-07-13)
- 删除 3 条旧闻伪装 (781, 782, 793)
- 处理 13 条不完整记录 (842-856)
- 单事务执行，异常回滚
"""

import sqlite3, json, sys, os
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "1content-ops-system", "data", "content_ops.db")

def main():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row

    print("=" * 60)
    print("数据库修复脚本 (2026-07-13)")
    print(f"数据库: {DB_PATH}")
    print(f"开始时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    # ── 修改前计数 ──
    before_count = db.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
    before_max_id = db.execute("SELECT MAX(id) FROM hot_topics").fetchone()[0]
    print(f"\n修改前: COUNT(*)={before_count}, MAX(id)={before_max_id}")

    try:
        # ═══════════════════════════════════════════════
        # Part A: 删除 3 条旧闻伪装
        # ═══════════════════════════════════════════════
        old_news_deletes = {
            781: "Claude Opus 4.6 — 真实发布时间2026-02-05，伪造成2026-07-12。来源dplooy.com（低质博客），无2026年7月独立新进展。删除。",
            782: "文心大模型X1.1 — 真实发布时间2025-09-09，伪造成2026-07-10。来源nercdl.org.cn（非百度官方），无2026年7月独立新进展。删除。",
            793: "腾讯元宝接入DeepSeek V3.1 — DeepSeek V3.1于2025-08-21发布，腾讯元宝于2025-08-22宣布接入。伪造成2026-07-10。来源oschina.net（技术社区，非官方）。删除。",
        }
        for rid, reason in old_news_deletes.items():
            row = db.execute("SELECT id, title FROM hot_topics WHERE id=?", (rid,)).fetchone()
            if row:
                db.execute("DELETE FROM hot_topics WHERE id=?", (rid,))
                print(f"\n[DELETE] id={rid}: {row['title'][:60]}")
                print(f"  理由: {reason}")
            else:
                print(f"\n[SKIP] id={rid}: 不存在，跳过")

        # ═══════════════════════════════════════════════
        # Part B: 处理 13 条不完整记录
        # ═══════════════════════════════════════════════
        incomplete_ids = [842, 843, 845, 846, 847, 848, 849, 850, 851, 852, 854, 855, 856]

        # Records to DELETE (weak/unverifiable)
        delete_ids = {
            842: "阶跃星辰Agent终端发布——标题SEO堆砌（|阶跃星辰|大模型|模型|移动|手机），Google News RSS跳转后真实来源为网易号（内容农场）。弱源，无可靠事件证据。删除。",
            843: "MiniMax商业超限模式——分析/评论文章，非事件新闻。event_action='高估值'不是有效事件动作。无可靠日期证据。删除。",
            846: "月之暗面Kimi拉开代差——CEO访谈/观点文章，非独立事件新闻。event_action='feature_update'过于泛化，与多条Kimi记录重叠。来源东方财富（财经媒体，非一手AI新闻源）。删除。",
            850: "AI大模型行业竞争格局——行业分析报告，非事件新闻。event_action='行业分析'不是有效事件动作。来源新浪财经转载。删除。",
            851: "Kimi联合AI原生信用卡——金融产品合作，非核心AI/GEO事件。Google News RSS跳转，无法核验具体合作细节。删除。",
            852: "月之暗面Kimi与AWS合作——与多条Kimi记录重叠（同一主体同月多次合作报道），弱重复。来源搜狐（内容聚合平台）。删除。",
            854: "谷歌Gemma 4大反击——event_action='大反击'不是有效事件动作，为定性判断非事实。来源凤凰网（ifeng.com），非Google官方。删除。",
        }

        for rid, reason in delete_ids.items():
            row = db.execute("SELECT id, title FROM hot_topics WHERE id=?", (rid,)).fetchone()
            if row:
                db.execute("DELETE FROM hot_topics WHERE id=?", (rid,))
                print(f"\n[DELETE] id={rid}: {row['title'][:60]}")
                print(f"  理由: {reason}")
            else:
                print(f"\n[SKIP] id={rid}: 不存在，跳过")

        # Records to ENRICH (reliable events with verifiable sources)
        enrich_records = {
            845: {
                "reason": "MiniMax CEO薪酬曝光——此前已做过事件结构修正，保留原事件结构。补充编辑字段。",
                "category": "行业选题",
                "published_at": "2026-07-11",
                "summary": "MiniMax创始人闫俊杰的CEO薪酬方案曝光，引发行业对AI大模型创业公司高管激励机制的关注。该薪酬结构反映了当前大模型赛道人才竞争的激烈程度。",
                "keywords": json.dumps(["MiniMax", "闫俊杰", "CEO薪酬", "大模型", "AI创业", "高管激励"], ensure_ascii=False),
                "topic_reason": "MiniMax作为国内头部大模型创业公司，其CEO薪酬方案曝光引发行业关注。该事件映射了AI大模型赛道的人才竞争格局和创业公司激励机制的行业话题，可用于探讨大模型创业公司的组织管理和人才战略。",
                "angles": json.dumps([
                    {"title": "MiniMax CEO薪酬曝光：大模型创业公司的人才争夺战"},
                    {"title": "从MiniMax薪酬看AI创业公司激励机制的行业趋势"},
                ], ensure_ascii=False),
                "score_detail": json.dumps({
                    "virality": 12, "timeliness": 15, "topic_heat": 10,
                    "industry_impact": 12, "commercial_value": 8,
                    "big_tech_relevance": 5, "actionability": 5, "exclusivity": 8
                }, ensure_ascii=False),
            },
            847: {
                "reason": "OpenAI ChatGPT家庭市场——TechCrunch可信报道。Google News RSS原文跳转TechCrunch。可靠事件，补充编辑字段。",
                "category": "市场热点",
                "published_at": "2026-07-11",
                "summary": "OpenAI正在将ChatGPT深度推向家庭用户市场，推出面向家庭成员的功能和服务。这是OpenAI在消费级AI市场进一步渗透的标志性举措，涉及家庭场景的AI助手应用。",
                "keywords": json.dumps(["OpenAI", "ChatGPT", "家庭市场", "消费AI", "AI助手", "TechCrunch"], ensure_ascii=False),
                "topic_reason": "OpenAI将ChatGPT推向家庭市场，标志着AI助手从生产力工具向家庭消费场景的扩张。这一趋势对GEO行业意味着AI搜索和品牌推荐的场景将拓展到家庭决策场景，品牌在AI中的可见性需要覆盖更多家庭消费触点。",
                "angles": json.dumps([
                    {"title": "OpenAI进军家庭市场：ChatGPT如何成为家庭AI助手"},
                    {"title": "从家庭场景看AI助手的品牌推荐机会"},
                ], ensure_ascii=False),
                "score_detail": json.dumps({
                    "virality": 14, "timeliness": 20, "topic_heat": 13,
                    "industry_impact": 14, "commercial_value": 10,
                    "big_tech_relevance": 10, "actionability": 5, "exclusivity": 8
                }, ensure_ascii=False),
            },
            848: {
                "reason": "Google AlphaEvolve开放——官方Google Cloud Blog（cloud.google.com），可信一手来源。可靠事件，补充编辑字段。",
                "category": "市场热点",
                "published_at": "2026-07-11",
                "summary": "Google Cloud宣布AlphaEvolve向所有用户开放使用。AlphaEvolve是Google的AI进化优化工具，此前为受限访问，现全面开放标志着Google在AI自动化优化领域的商业化加速。",
                "keywords": json.dumps(["Google Cloud", "AlphaEvolve", "AI优化", "自动化", "Google", "AI工具"], ensure_ascii=False),
                "topic_reason": "Google将AlphaEvolve全面开放，表明AI自动化优化工具正在从实验走向商业化。对GEO行业而言，Google在AI工具生态的扩张意味着品牌在Google AI生态中的可见性格局将进一步复杂化。",
                "angles": json.dumps([
                    {"title": "AlphaEvolve全面开放：Google AI工具生态的里程碑"},
                    {"title": "AI优化工具商业化对GEO行业格局的影响"},
                ], ensure_ascii=False),
                "score_detail": json.dumps({
                    "virality": 10, "timeliness": 20, "topic_heat": 12,
                    "industry_impact": 15, "commercial_value": 12,
                    "big_tech_relevance": 15, "actionability": 5, "exclusivity": 8
                }, ensure_ascii=False),
            },
            849: {
                "reason": "美国放宽对阿联酋AI芯片出口限制——Bloomberg可信报道。政策变更事件，可靠来源。补充编辑字段。",
                "category": "市场热点",
                "published_at": "2026-07-11",
                "summary": "美国政府放宽对阿联酋的AI芯片出口限制，为NVIDIA等芯片厂商向中东地区销售高端AI芯片打开大门。这一政策调整为全球AI芯片供应链格局带来重要变化。",
                "keywords": json.dumps(["美国", "阿联酋", "AI芯片", "出口管制", "NVIDIA", "芯片政策", "Bloomberg"], ensure_ascii=False),
                "topic_reason": "美国放宽对阿联酋的AI芯片出口限制，这是AI芯片地缘政治格局的重要变化。对GEO行业的影响在于：更多中东地区的AI基础设施建设将加速，可能催生新的区域AI应用市场和搜索场景。",
                "angles": json.dumps([
                    {"title": "美国放宽AI芯片出口：中东AI市场的新机遇"},
                    {"title": "AI芯片供应链变化对全球AI应用格局的影响"},
                ], ensure_ascii=False),
                "score_detail": json.dumps({
                    "virality": 13, "timeliness": 22, "topic_heat": 14,
                    "industry_impact": 16, "commercial_value": 10,
                    "big_tech_relevance": 8, "actionability": 3, "exclusivity": 7
                }, ensure_ascii=False),
            },
            855: {
                "reason": "GPT 5.6成为Microsoft Copilot首选模型——TechCrunch可信报道。涉及OpenAI与Microsoft合作关系变化。可靠事件。补充编辑字段。",
                "category": "市场热点",
                "published_at": "2026-07-11",
                "summary": "OpenAI表示GPT 5.6已成为Microsoft Copilot 365的'首选模型'，此声明正值OpenAI与Microsoft合作关系出现裂痕传闻之际。这一表态凸显了GPT 5.6在企业级AI应用中的核心地位。",
                "keywords": json.dumps(["OpenAI", "GPT 5.6", "Microsoft", "Copilot", "AI合作", "企业AI", "TechCrunch"], ensure_ascii=False),
                "topic_reason": "GPT 5.6成为Microsoft Copilot首选模型，是AI模型在企业级应用中里程碑式的事件。对GEO行业而言，这意味着GPT 5.6时代的品牌推荐逻辑可能发生变化——Copilot用户将主要通过GPT 5.6获取品牌信息，品牌优化策略需要适配新的底层模型。",
                "angles": json.dumps([
                    {"title": "GPT 5.6成为Copilot首选：AI巨头的竞合新格局"},
                    {"title": "GPT 5.6时代GEO品牌优化策略的调整方向"},
                ], ensure_ascii=False),
                "score_detail": json.dumps({
                    "virality": 16, "timeliness": 22, "topic_heat": 16,
                    "industry_impact": 18, "commercial_value": 12,
                    "big_tech_relevance": 15, "actionability": 6, "exclusivity": 8
                }, ensure_ascii=False),
            },
            856: {
                "reason": "百度AI亮相WAIC 2026——WAIC 2026于2026年7月初在上海举办，百度参展为真实事件。来源new.qq.com（腾讯云），URL含日期20260712。可靠事件。补充编辑字段。",
                "category": "市场热点",
                "published_at": "2026-07-12",
                "summary": "百度AI在WAIC 2026世界人工智能大会上携全系产品和解决方案亮相，全景展示了其在产业落地方面的最新应用成果，涵盖文心大模型、AI搜索、智能云等核心产品线。",
                "keywords": json.dumps(["百度", "WAIC 2026", "文心大模型", "AI应用", "产业落地", "世界人工智能大会"], ensure_ascii=False),
                "topic_reason": "百度在WAIC 2026的全景展示反映了国内AI大厂在产业应用落地方面的最新进展。对GEO行业而言，百度的AI产品矩阵（文心大模型+AI搜索）的升级方向直接影响品牌在百度AI生态中的可见性策略。",
                "angles": json.dumps([
                    {"title": "百度WAIC 2026全景展示：AI产业落地的中国样本"},
                    {"title": "从百度AI产品矩阵看品牌在AI搜索中的可见性策略"},
                ], ensure_ascii=False),
                "score_detail": json.dumps({
                    "virality": 10, "timeliness": 20, "topic_heat": 12,
                    "industry_impact": 10, "commercial_value": 8,
                    "big_tech_relevance": 12, "actionability": 6, "exclusivity": 5
                }, ensure_ascii=False),
            },
        }

        for rid, data in enrich_records.items():
            row = db.execute("SELECT id, title, source, source_url, event_subject, event_object, event_action, heat_score, level FROM hot_topics WHERE id=?", (rid,)).fetchone()
            if row:
                db.execute("""
                    UPDATE hot_topics SET
                        category = ?,
                        published_at = ?,
                        summary = ?,
                        keywords = ?,
                        topic_reason = ?,
                        angles = ?,
                        score_detail = ?,
                        dedup_reason = COALESCE(dedup_reason || '; ', '') || ?
                    WHERE id = ?
                """, (
                    data["category"],
                    data["published_at"],
                    data["summary"],
                    data["keywords"],
                    data["topic_reason"],
                    data["angles"],
                    data["score_detail"],
                    f"enriched_20260713: {data['reason']}",
                    rid,
                ))
                print(f"\n[ENRICH] id={rid}: {row['title'][:60]}")
                print(f"  理由: {data['reason']}")
                print(f"  分类: {data['category']}, 事件日期: {data['published_at']}")
            else:
                print(f"\n[SKIP] id={rid}: 不存在，跳过")

        # 验证 844 和 853 未被恢复
        for rid in [844, 853]:
            r = db.execute("SELECT id FROM hot_topics WHERE id=?", (rid,)).fetchone()
            if r:
                print(f"\n[ERROR] id={rid} 仍存在！不应恢复。回滚。")
                raise Exception(f"id={rid} 不应该存在")

        db.commit()
        print(f"\n{'='*60}")
        print("所有修改已提交。")

        # ── 修改后计数 ──
        after_count = db.execute("SELECT COUNT(*) FROM hot_topics").fetchone()[0]
        after_max_id = db.execute("SELECT MAX(id) FROM hot_topics").fetchone()[0]
        print(f"修改后: COUNT(*)={after_count}, MAX(id)={after_max_id}")
        print(f"净变化: {after_count - before_count} (删除{abs(after_count - before_count)}条)")

        # 确认未恢复
        print("\n验证 id=844、id=853 未恢复:")
        for rid in [844, 853]:
            r = db.execute("SELECT id FROM hot_topics WHERE id=?", (rid,)).fetchone()
            status = "已确认不存在 ✅" if not r else "仍存在 ❌"
            print(f"  id={rid}: {status}")

        # 计数汇总
        total_deleted = 3 + 7  # 3 old news + 7 weak incomplete
        total_enriched = 6
        print(f"\n汇总: 删除 {total_deleted} 条, 补充 {total_enriched} 条")

    except Exception as e:
        db.rollback()
        print(f"\n[ERROR] 事务回滚: {e}")
        db.close()
        sys.exit(1)

    db.close()
    print(f"\n完成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

if __name__ == "__main__":
    main()
