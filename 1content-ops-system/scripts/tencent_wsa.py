#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
腾讯云联网搜索API (WSA) 客户端 —— TC3-HMAC-SHA256 签名
用于 systema 热点选题检索。兼容腾讯云 CAM SecretId/SecretKey。

官方契约:
  - 接口域名: wsa.tencentcloudapi.com
  - Action: SearchPro
  - Version: 2025-05-08
  - Service: wsa
  - 鉴权: TC3-HMAC-SHA256 (SecretId + SecretKey)
  - 返回: Response.Pages[] 为 JSON 字符串, 含 title/date/url/passage/site/score

凭证环境变量:
  TENCENTCLOUD_SECRET_ID
  TENCENTCLOUD_SECRET_KEY

调用示例:
  from tencent_wsa import search_wsa
  docs = search_wsa("GEO 生成式引擎优化", freshness="d7")
  # docs -> [{"title","url","snippet","site","date","score"}, ...]
"""

import hashlib
import hmac
import json
import time
import os
from datetime import datetime, timezone
from http.client import HTTPSConnection

HOST = "wsa.tencentcloudapi.com"
SERVICE = "wsa"
ACTION = "SearchPro"
VERSION = "2025-05-08"


def _sign(key, msg):
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _freshness_to_days(freshness):
    """把 Freshness 字符串转成天数。d7->7, d30->30, m1->30, y1->365"""
    import re
    m = re.match(r"^([dmy])(\d*)$", (freshness or "").strip().lower())
    if not m:
        return None
    unit, num = m.group(1), m.group(2)
    n = int(num) if num else 1
    return {"d": n, "m": n * 30, "y": n * 365}[unit]


def _tc3_authorization(secret_id, secret_key, action, timestamp, payload_str):
    """生成 TC3-HMAC-SHA256 Authorization 头值"""
    algorithm = "TC3-HMAC-SHA256"
    date = datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d")
    ct = "application/json; charset=utf-8"
    canonical_headers = "content-type:%s\nhost:%s\nx-tc-action:%s\n" % (ct, HOST, action.lower())
    signed_headers = "content-type;host;x-tc-action"
    hashed_payload = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()
    canonical_request = "\n".join([
        "POST", "/", "",
        canonical_headers, signed_headers, hashed_payload
    ])
    credential_scope = "%s/%s/tc3_request" % (date, SERVICE)
    hashed_cr = hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
    string_to_sign = "\n".join([algorithm, str(timestamp), credential_scope, hashed_cr])
    secret_date = _sign(("TC3" + secret_key).encode("utf-8"), date)
    secret_service = _sign(secret_date, SERVICE)
    secret_signing = _sign(secret_service, "tc3_request")
    signature = hmac.new(secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return (algorithm + " Credential=" + secret_id + "/" + credential_scope +
            ", SignedHeaders=" + signed_headers + ", Signature=" + signature)


def search_wsa(query, mode=0, site="", freshness=None, max_age_days=None,
               secret_id=None, secret_key=None):
    """调用 WSA SearchPro 搜索。

    参数:
      query:        搜索词
      mode:         0=自然检索(默认), 1=多模态VR, 2=混合
      site:         指定站内搜索域名(如 gov.cn)
      freshness:    旗舰版时间参数, 如 "d3"(近3天)/"d7"(近7天)/"d30"(近30天)/"m1"(当月)
      max_age_days: 通用时间过滤(全版本), 设置 FromTime/ToTime 秒级时间戳
      secret_id/secret_key: 不传则读环境变量

    返回: [{"title","url","snippet","site","date","score"}, ...]
    """
    secret_id = secret_id or os.getenv("TENCENTCLOUD_SECRET_ID")
    secret_key = secret_key or os.getenv("TENCENTCLOUD_SECRET_KEY")
    if not secret_id or not secret_key:
        raise RuntimeError("缺少 TENCENTCLOUD_SECRET_ID / TENCENTCLOUD_SECRET_KEY 环境变量")

    params = {"Query": query, "Mode": mode}
    if site:
        params["Site"] = site
    # 时间过滤: 统一用 FromTime/ToTime(全版本生效)
    # 注意 Freshness 参数为旗舰版专属, 标准版不生效, 故一律走时间戳
    age_days = max_age_days
    if freshness:
        age_days = _freshness_to_days(freshness)
    if age_days:
        now = int(time.time())
        params["FromTime"] = now - age_days * 86400
        params["ToTime"] = now

    payload = json.dumps(params)
    timestamp = int(time.time())
    auth = _tc3_authorization(secret_id, secret_key, ACTION, timestamp, payload)

    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Host": HOST,
        "X-TC-Action": ACTION,
        "X-TC-Version": VERSION,
        "X-TC-Timestamp": str(timestamp),
        "Authorization": auth,
    }

    conn = HTTPSConnection(HOST, timeout=15)
    try:
        conn.request("POST", "/", body=payload.encode("utf-8"), headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
    finally:
        conn.close()

    data = json.loads(raw)
    resp_obj = data.get("Response", {})
    if "Error" in resp_obj:
        raise RuntimeError(resp_obj["Error"].get("Message", "unknown error"))

    docs = []
    for page in resp_obj.get("Pages", []):
        try:
            j = json.loads(page)
        except Exception:
            continue
        docs.append({
            "title": j.get("title", ""),
            "url": j.get("url", ""),
            "snippet": j.get("passage", ""),
            "site": j.get("site", ""),
            "date": j.get("date", ""),
            "score": j.get("score", ""),
        })
    return docs


if __name__ == "__main__":
    import sys
    q = sys.argv[1] if len(sys.argv) > 1 else "GEO 生成式引擎优化 2026"
    fresh = sys.argv[2] if len(sys.argv) > 2 else "d7"
    try:
        results = search_wsa(q, freshness=fresh)
        print("## 查询词:%s, 结果:%d 条" % (q, len(results)))
        for i, d in enumerate(results):
            print("%d. [%s](%s)" % (i + 1, d["title"], d["url"]))
            print("   - 摘要: %s" % d["snippet"][:120])
            print("   - 发布时间: %s | 站点: %s" % (d["date"], d["site"]))
    except Exception as e:
        print("## 搜索失败:", e)
