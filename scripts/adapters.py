# -*- coding: utf-8 -*-
"""把各批次的批改草稿翻译成 :class:`scripts.score.Review`。

实验二使用字符串枚举，实验三使用带符号的分值。两种批改草稿共用评分规则。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence, Tuple

from .score import Review, ReviewError


# --- lab 2：字符串枚举，4 题固定，带 tables ---------------------------------

LAB2_QUESTIONS = ("q1", "q2", "q3", "q4")


def from_lab2(records: Sequence[Dict[str, Any]]) -> List[Review]:
    """`reviews_part1.json` / `reviews_part2.json` 的记录。"""
    reviews = []
    for record in records:
        if not isinstance(record.get("excellent"), bool):
            raise ReviewError("excellent 应为布尔值")
        reviews.append(
            Review(
                report_id=str(record["index"]),
                record_level=record["record_level"],
                questions=tuple(record[key] for key in LAB2_QUESTIONS),
                layout=record["layout"],
                excellent=record["excellent"],
                tables=record.get("tables"),
            )
        )
    return reviews


# --- lab 3：带符号的分数值，5 题，无 tables ---------------------------------

# 反向映射，供 audit / 调试把 Review 念回批改草稿的方言。
LAB3_QUESTION_POINTS = {"ok": 0, "minor": -2, "wrong": -4, "missing": -5}
LAB3_RECORD_POINTS = {"full": 0, "brief": -2, "template": -6, "empty": -10}

_TO_QUESTION = {points: level for level, points in LAB3_QUESTION_POINTS.items()}
_TO_RECORD = {points: level for level, points in LAB3_RECORD_POINTS.items()}


def from_lab3_draft(draft: Mapping[str, Any], *, label: str | None = None) -> Review:
    """校验单份带分值的草稿，并将同份草稿中的字段错误一起报告。"""
    number = draft.get("id")
    if type(number) is not int or not 0 <= number <= 999:
        raise ReviewError("草稿 id 应能对应三位草稿编号")
    label = label or f"{number:03d}"
    problems = []
    questions = draft.get("questions")
    if not isinstance(questions, list) or not questions:
        problems.append(f"{label} questions 应为非空数组")
    else:
        for index, value in enumerate(questions):
            if type(value) is not int or value not in _TO_QUESTION:
                problems.append(f"{label} questions[{index}] 不在 {sorted(_TO_QUESTION)}")

    for field, levels in (
        ("record", _TO_RECORD), ("layout", (0, 5)), ("detail", (0, 10)),
    ):
        value = draft.get(field)
        if type(value) is not int or value not in levels:
            problems.append(f"{label} {field} 不在 {sorted(levels)}")
    if problems:
        raise ReviewError("\n".join(problems))

    # 表格缺项已折入题分，避免再次扣分。
    return Review(
        report_id=label,
        record_level=_TO_RECORD[draft["record"]],
        questions=tuple(_TO_QUESTION[points] for points in draft["questions"]),
        layout="tidy" if draft["layout"] == 5 else "untidy",
        excellent=draft["detail"] == 10,
        tables=None,
    )


def from_lab3(drafts: Sequence[Dict[str, Any]]) -> List[Review]:
    return [from_lab3_draft(draft) for draft in drafts]


def to_lab3_points(review: Review) -> Tuple[List[int], int, int, int]:
    """把 Review 念回 lab 3 的方言：(questions, record, layout, detail)。"""
    questions = [LAB3_QUESTION_POINTS[level] for level in review.questions]
    record = LAB3_RECORD_POINTS[review.record_level]
    layout = 5 if review.layout == "tidy" else 0
    detail = 10 if review.excellent else 0
    return questions, record, layout, detail
