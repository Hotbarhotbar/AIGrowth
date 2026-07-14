#!/usr/bin/env python3
"""热点选题保存脚本 - 将搜索结果JSON写入数据库
含兜底检查：账号黑名单、event_date超龄告警、content_type分级拦截
v2: 集成 topic_dedup.py 事件级去重（P1）"""

import sqlite3
import json
import os
import sys
from datetime import datetime, date
from pathlib import Path

# 确保能找到 topic_dedup（同目录）
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from topic_dedup import (
    ensure_dedup_schema,
    extract_event_fingerprint,
    build_event_key,
    find_existing_event,
    merge_topic_fields,
    normalize_text,
)

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "content_ops.db")

# 自家公众号账号黑名单
OWN_ACCOUNT_BLACKLIST = [
    "模力指数", "GEO优化实战派", "GEO进化社", "GEO营销研究院",
]

# 分类时效上限（天）
CATEGORY_MAX_AGE = {
    "市场热点": 3,
    "行业选题": 7,
    "国家政策": 30,
    "研报": 30,
}

# 内容类型时效上限（天）
CONTENT_TYPE_MAX_AGE = {
    "event": None,       # 使用分类自身时效
    "tutorial": 7,        # 教程类：7天硬限制
    "ranking": 7,         # 排名类：7天硬限制
    "research": 30,       # 研报数据：30天
    "opinion": 7,         # 观点评论：7天
}

# 转载/聚合平台域名（入库时直接拒绝，除非来自轨道1事件新闻）
_REPOST_DOMAINS = [
    "csdn.net", "cnblogs.com", "jianshu.com", "segmentfault.com",
    "juejin.cn", "zhuanlan.zhihu.com", "developer.baidu.com",
    "toutiao.com", "sohu.com/a/",
]


def _check_own_account(topic: dict) -> bool:
    """检查是否为自家账号内容，返回 True 表示应拒绝。"""
    title = topic.get("title", "")
    source = topic.get("source", "")
    for bl in OWN_ACCOUNT_BLACKLIST:
        if bl in title or bl in source:
            return True
    return False


def _check_repost_platform(topic: dict) -> bool:
    """检查是否为转载/聚合平台来源，返回 True 表示应拒绝。
    例外：轨道1（事件新闻）不拦截——因为转载平台也可能有独家事件报道。"""
    track = topic.get("track", "")
    if track == "track1":
        return False

    source_url = topic.get("source_url", "")
    source = topic.get("source", "")
    check_text = (source_url + source).lower()
    for rp in _REPOST_DOMAINS:
        if rp in check_text:
            return True
    return False


def _check_event_date_age(topic: dict) -> tuple[bool, int]:
    """检查 event_date 是否超出分类时效上限。
    返回 (is_overage, age_days)。"""
    event_date_str = topic.get("event_date") or topic.get("published_at") or ""
    if not event_date_str:
        return False, -1

    try:
        event_date = date.fromisoformat(event_date_str[:10])
    except (ValueError, TypeError):
        return False, -1

    today = date.today()
    age_days = (today - event_date).days

    category = topic.get("category", "")
    max_age = CATEGORY_MAX_AGE.get(category)
    if max_age and age_days > max_age:
        return True, age_days

    content_type = topic.get("_content_type") or topic.get("track", "")
    ct_max_age = CONTENT_TYPE_MAX_AGE.get(content_type)
    if ct_max_age and age_days > ct_max_age:
        return True, age_days

    return False, age_days


def _gate_insert_quality(topic):
    """轻量入库完整性门禁（2026-07-13，与 generate_topics.py gate_insert_quality 同源）。

    正式新闻记录至少需要：
      - title：非空
      - source：非空
      - source_url：有效
      - category：属于合法分类
      - summary：非空，且不是简单复制标题
      - keywords：有效非空列表
      - score_detail：有效非空结构，不能为 {}

    返回 (passed: bool, reason: str)。
    """
    title = (topic.get("title") or "").strip()
    source = (topic.get("source") or "").strip()
    source_url = (topic.get("source_url") or "").strip()
    category = (topic.get("category") or "").strip()
    summary = (topic.get("summary") or "").strip()
    keywords = topic.get("keywords") or []
    score_detail = topic.get("score_detail") or {}
    event_date = (topic.get("event_date") or topic.get("published_at") or "").strip()

    if not title:
        return False, "post_generation_quality_reject: title为空"
    if not source:
        return False, "post_generation_quality_reject: source为空"
    if not source_url or not (source_url.startswith("http://") or source_url.startswith("https://")):
        return False, "post_generation_quality_reject: source_url无效"
    VALID_CATEGORIES = {"市场热点", "行业选题", "国家政策", "研报"}
    if category not in VALID_CATEGORIES:
        return False, f"post_generation_quality_reject: category='{category}'不在合法分类中"
    if not summary:
        return False, "post_generation_quality_reject: summary为空"
    if summary == title:
        return False, "post_generation_quality_reject: summary等于title（简单复制）"
    if len(summary) < 20:
        return False, "post_generation_quality_reject: summary过短(<20字)"
    if not keywords or (isinstance(keywords, list) and len(keywords) == 0):
        return False, "post_generation_quality_reject: keywords为空列表"
    if isinstance(keywords, str):
        try:
            parsed = json.loads(keywords)
            if not parsed or (isinstance(parsed, list) and len(parsed) == 0):
                return False, "post_generation_quality_reject: keywords解析后为空"
        except Exception:
            return False, "post_generation_quality_reject: keywords无法解析"
    if not score_detail or (isinstance(score_detail, dict) and len(score_detail) == 0):
        return False, "post_generation_quality_reject: score_detail为空对象"
    if isinstance(score_detail, str):
        try:
            parsed = json.loads(score_detail)
            if not parsed or (isinstance(parsed, dict) and len(parsed) == 0):
                return False, "post_generation_quality_reject: score_detail解析后为空"
        except Exception:
            return False, "post_generation_quality_reject: score_detail无法解析"

    return True, "ok"


def _safe_print(message=""):
    """安全打印，兼容 GBK/cp936 终端。

    正常情况下等价于 print(message)。
    如果终端编码无法表示 message 中的字符（如 emoji、特殊 Unicode），
    使用 errors="replace" 降级输出，确保不会因 UnicodeEncodeError 中断流程。
    """
    try:
        print(message)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "utf-8"
        print(message.encode(enc, errors="replace").decode(enc, errors="replace"))


def save_topics(json_str, target_new=None):
    """将热点选题JSON写入数据库（v2: 集成事件级去重）。

    Args:
        json_str: JSON string with "topics" list
        target_new: optional positive int — stop after this many INSERTs.
                    Merge/skip/reject/untrusted do NOT count toward target.
                    None (default) = process all topics.

    Returns: dict with keys:
      - input_total:           输入 topics 总数
      - processed:             实际进入处理流程的数量
      - remaining_unprocessed: input_total - processed
      - target_new:            None 或目标整数
      - target_reached:        None（未启用）| True（inserted>=target）| False（候选不足）
      - inserted:              实际 INSERT 数量
      - merged:                实际 UPDATE 合并数量
      - skipped:               URL fallback 跳过数量
      - warned:                超龄告警数量（与 inserted/merged 可能重叠，非互斥终态）
      - rejected:              拒绝数量（自家账号、转载平台、严重超龄）
      - untrusted:             触发 DEDUP-UNTRUSTED 的数量
    """
    # ── 参数校验 ──
    if target_new is not None:
        if isinstance(target_new, bool) or not isinstance(target_new, int) or target_new <= 0:
            raise ValueError(
                f"target_new must be a positive integer or None, got {target_new!r}"
            )

    data = json.loads(json_str)
    topics = data.get("topics", [])

    # ── 空输入：不打开数据库 ──
    if not topics:
        return {
            "input_total": 0,
            "processed": 0,
            "remaining_unprocessed": 0,
            "target_new": target_new,
            "target_reached": None if target_new is None else False,
            "inserted": 0,
            "merged": 0,
            "skipped": 0,
            "warned": 0,
            "rejected": 0,
            "untrusted": 0,
        }

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    # 幂等 schema 迁移
    ensure_dedup_schema(conn)

    inserted = 0
    merged = 0
    skipped = 0
    warned = 0
    rejected = 0
    untrusted = 0
    processed = 0

    for topic in topics:
        processed += 1
        title = topic.get("title", "")

        # ── 兜底1：自家账号检查 ──
        if _check_own_account(topic):
            _safe_print(f"  [REJECT-OWN] {title[:50]}...")
            rejected += 1
            continue

        # ── 兜底2：转载/聚合平台检查 ──
        if _check_repost_platform(topic):
            _safe_print(f"  [REJECT-REPOST] {title[:50]}...")
            rejected += 1
            continue

        # ── 兜底3：超龄检查 ──
        is_overage, age_days = _check_event_date_age(topic)
        if is_overage:
            category = topic.get("category", "未知")
            level = topic.get("level", "?")
            _safe_print(f"  [WARN-OVERAGE {age_days}d] [{level}] {title[:40]}... "
                  f"category={category} max={CATEGORY_MAX_AGE.get(category, '?')}d")
            warned += 1
            max_age = CATEGORY_MAX_AGE.get(category, 999)
            if max_age and age_days > max_age * 2:
                _safe_print(f"  [REJECT-SEVERE-OVERAGE {age_days}d>{max_age*2}d] {title[:40]}...")
                rejected += 1
                continue

        # ── v2: 事件级去重 ──
        existing = find_existing_event(conn, topic)
        if existing:
            match_method = existing.pop("_match_method", "unknown")
            confidence = existing.pop("_confidence", 0.0)
            existing_id = existing["id"]

            # ── 写库防线：验证匹配元数据可信 ──
            match_trusted = (
                isinstance(match_method, str)
                and bool(match_method)
                and match_method != "unknown"
                and isinstance(confidence, (int, float))
                and confidence > 0
            )

            if not match_trusted:
                untrusted += 1
                _safe_print(f"  [DEDUP-UNTRUSTED] match_method={match_method!r} "
                      f"confidence={confidence} for '{title[:50]}' "
                      f"— 匹配元数据不可信，拒绝 UPDATE")
                # URL 相同 → 下方的 URL fallback 会跳过
                # URL 不同 → 下方的 INSERT 会作为新记录入库
                # 不 continue，让流程走到 URL fallback / INSERT

            else:
                # Merge fields
                merged_data = merge_topic_fields(existing, topic)

                # Update existing record with merged fields + dedup metadata
                fp = extract_event_fingerprint(topic)
                event_key = build_event_key(topic)
                c.execute("""
                    UPDATE hot_topics SET
                        title = ?, heat_score = ?, level = ?,
                        summary = ?, topic_reason = ?, angles = ?,
                        keywords = ?, supporting_sources = ?,
                        event_key = COALESCE(NULLIF(?, ''), event_key),
                        dedup_confidence = MAX(COALESCE(dedup_confidence, 0), ?),
                        dedup_reason = COALESCE(dedup_reason || '; ', '') || ?
                    WHERE id = ?
                """, (
                    merged_data.get("title", title),
                    merged_data.get("heat_score", topic.get("heat_score", 0)),
                    merged_data.get("level", topic.get("level", "")),
                    merged_data.get("summary", topic.get("summary", "")),
                    merged_data.get("topic_reason", topic.get("topic_reason", "")),
                    json.dumps(merged_data.get("angles", []), ensure_ascii=False),
                    json.dumps(merged_data.get("keywords", []), ensure_ascii=False),
                    merged_data.get("supporting_sources", ""),
                    event_key,
                    confidence,
                    f"merged_from_{match_method}(conf={confidence:.2f})",
                    existing_id,
                ))
                merged += 1
                _safe_print(f"  [MERGE] '{title[:40]}...' -> existing id={existing_id} "
                      f"({match_method}, conf={confidence:.0%})")
                continue

        # ── URL 去重（fallback）──
        if topic.get("source_url"):
            c.execute("SELECT id FROM hot_topics WHERE source_url = ?", (topic["source_url"],))
            if c.fetchone():
                _safe_print(f"  跳过（URL已存在）: {title[:40]}...")
                skipped += 1
                continue

        # ── 新入库：填充事件指纹字段 ──
        fp = extract_event_fingerprint(topic)
        event_key = build_event_key(topic)

        score_detail = topic.get("score_detail", {})
        angles = topic.get("angles", [])

        c.execute("""
            INSERT INTO hot_topics (
                title, source, source_url, heat_score, score_detail,
                topic_reason, angles, keywords, category,
                published_at, summary, level, pain_point, fetched_at,
                event_key, event_subject, event_object, event_action,
                event_delta, event_stage, canonical_title
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            title,
            topic.get("source", ""),
            topic.get("source_url", ""),
            topic.get("heat_score", 0),
            json.dumps(score_detail, ensure_ascii=False),
            topic.get("topic_reason", ""),
            json.dumps(angles, ensure_ascii=False),
            json.dumps(topic.get("keywords", []), ensure_ascii=False),
            topic.get("category", ""),
            topic.get("published_at", ""),
            topic.get("summary", ""),
            topic.get("level", ""),
            topic.get("pain_point", ""),
            datetime.now().isoformat(),
            event_key,
            fp["event_subject"],
            fp["event_object"],
            fp["event_action"],
            fp["event_delta"],
            fp["event_stage"],
            title,  # canonical_title starts as original title
        ))
        inserted += 1
        _safe_print(f"  保存: [{topic.get('level', '?')}] {title[:50]}... "
              f"(分数: {topic.get('heat_score', 0)}) [key: {event_key[:40]}]")

        # ── target_new 提前停止 ──
        if target_new is not None and inserted >= target_new:
            _safe_print(f"  [TARGET] inserted={inserted} >= target_new={target_new}，停止处理")
            break

    conn.commit()
    conn.close()

    input_total = len(topics)

    stats = {
        "input_total": input_total,
        "processed": processed,
        "remaining_unprocessed": input_total - processed,
        "target_new": target_new,
        "target_reached": (inserted >= target_new) if target_new is not None else None,
        "inserted": inserted,
        "merged": merged,
        "skipped": skipped,
        "warned": warned,
        "rejected": rejected,
        "untrusted": untrusted,
    }

    parts = [f"新入库 {inserted} 条"]
    if merged:
        parts.append(f"合并 {merged} 条")
    if skipped:
        parts.append(f"跳过 {skipped} 条")
    if warned:
        parts.append(f"告警 {warned} 条")
    if rejected:
        parts.append(f"拒绝 {rejected} 条")
    if untrusted:
        parts.append(f"不可信 {untrusted} 条")
    if target_new is not None:
        status = "[TARGET-REACHED] 已达成" if inserted >= target_new else "[TARGET-SHORTFALL] 未达成"
        parts.append(f"目标 {target_new} ({status})")
        parts.append(f"剩余未处理 {stats['remaining_unprocessed']} 条")

    summary = f"\n完成：{'，'.join(parts)}"
    _safe_print(summary)

    return stats


if __name__ == "__main__":
    if len(sys.argv) < 2:
        json_str = sys.stdin.read()
    else:
        with open(sys.argv[1], "r", encoding="utf-8") as f:
            json_str = f.read()

    save_topics(json_str)
