# -*- coding: utf-8 -*-
"""手工入库两条运营确认过的选题（支付宝阿宝 / 苏宁GEO招标双轨道）。
复用 generate_topics.save_topics 的 INSERT 契约：title/category/heat_score/
topic_score/level/source/source_url/pain_point/topic_reason/angles/fetched_at/
published_at/summary/keywords/score_detail。heat_score = 八维之和，均>=55。
"""
import sqlite3, json
from datetime import datetime

DB = "data/content_ops.db"

topics = [
    # ── ① 支付宝「阿宝」AI开放平台 — 轨道1 资讯解读 / 市场热点 ──
    {
        "title": "支付宝「阿宝」AI开放平台上线：流量入口AI化，GEO战场从搜索扩散到超级App",
        "category": "市场热点",
        "heat_score": 82,
        "level": "A",
        "source": "新浪科技,快科技,腾讯新闻",
        "source_url": "https://finance.sina.com.cn/tech/roll/2026-07-07/doc-inifxxxe8354044.shtml",
        "pain_point": "痛点5-GEO 1.0→2.0转型压力",
        "event_date": "2026-07-07",
        "summary": "7月7日，支付宝AI开放平台正式上线，面向商家、机构、服务商开放，可通过AI版支付宝「阿宝」将服务接入手机、车机、AI眼镜等智能终端，实现「一次接入、多端分发」。这是继6月16日AI版支付宝发布后的关键进展，标志着超级App全面AI化。",
        "keywords": ["支付宝阿宝", "AI开放平台", "超级App AI化", "GEO战场", "流量入口"],
        "topic_reason": "7月7日，支付宝AI开放平台正式上线，面向企业开发者、代开发服务商开放邀测。商家与机构可通过AI版支付宝「阿宝」将自有小程序、API接口接入，并跨端分发至手机、车机、AI眼镜、IoT等智能终端及大模型平台，实现「一次接入、多端分发、统一管理」。这距离6月16日AI版支付宝「阿宝」正式发布仅三周。\n这是超级App从「功能聚合」走向「AI对话入口」的标志性事件——支付宝成为全球首个完成全端AI化的超级应用，用户获取服务的方式从主动搜索、点按，转向自然语言对话。\n对GEO行业有2重影响：1）流量入口AI化意味着品牌被「看见」的主战场从搜索引擎结果页，扩散到AI对话的推荐与调用——GEO（生成式引擎优化）的战略价值随之上升，服务商需要把「在AI对话里被推荐」纳入服务范畴；2）「一次接入、多端分发」降低了商家跨端运营门槛，但AI分发下的效果归因（谁被推荐、为什么被推荐）将成为新痛点，直接对应GEO服务商「效果归因黑洞」难题。\n事件7/7发布、7/8集中报道，处于市场热点3天窗口内，时效性强。",
        "angles": [
            "角度1：支付宝阿宝AI开放平台上线：流量入口AI化，GEO战场从搜索扩散到对话",
            "角度2：一次接入多端分发：超级App AI化后，商家在AI对话里的「被推荐」成新战场",
            "角度3：阿宝把服务接进车机/AI眼镜：GEO服务商的效果归因难题被再次放大"
        ],
        "score_detail": {"virality":22,"timeliness":20,"topic_heat":13,"industry_impact":12,"commercial_value":7,"big_tech_relevance":5,"actionability":3,"exclusivity":0},
    },
    # ── ②A 苏宁易购GEO服务商招标 — 轨道1 资讯解读 / 市场热点 ──
    {
        "title": "苏宁易购启动2026年GEO服务商招标：头部零售下场，GEO成标配采购项",
        "category": "市场热点",
        "heat_score": 77,
        "level": "A",
        "source": "耀采网",
        "source_url": "http://www.caizhaowang.com/news-1-53e5aeb26f3b5cd92a7b392783fa0fcfaf4b9f022d9ab14a.html",
        "pain_point": "痛点5-GEO 1.0→2.0转型压力",
        "event_date": "2026-07-06",
        "summary": "7月6日，耀采网发布「2026年苏宁易购GEO服务商项目公告」，苏宁易购公开择优选择GEO服务合作单位，要求参选方具备GEO服务案例、SEO相关资质，以及家电或大型互联网行业背景。这是头部零售集团首次以招标形式规模化采购GEO服务，释放出GEO从「可选」走向「企业标配」的明确信号。",
        "keywords": ["苏宁易购", "GEO服务商招标", "生成式引擎优化", "零售数字化", "GEO采购"],
        "topic_reason": "7月6日，耀采网发布「2026年苏宁易购GEO服务商项目公告」，苏宁易购面向市场公开择优选择GEO服务合作单位，要求参选方具备GEO服务案例、SEO相关资质，以及家电或大型互联网行业服务背景。\n这是头部零售集团首次以正式招标形式规模化采购GEO服务，标志着GEO从「营销可选项」进入「企业数字化采购标配」，需求侧开始规模化释放。\n对GEO行业有3重影响：1）需求侧破冰——千亿市场中「有预算、走招标」的标杆客户出现，为GEO服务商提供可复制的大客户拓展样板；2）资质门槛抬高——要求GEO案例+SEO资质+行业背景，纯「铺量型」小团队将被挡在门外，行业加速向「有案例、有资质」的头部服务商集中（对应亏损内卷痛点）；3）倒逼服务商能力升级——大零售的复杂品类与高频促销，对GEO效果稳定性提出更高要求，呼应GEO 1.0→2.0转型。\n公告7/6发布、7/8进入行业视野，处于市场热点3天窗口内，时效性强。",
        "angles": [
            "角度1：苏宁招标GEO服务商：头部零售下场，GEO从「可选」变「采购标配」",
            "角度2：要求GEO案例+SEO资质：纯铺量小团队被挡门外，行业加速向头部集中",
            "角度3：家电零售复杂品类+高频促销，给GEO效果稳定性出了道难题"
        ],
        "score_detail": {"virality":18,"timeliness":15,"topic_heat":11,"industry_impact":13,"commercial_value":10,"big_tech_relevance":3,"actionability":3,"exclusivity":4},
    },
    # ── ②B 苏宁GEO招标 — 轨道2 行业弹药 / 行业选题 ──
    {
        "title": "抢苏宁GEO服务商标：GEO服务商的投标策略与资质清单（附模力指数打法）",
        "category": "行业选题",
        "heat_score": 82,
        "level": "A",
        "source": "耀采网（招标原文）+ 模力指数分析",
        "source_url": "http://www.caizhaowang.com/news-1-53e5aeb26f3b5cd92a7b392783fa0fcfaf4b9f022d9ab14a.html",
        "pain_point": "痛点4-千亿市场普遍亏损",
        "event_date": "2026-07-06",
        "summary": "针对苏宁易购2026年GEO服务商招标，本文拆解投标核心门槛——GEO服务案例、SEO资质、家电/大型互联网行业背景，并给出服务商可落地的投标策略：用模力指数的监测数据包装「效果可证明」案例、补齐资质短板、针对家电零售高频促销设计GEO稳定性方案，帮服务商把「想投」变成「能中」。",
        "keywords": ["GEO投标", "服务商资质", "苏宁招标", "模力指数", "效果归因"],
        "topic_reason": "痛点映射：痛点4（亏损内卷）——千亿GEO市场预算有限、服务商同质化严重，苏宁招标用「案例+资质」门槛直接淘汰铺量型小团队。\n客户场景：某GEO服务商看到苏宁招标，想进场但拿不准如何证明自己「有案例、有效果」。\n服务商痛点：案例多为私域交付、缺第三方数据背书；SEO资质与GEO能力不匹配；面对家电零售复杂品类，效果稳定性方案拿不出手。\n落地方案：1）用模力指数监测报告把历史交付包装成「可量化、可归因」案例；2）补齐SEO/互联网广告类资质；3）针对苏宁高频促销设计GEO波动应急预案。\n交付物：一页式《苏宁GEO投标资质自检表》+ 模力指数效果证明截图包。",
        "angles": [
            {"title":"苏宁GEO标怎么投：用模力指数把私域交付包装成「可量化案例」",
             "client_scenario":"服务商看到苏宁GEO招标，想投但历史交付多在客户私域，拿不出第三方可验证的效果数据",
             "provider_pain":"案例真实性存疑、缺数据背书，在「要求GEO服务案例」的硬门槛前直接出局",
             "solution":"用模力指数监测报告（品牌在豆包/DeepSeek等AI的推荐占比、排名趋势）把私域交付转化为可量化、可归因的公开案例",
             "deliverable":"《GEO服务效果证明包》：含AI推荐占位截图、排名趋势图、归因说明",
             "product_link":"模力指数-品牌AI可见度监测：多模型推荐占比/排名趋势/波动预警"},
            {"title":"SEO资质不够？GEO服务商补齐「家电/大型互联网」行业背景的三种路径",
             "client_scenario":"服务商技术能力强但缺「家电或大型互联网行业背景」，卡在招标资质门槛",
             "provider_pain":"行业背景要求把纯技术型小团队挡在门外，眼睁睁错过标杆大单",
             "solution":"1）整理既有家电/零售客户交付记录；2）联合有资质伙伴组成联合体；3）用模力指数行业榜单证明垂直领域服务能力",
             "deliverable":"《资质短板补齐清单》+ 联合体合作方案模板",
             "product_link":"模力指数-行业榜单/服务商评测：用排名数据佐证垂直行业服务能力"},
            {"title":"家电零售高频促销下的GEO稳定性方案：给苏宁标一个「不翻车」承诺",
             "client_scenario":"苏宁家电品类多、促销频次高，GEO效果容易在大促期间波动，客户担心「投了没效果」",
             "provider_pain":"效果不稳定&算法波动（痛点2）是GEO交付老大难，大促期尤其明显，服务商不敢承诺",
             "solution":"用模力指数波动预警+大促期专项监测，提前识别排名断崖，给出内容/结构应急预案",
             "deliverable":"《大促期GEO稳定性保障方案》含预警阈值与应急SOP",
             "product_link":"模力指数-算法波动预警：实时监测AI推荐排名异常并推送预警"}
        ],
        "score_detail": {"actionability":23,"commercial_value":19,"timeliness":8,"virality":8,"topic_heat":9,"industry_impact":8,"big_tech_relevance":3,"exclusivity":4},
    },
]

fetched_at = datetime.now().strftime("%Y-%m-%dT%H:%M:%S.000000")

db = sqlite3.connect(DB)
ins = 0
for t in topics:
    title = t["title"].strip()
    if db.execute("SELECT 1 FROM hot_topics WHERE title=?", (title,)).fetchone():
        print("跳过重复:", title[:30])
        continue
    heat = t["heat_score"]
    if heat < 55:
        print("低分过滤:", title[:30], heat)
        continue
    angles_str = json.dumps(t["angles"], ensure_ascii=False)
    keywords_str = json.dumps(t["keywords"], ensure_ascii=False)
    score_detail = json.dumps(t["score_detail"], ensure_ascii=False)
    db.execute(
        """INSERT INTO hot_topics
           (title, category, heat_score, topic_score, level, source, source_url,
            pain_point, topic_reason, angles, fetched_at, published_at, summary, keywords, score_detail)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (title, t["category"], heat, heat, t["level"], t["source"], t["source_url"],
         t["pain_point"], t["topic_reason"], angles_str, fetched_at, t["event_date"],
         t["summary"], keywords_str, score_detail),
    )
    ins += 1
    print("入库成功:", title[:30], "| heat=%d level=%s cat=%s" % (heat, t["level"], t["category"]))

db.commit()
db.close()
print("\n本次入库 %d 条" % ins)
