#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跑一个批次：读工作区 → 算分 → 盖章 → 写校准结果。

默认只打印计划。指定 --apply 才写盘，拒绝写入已有批改副本的目录及已发布目录。

用法：
  python scripts/run_batch.py --workspace "<工作区>" \\
      --source "<原件目录>" --out "<输出目录>" [--signature <png>] [--apply]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.cover import CoverMarks, StampError, stamp
from scripts.score import score
from scripts.workspace import Entry, Note, Workspace, WorkspaceError, load_workspace

# 已发布产物的目录名：实验1批改、实验2批改…
PUBLISHED_DIR_PATTERN = re.compile(r"实验\s*[1-6]\s*批改")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="跑一个批次：算分 + 盖章 + 写校准结果")
    parser.add_argument("--workspace", required=True, type=Path, help="含 清点.json 与 复核草稿/")
    parser.add_argument("--source", required=True, type=Path, nargs="+",
                        help="原件 PDF 目录，可传多个（5 班 + 6 班 + 补批）")
    parser.add_argument("--out", required=True, type=Path, help="输出目录（必须是新目录或空目录）")
    parser.add_argument("--signature", type=Path, help="手写签名 PNG")
    parser.add_argument("--target-mean", type=float, default=91.0)
    parser.add_argument("--allow-problems", action="store_true",
                        help="工作区有问题也继续（会逐条打印）。默认拒绝，因为漏 cover 会被"
                             "静默替换成模板文案")
    parser.add_argument("--apply", action="store_true", help="真的写盘")
    args = parser.parse_args(argv)

    try:
        workspace = load_workspace(args.workspace, strict=not args.allow_problems)
    except WorkspaceError as error:
        print(f"[FAIL] 工作区不可用：{error}", file=sys.stderr)
        print("       修草稿，或加 --allow-problems 表示知情继续。", file=sys.stderr)
        return 2

    if workspace.problems:
        print(f"[WARN] 工作区有 {len(workspace.problems)} 处问题（--allow-problems）：")
        for problem in workspace.problems:
            print(f"  - {problem}")

    try:
        finals, params = score(workspace.reviews, target=args.target_mean)
    except ValueError as error:
        print(f"[FAIL] 算分失败：{error}", file=sys.stderr)
        return 2

    print(f"批次 {len(workspace)} 份 · 原始分均值 {params['raw_mean']} · "
          f"最终分均值 {params['final_mean']}（目标 {params['target']}，"
          f"偏差 {params['target_delta']:+}）· 撞上限 {params['n_at_ceiling']} 人")

    if args.apply:
        _guard_output(args.out)
        args.out.mkdir(parents=True, exist_ok=True)

    failures = []
    written = 0
    for entry, review, final in zip(workspace.entries, workspace.reviews, finals):
        try:
            document = _render(args, entry, final)
        except (StampError, FileNotFoundError) as error:
            failures.append((entry.label, str(error)))
            continue
        if args.apply:
            target = args.out / (Path(entry.filename).stem + "_批改.pdf")
            document.save(target, garbage=3, deflate=True)
            written += 1
        document.close()

    if args.apply:
        _write_calibration(args.out / "校准结果.json", workspace, finals)
        print(f"写出 {written} 份批改副本、校准结果.json → {args.out}")
    else:
        print(f"干跑：将写出 {len(workspace)} 份（加 --apply 才落盘）。会失败的 {len(failures)} 份：")

    for label, message in failures:
        print(f"  [FAIL] {label} {message}")
    return 1 if failures else 0


def _render(args, entry: Entry, final: int):
    import pymupdf

    from scripts.notes import add_notes

    source = _find_source(args.source, entry.filename)
    document = pymupdf.open(source)

    # 先写正文批注：它可能因为放不下而需要回写到封面批改意见里。
    note_report = add_notes(document, entry.notes)
    comment = list(entry.comment_lines)
    # 注释序号指回原草稿，不按页码或文字匹配，同页多条也能取到各自的坐标。
    if note_report.annotations:
        insert_at = next((i for i, line in enumerate(comment) if "最终得分" in line), len(comment))
        comment[insert_at:insert_at] = [
            _cover_feedback(entry.notes[index]) for _, index in note_report.annotations
        ]

    marks = CoverMarks(
        score=final,
        signature_png=str(args.signature) if args.signature else None,
        comment=tuple(comment) if comment else None,
    )
    stamp(document, marks, overrides=_overrides(entry), report_id=entry.sid)
    return document


def _cover_feedback(note: Note) -> str:
    location = "未提供"
    if note.rect is not None:
        coords = ",".join(f"{value:g}" for value in note.rect)
        location = f"（{coords}）"
    return f"第{note.page}页截图位置{location}：{note.text}"


def _find_source(directories, filename: str) -> Path:
    """在若干原件目录里找这份 PDF。找不到就把试过的路径说清楚。"""
    tried = []
    for directory in directories:
        candidate = Path(directory) / filename
        if candidate.exists():
            return candidate
        tried.append(str(candidate))
    raise FileNotFoundError("找不到原件，试过：" + "、".join(tried))


def _overrides(entry: Entry):
    """个别封面的例外格子。按学号给，不按批次索引——索引换一批就指错人。"""
    return {}


def _guard_output(out: Path) -> None:
    """拒绝写进已发布的批改目录。

    两道闸：

    1. 目录名是 ``实验<N>批改``——那是已发布产物的固定位置，重盖会改变盖章位置
       而 `verify_batch.py` 查不出来（它只查文字和分数，不查位置）。
    2. 目录已存在且非空——覆盖别人的东西需要人明确清理，不该由脚本顺手做掉。
    """
    resolved = out.resolve()
    if PUBLISHED_DIR_PATTERN.fullmatch(resolved.name):
        raise SystemExit(
            f"[FAIL] {resolved.name} 是已发布产物的目录名，拒绝写入。\n"
            "已发布的批改副本不要重盖：新模块的盖章位置更准，但会与已发布的不同，\n"
            "而 verify_batch.py 查不出位置变化。输出到别处，例如 实验<N>批改-重建。"
        )
    if resolved.exists() and any(resolved.iterdir()):
        raise SystemExit(
            f"[FAIL] 输出目录已存在且非空：{resolved}\n"
            "换个新目录；本脚本不覆盖已有的批改产物。"
        )


def _write_calibration(path: Path, workspace: Workspace, finals) -> None:
    rows = [{"sid": entry.sid, "score": final}
            for entry, final in zip(workspace.entries, finals)]
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
