#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_pipeline.py — System A 完整流水线（搜索 + DeepSeek 生成）一键运行
====================================================================
用于 Windows 任务计划程序或 Linux cron 调用，不依赖 WorkBuddy。

用法：
  python scripts/run_pipeline.py morning
  python scripts/run_pipeline.py evening
  python scripts/run_pipeline.py morning --wsa-profile expanded   # 元宝WSA扩召回实验
"""
import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


def _run_step(cmd, label):
    """运行子步骤；子进程非零退出码原样传播（不抛 traceback、不转成 exit 1）。

    例如 generate_topics.py 的 strict shortfall 返回 exit 2，本 wrapper 也返回 2。
    失败时绝不打印 [pipeline] completed。
    """
    print(f"[pipeline] {label} ...")
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        # 原样返回子进程退出码
        sys.exit(e.returncode)


def main():
    parser = argparse.ArgumentParser(description="System A 完整流水线（搜索 + 生成）")
    parser.add_argument("shift", choices=["morning", "evening"], nargs="?", default="morning",
                        help="班次: morning(早班) 或 evening(晚班)")
    parser.add_argument("--wsa-profile", choices=["standard", "expanded"], default="standard",
                        help="元宝WSA召回档位，透传给 hot_topic_search.py（默认 standard，自动化行为不变）")
    parser.add_argument("--target-new", type=int, default=None, metavar="N",
                        help="定向新增目标条数，透传给 generate_topics.py（仅按实际 INSERT 计数）")
    parser.add_argument("--strict-target", action="store_true",
                        help="严格定向新增：未达标则退出码 2，透传给 generate_topics.py")
    parser.add_argument("--enable-p2-gate", action="store_true",
                        help="启用 P2 质量门禁，透传给 generate_topics.py")
    parser.add_argument("--no-save", action="store_true",
                        help="仅评分不入库（调试用），透传给 generate_topics.py")
    args = parser.parse_args()
    shift = args.shift
    wsa_profile = args.wsa_profile
    target_new = args.target_new
    strict_target = args.strict_target
    enable_p2_gate = args.enable_p2_gate
    no_save = args.no_save

    # ── 参数合法性校验（与 generate_topics.py 保持一致）──
    if target_new is not None:
        if isinstance(target_new, bool) or target_new < 1:
            print("[ERROR] --target-new 必须为正整数")
            sys.exit(1)
    if strict_target and target_new is None:
        print("[ERROR] --strict-target 必须与 --target-new 同时使用")
        sys.exit(1)
    if no_save and strict_target:
        print("[ERROR] --no-save 与 --strict-target 不能同时指定（无入库则无法判定达标）")
        sys.exit(1)

    gen_extra = []
    if target_new is not None:
        gen_extra += ["--target-new", str(target_new)]
    if strict_target:
        gen_extra += ["--strict-target"]
    if enable_p2_gate:
        gen_extra += ["--enable-p2-gate"]
    if no_save:
        gen_extra += ["--no-save"]

    # 搜索步骤：target 模式透传 --target-new（启用分波次限流搜索）；默认模式不传
    search_cmd = [PY, str(ROOT / "scripts" / "hot_topic_search.py"),
                  "--shift", shift, "--wsa-profile", wsa_profile]
    if target_new is not None:
        search_cmd += ["--target-new", str(target_new)]
    _run_step(search_cmd, f"开始搜索 ({shift}, wsa-profile={wsa_profile})")

    _run_step([PY, str(ROOT / "scripts" / "generate_topics.py"),
               "--shift", shift] + gen_extra,
              f"DeepSeek 生成选题 ({shift})")

    print("[pipeline] completed")


if __name__ == "__main__":
    main()
