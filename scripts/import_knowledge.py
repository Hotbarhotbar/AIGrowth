#!/usr/bin/env python3
"""知识库导入脚本 - 扫描 import/ 目录中的 MD/PDF 文件并导入数据库"""

import os
import sys
import glob

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import db_manager

KB_BASE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "knowledge-base")

# 分类目录映射
CATEGORY_MAP = {
    "product": "产品定位",
    "updates": "升级内容",
    "company": "公司数据",
    "writing": "写作风格",
}


def import_md_files():
    """扫描所有分类目录下的MD文件并导入"""
    imported = 0
    for category, label in CATEGORY_MAP.items():
        cat_dir = os.path.join(KB_BASE, category)
        if not os.path.exists(cat_dir):
            continue
        for md_file in glob.glob(os.path.join(cat_dir, "*.md")):
            filename = os.path.basename(md_file)
            title = filename.replace(".md", "")
            with open(md_file, "r", encoding="utf-8") as f:
                content = f.read()
            kid = db_manager.add_knowledge(
                category=category,
                title=title,
                content=content,
                source_file=md_file,
                file_type="md"
            )
            print(f"  导入: [{label}] {title}")
            imported += 1
    return imported


def import_upload_dir():
    """扫描 import/ 目录中待导入的文件"""
    imported = 0

    # MD 文件
    md_dir = os.path.join(KB_BASE, "import", "md")
    if os.path.exists(md_dir):
        for md_file in glob.glob(os.path.join(md_dir, "*.md")):
            filename = os.path.basename(md_file)
            title = filename.replace(".md", "")
            with open(md_file, "r", encoding="utf-8") as f:
                content = f.read()
            db_manager.add_knowledge(
                category="general", title=title, content=content,
                source_file=md_file, file_type="md"
            )
            print(f"  导入(import): {title}")
            imported += 1

    # PDF 文件
    pdf_dir = os.path.join(KB_BASE, "import", "pdf")
    if os.path.exists(pdf_dir):
        for pdf_file in glob.glob(os.path.join(pdf_dir, "*.pdf")):
            filename = os.path.basename(pdf_file)
            title = filename.replace(".pdf", "")
            db_manager.add_knowledge(
                category="general", title=title, content=f"[PDF: {filename}]",
                source_file=pdf_file, file_type="pdf"
            )
            print(f"  导入(import): {title} (PDF)")
            imported += 1

    return imported


if __name__ == "__main__":
    print("开始导入知识库...")
    count1 = import_md_files()
    count2 = import_upload_dir()
    print(f"\n导入完成: 共 {count1 + count2} 个文件")
