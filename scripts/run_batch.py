#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跑一个批次：读工作区 → 算分 → 盖章 → 写双轮结果。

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
import statistics
import sys
from pathlib import Path

import pymupdf

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.batchio import ROUND_RESULTS
from scripts.cover import CoverMarks, StampError, stamp
from scripts.review_packet import input_digest
from scripts.score import FLASH_MODEL, PLUS_MODEL, combine_scores, raw_score
from scripts.workspace import Entry, Note, WorkspaceError, load_rounds

# 已发布产物的目录名：实验1批改、实验2批改…
PUBLISHED_DIR_PATTERN = re.compile(r"实验\s*[1-6]\s*批改")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="跑一个批次：算分 + 盖章 + 写双轮结果")
    parser.add_argument("--workspace", required=True, type=Path, help="含 清点.json 与 复核草稿/")
    parser.add_argument("--source", required=True, type=Path, nargs="+",
                        help="原件 PDF 目录，可传多个班级和补批目录")
    parser.add_argument("--out", required=True, type=Path, help="输出目录（必须是新目录或空目录）")
    parser.add_argument("--signature", type=Path, help="手写签名 PNG")
    parser.add_argument("--apply", action="store_true", help="写入新的批改目录")
    args = parser.parse_args(argv)

    try:
        flash, plus = load_rounds(args.workspace)
    except WorkspaceError as error:
        print(f"[FAIL] 工作区不可用：{error}", file=sys.stderr)
        return 2

    rows = []
    for entry, first, second in zip(plus.entries, flash.reviews, plus.reviews, strict=True):
        a, b = raw_score(first), raw_score(second)
        rows.append({"sid": entry.sid, FLASH_MODEL: a, PLUS_MODEL: b, "score": combine_scores(a, b)})
    mean = statistics.mean(row["score"] for row in rows)
    print(f"批次 {len(rows)} 份 · 双轮合分均值 {mean:.2f}（仅供观察）")

    # 开始写盘前确认所有原件都只有一个来源，避免把反馈写到错误的副本上。
    try:
        sources = [_find_source(args.source, entry.filename) for entry in plus.entries]
        for entry, review, source in zip(plus.entries, plus.reviews, sources, strict=True):
            current = input_digest(plus.root, entry.id, len(review.questions), source, entry.pages)
            if current != entry.input_digest:
                raise ValueError(f"{entry.id:03d} 原件或复核材料已变更，请重新核对两轮草稿")
    except (ValueError, OSError) as error:
        print(f"[FAIL] {error}", file=sys.stderr)
        return 1

    if args.apply:
        _guard_output(args.out)
        args.out.mkdir(parents=True, exist_ok=True)

    failures = []
    written = 0
    for entry, row, source in zip(plus.entries, rows, sources, strict=True):
        try:
            with pymupdf.open(source) as document:
                if document.page_count != entry.pages:
                    raise StampError("原件页数与清点不一致")
                _render(document, args, entry, row)
                if args.apply:
                    target = args.out / (Path(entry.filename).stem + "_批改.pdf")
                    document.save(target, garbage=3, deflate=True)
                    written += 1
        except (StampError, FileNotFoundError) as error:
            failures.append((entry.label, str(error)))

    if args.apply and not failures:
        (args.out / ROUND_RESULTS).write_text(
            json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"写出 {written} 份批改副本、{ROUND_RESULTS} → {args.out}")
    elif args.apply:
        print(f"[FAIL] 批次未完成，已写出 {written} 份副本，未生成双轮结果。")
    else:
        print(f"干跑：共 {len(rows)} 份，其中 {len(failures)} 份失败。加 --apply 才写盘。")

    for label, message in failures:
        print(f"  [FAIL] {label} {message}")
    return 1 if failures else 0


def _render(document: pymupdf.Document, args, entry: Entry, row: dict) -> None:
    from scripts.notes import add_notes

    # 先写正文批注：它可能因为放不下而需要回写到封面批改意见里。
    note_report = add_notes(document, entry.notes)
    comment = list(entry.comment_lines)
    # 反馈沿用第二轮。合分改变其总分时，在封面说明差额。
    if row["score"] != row[PLUS_MODEL]:
        comment.append(f"两轮分别为{row[FLASH_MODEL]}分和{row[PLUS_MODEL]}分，取平均后四舍五入。")
    # 注释序号指回原草稿，不按页码或文字匹配，同页多条也能取到各自的坐标。
    comment.extend(_cover_feedback(entry.notes[index]) for _, index in note_report.annotations)

    marks = CoverMarks(
        score=row["score"],
        signature_png=str(args.signature) if args.signature else None,
        comment=tuple(comment) if comment else None,
    )
    stamp(document, marks, report_id=entry.sid)


def _cover_feedback(note: Note) -> str:
    location = "未提供"
    if note.rect is not None:
        coords = ",".join(f"{value:g}" for value in note.rect)
        location = f"（{coords}）"
    return f"第{note.page}页截图位置{location}：{note.text}"


def _find_source(directories, filename: str) -> Path:
    matches = set()
    for directory in directories:
        root = Path(directory).resolve()
        source = (root / filename).resolve()
        if source.parent != root:
            raise ValueError(f"原件不在指定提交目录中：{filename}")
        if source.is_file():
            matches.add(source)
    if not matches:
        raise FileNotFoundError(f"找不到原件：{filename}")
    if len(matches) > 1:
        raise ValueError(f"多个提交目录存在同名原件：{filename}")
    return matches.pop()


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


if __name__ == "__main__":
    sys.exit(main())
