#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验一批实验报告的批改产物。

判定逻辑全在 `scripts/audit.py`（纯函数），文件读取在 `scripts/batchio.py`。
本文件只做三件事：解析参数、把目录读成值、按 findings 决定退出码。

检查：
  1. 每份提交都有对应的「_批改.pdf」副本，且文件名里的实验号与本次一致；
  2. 批改副本首页含「批改意见」「最终得分」与教师签名，分数在 [0, 100]；
  3. 封面「分数」格的红字与批改意见里的「最终得分」一致；
  4. 成绩单对应实验列里，每个已交学生都有分，且与 PDF 上的分数一致；
  5. 逐份复算双轮结果，与提交、PDF 和成绩单对账。仅历史批次检查校准范围和均值。

任一检查失败以非零码退出；`--strict` 下警告也算失败。

用法：
  python scripts/verify_batch.py \
      --submitted <提交目录> [更多提交目录 ...] \
      --graded <批改目录> \
      --xlsx <成绩单路径> \
      --experiment 4 --strict
"""
import argparse
import glob
import os
import sys

# 文档里的调用方式是 `python scripts/verify_batch.py`，此时脚本所在目录才是
# sys.path[0]，仓库根不在其中，`scripts` 包导入不了。直接跑时补上仓库根。
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.audit import DEFAULT_TARGET, ERROR, INFO, TARGET_TOLERANCE, WARNING, audit, summarise, validate_mean_bounds


def main(argv=None):
    parser = argparse.ArgumentParser(description="校验一批实验报告的批改产物")
    parser.add_argument("--submitted", required=True, nargs="+",
                        help="提交的 PDF 目录，可传多个（5 班 + 6 班 + 补批）")
    parser.add_argument("--graded", required=True, help="批改后的 PDF 目录")
    parser.add_argument("--xlsx", required=True, help="成绩单 xlsx")
    parser.add_argument("--experiment", type=int, default=1, choices=range(1, 7),
                        help="第几个实验（1-6）")
    parser.add_argument("--legacy-calibration", action="store_true", help="校验历史校准批次")
    parser.add_argument("--target-mean", type=float, help="仅历史批次：目标平均分")
    parser.add_argument("--tolerance", type=float, help="仅历史批次：平均分允许偏差")
    parser.add_argument("--strict", action="store_true", help="警告也算失败")
    args = parser.parse_args(argv)
    legacy = args.legacy_calibration or args.target_mean is not None or args.tolerance is not None
    target = DEFAULT_TARGET if args.target_mean is None else args.target_mean
    tolerance = TARGET_TOLERANCE if args.tolerance is None else args.tolerance
    try:
        validate_mean_bounds(target, tolerance)
    except ValueError as error:
        parser.error(str(error))

    try:
        import pymupdf  # noqa: F401
        import openpyxl  # noqa: F401
    except ImportError as error:
        print(f"[FAIL] 缺少依赖：{error}。先执行 pip install pymupdf openpyxl",
              file=sys.stderr)
        return 2

    from scripts.batchio import (
        ROUND_RESULTS, graded_filenames, read_gradebook, read_round_results, read_submissions,
    )

    for directory in args.submitted:
        if not glob.glob(os.path.join(directory, "*.pdf")):
            print(f"[FAIL] 提交目录里没有 PDF：{directory}", file=sys.stderr)
            return 2

    if legacy and os.path.lexists(os.path.join(args.graded, ROUND_RESULTS)):
        print(f"[FAIL] 已有 {ROUND_RESULTS}，请移除历史校准参数", file=sys.stderr)
        return 2
    try:
        round_results = None if legacy else read_round_results(args.graded)
        submissions = read_submissions(args.submitted, args.graded)
        gradebook = read_gradebook(args.xlsx, [args.experiment], require_integers=True)
    except (OSError, ValueError) as error:
        print(f"[FAIL] {error}", file=sys.stderr)
        return 1
    findings = audit(
        submissions,
        gradebook,
        experiment=args.experiment,
        target=target,
        tolerance=tolerance,
        round_results=round_results,
        graded_filenames=graded_filenames(args.graded),
    )

    counts = summarise(findings)
    print(f"提交 {len(submissions)} 份，批改副本 {counts_total(findings, submissions)} 份")
    for finding in findings:
        if finding.severity in (ERROR, WARNING):
            print(f"  {finding}")
    for finding in findings:
        if finding.severity == INFO:
            print(f"  {finding}")

    failed = counts[ERROR] > 0 or (args.strict and counts[WARNING] > 0)
    if failed:
        print(f"\n[FAIL] {counts[ERROR]} 项错误、{counts[WARNING]} 项警告")
        return 1
    if counts[WARNING]:
        print(f"\n[OK] 全部检查通过（{counts[WARNING]} 项警告，未按 --strict 处理）")
    else:
        print("\n[OK] 全部检查通过")
    return 0


def counts_total(findings, submissions):
    """批改副本份数：提交里有副本的，加上没有对应提交的孤儿。"""
    present = sum(1 for s in submissions if s.graded is not None)
    orphans = sum(1 for f in findings if f.kind == "orphan_graded")
    return present + orphans


if __name__ == "__main__":
    sys.exit(main())
