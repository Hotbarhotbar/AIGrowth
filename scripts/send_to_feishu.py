#!/usr/bin/env python3
"""
将 exports 目录下的 Markdown 日报发布为飞书云文档。

用法:
  # 发布单个文件
  python scripts/send_to_feishu.py exports/新闻日报_2026-07-13.md

  # 发布指定标题
  python scripts/send_to_feishu.py exports/新闻日报_2026-07-13.md --title "7月13日新闻日报"

  # 批量发布 exports 下所有日报
  python scripts/send_to_feishu.py

  # 发布到指定文件夹
  python scripts/send_to_feishu.py --folder FLDxxx

环境变量 (在 .env 中设置):
  FEISHU_APP_ID       飞书应用 App ID
  FEISHU_APP_SECRET   飞书应用 App Secret
  FEISHU_DOMAIN       飞书域名 (默认 feishu.cn; 海外版用 larksuite.com)
"""

import os
import sys
import argparse
from pathlib import Path

# 把 backend 加到 path
ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "1content-ops-system" / "backend"
sys.path.insert(0, str(BACKEND))

# 加载 .env
_ENV_FILE = ROOT / "1content-ops-system" / ".env"
if _ENV_FILE.exists():
    for _line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            _k, _v = _k.strip(), _v.strip()
            if _k not in os.environ:
                os.environ[_k] = _v

from outputs.feishu import FeishuClient, publish_md_to_feishu, publish_all_exports


def main():
    parser = argparse.ArgumentParser(
        description="将 Markdown 日报发布为飞书云文档",
    )
    parser.add_argument(
        "file", nargs="?",
        help="Markdown 文件路径（留空则批量发布 exports 下所有新闻日报）",
    )
    parser.add_argument("--title", "-t", help="文档标题（默认取文件名）")
    parser.add_argument("--folder", "-f", help="飞书文件夹 token")
    parser.add_argument("--app-id", help="飞书 App ID（可选，默认从环境变量读取）")
    parser.add_argument("--app-secret", help="飞书 App Secret（可选，默认从环境变量读取）")
    args = parser.parse_args()

    client = FeishuClient(
        app_id=args.app_id,
        app_secret=args.app_secret,
    )

    if not client.app_id or not client.app_secret:
        print("[ERROR] 未配置飞书应用凭证。请设置以下环境变量:\n")
        print("  FEISHU_APP_ID=你的App ID")
        print("  FEISHU_APP_SECRET=你的App Secret\n")
        print("或者在 1content-ops-system/.env 中添加:")
        print("  FEISHU_APP_ID=你的App ID")
        print("  FEISHU_APP_SECRET=你的App Secret")
        sys.exit(1)

    if args.file:
        # 单文件发布
        filepath = Path(args.file)
        if not filepath.exists():
            print(f"[ERROR] 文件不存在: {args.file}")
            sys.exit(1)
        doc_id = publish_md_to_feishu(
            client, str(filepath),
            title=args.title,
            folder_token=args.folder,
        )
        print(f"\n[OK] 文档链接: {client.get_doc_url(doc_id)}")
    else:
        # 批量发布
        exports_dir = ROOT / "exports"
        md_files = sorted(exports_dir.glob("新闻日报*.md"))
        if not md_files:
            print(f"[ERROR] exports 目录下没有新闻日报文件")
            sys.exit(1)

        print(f"找到 {len(md_files)} 个日报文件:\n")
        for f in md_files:
            print(f"  - {f.name} ({f.stat().st_size // 1024} KB)")

        print(f"\n开始批量发布...\n")

        results = publish_all_exports(client, exports_dir)

        print(f"\n{'='*60}")
        print(f"发布完成，成功 {sum(1 for r in results if r.get('doc_id'))}/{len(results)}")
        print(f"{'='*60}")
        for r in results:
            fname = Path(r["file"]).name
            if r.get("doc_id"):
                print(f"  [OK] {fname} -> {r['url']}")
            else:
                print(f"  [ERR] {fname}: {r.get('error')}")


if __name__ == "__main__":
    main()
