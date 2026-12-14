# -*- coding: utf-8 -*-
"""批次的文件系统 adapter：把目录读成 `scripts.audit` 认的值。

PDF 读取集中在这里，`audit.py` 因此保持纯函数。红墨判定带容差，实测依据写在
`_is_red_ink` 上方。
"""
from __future__ import annotations

import glob
import json
import os
import re
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from . import gradebook
from .audit import CoverFacts, Gradebook, Submission

# 保留批次读取入口原有的成绩单常量。
COLUMN_BY_EXPERIMENT = gradebook.COLUMN_BY_EXPERIMENT
FIRST_DATA_ROW = gradebook.FIRST_DATA_ROW

# 文件名里的实验号：「学号_姓名_实验N报告.pdf」，分隔符有 _ 和 - 两种
# 同时支持下划线和短横线。
NAME_PATTERN = re.compile(r"^(\d{12})[_-](.+?)[_-]实验\s*(\d+)")
SCORE_PATTERN = re.compile(r"最终得分\s*[：:]\s*(\d+)(?!\d|[.．]\d)")
SIGNATURE_NAME = "徐海燕"
COMMENT_HEADER = "批改意见"
ROUND_RESULTS = "双轮结果.json"


def unique_fields(pairs):
    """避免同一 JSON 对象的后一个值悄悄覆盖前一个值。"""
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("JSON 中字段重复")
    return row


def read_round_results(graded_dir: str) -> list[object]:
    path = Path(graded_dir) / ROUND_RESULTS
    try:
        rows = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
    except (OSError, ValueError, RecursionError) as error:
        raise ValueError(f"{ROUND_RESULTS} 缺失或内容无效，请检查文件和重复字段") from error
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{ROUND_RESULTS} 应为非空数组")
    return rows


def _is_red_ink(color: int) -> bool:
    """封面红字判定。

    各批用的红不一样：实验一、二是 #ff0000，实验三是 #c20000（实测）。
    精确匹配 #ff0000 在实验三命中 0/97，所以按「偏红」判定而不是等值比较。
    """
    red, green, blue = (color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF
    return red > 120 and green < 90 and blue < 90


def read_cover(path: str) -> CoverFacts:
    """读一份批改副本的首页。"""
    import pymupdf

    document = pymupdf.open(path)
    try:
        page = document[0]
        text = page.get_text("text")
        if not isinstance(text, str):
            raise TypeError("PDF 封面文字格式异常")
        printed = _read_printed_score(page)
        return CoverFacts(
            has_comment=COMMENT_HEADER in text,
            has_signature=SIGNATURE_NAME in text,
            final_score=_final_score(text),
            printed_score=printed,
            page_count=document.page_count,
        )
    finally:
        document.close()


def _final_score(text: str) -> Optional[int]:
    """优先读取末尾独立的正式分数行，保留旧版行内写法。"""
    for line in reversed(text.splitlines()):
        match = SCORE_PATTERN.fullmatch(line.strip())
        if match:
            return int(match.group(1))
    inline = SCORE_PATTERN.search(text)
    return int(inline.group(1)) if inline else None


def _read_printed_score(page) -> Optional[int]:
    """封面「分数」格那枚红字：偏红、≥14pt、纯数字（各批实测恰好一个）。"""
    candidates = set()
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                text = span["text"].strip()
                if (
                    text.isdigit()
                    and len(text) <= 3
                    and span["size"] >= 14
                    and _is_red_ink(span["color"])
                ):
                    candidates.add(int(text))
    # 多于一个说明这一页还有别的红数字，不猜。
    return candidates.pop() if len(candidates) == 1 else None


def read_submissions(submitted_dirs: Sequence[str], graded_dir: str) -> List[Submission]:
    """把若干提交目录 + 一个批改目录读成 `Submission` 列表。

    多个提交目录用于「5 班 + 6 班 + 补批」这种情形，按文件名合并。
    """
    graded_index = {
        os.path.basename(path): path for path in glob.glob(os.path.join(graded_dir, "*.pdf"))
    }

    submissions: List[Submission] = []
    for directory in submitted_dirs:
        for path in sorted(glob.glob(os.path.join(directory, "*.pdf"))):
            filename = os.path.basename(path)
            match = NAME_PATTERN.match(filename)
            sid = match.group(1) if match else None
            experiment_no = int(match.group(3)) if match else None
            stem = os.path.splitext(filename)[0]
            graded_path = graded_index.get(stem + "_批改.pdf")
            submissions.append(
                Submission(
                    filename=filename,
                    sid=sid,
                    experiment_no=experiment_no,
                    graded=read_cover(graded_path) if graded_path else None,
                    original_pages=_page_count(path),
                )
            )
    return submissions


def _page_count(path: str) -> Optional[int]:
    import pymupdf

    document = pymupdf.open(path)
    try:
        return document.page_count
    finally:
        document.close()


def graded_filenames(graded_dir: str) -> List[str]:
    return sorted(os.path.basename(path) for path in glob.glob(os.path.join(graded_dir, "*.pdf")))


def read_gradebook(
    xlsx_path: str, experiments: Iterable[int] = range(1, 7), *, require_integers: bool = False,
) -> Gradebook:
    """读取批次校验所需的实验列。"""
    columns = gradebook.read_columns(xlsx_path, experiments, require_integers=require_integers)
    return Gradebook(by_experiment=columns)
