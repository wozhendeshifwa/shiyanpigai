# -*- coding: utf-8 -*-
"""把各批次的批改草稿翻译成 :class:`scripts.score.Review`。

实验二使用字符串枚举，实验三使用带符号的分值。两种批改草稿共用评分规则。
"""
from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

from .score import Review


# --- lab 2：字符串枚举，4 题固定，带 tables ---------------------------------

LAB2_QUESTIONS = ("q1", "q2", "q3", "q4")


def from_lab2(records: Sequence[Dict[str, Any]]) -> List[Review]:
    """`reviews_part1.json` / `reviews_part2.json` 的记录。"""
    reviews = []
    for record in records:
        reviews.append(
            Review(
                report_id=str(record["index"]),
                record_level=record["record_level"],
                questions=tuple(record[key] for key in LAB2_QUESTIONS),
                layout=record["layout"],
                excellent=bool(record["excellent"]),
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


def from_lab3(drafts: Sequence[Dict[str, Any]]) -> List[Review]:
    """`复核草稿/NNN.json` 的草稿。

    `tables` 恒为 None：lab 3 的批改人已把表缺项折进题分，再让模块施加
    「表缺项至少偏简」会双重扣分。
    """
    reviews = []
    for draft in drafts:
        questions = []
        for index, points in enumerate(draft["questions"]):
            if points not in _TO_QUESTION:
                # 交给 score() 统一报错不划算：这里丢掉的是题号的定位信息。
                raise ValueError(
                    f"{draft['id']:03d} questions[{index}]={points!r} 不在 "
                    f"{sorted(_TO_QUESTION)}"
                )
            questions.append(_TO_QUESTION[points])
        record = draft["record"]
        if record not in _TO_RECORD:
            raise ValueError(
                f"{draft['id']:03d} record={record!r} 不在 {sorted(_TO_RECORD)}"
            )
        if draft["layout"] not in (0, 5):
            raise ValueError(f"{draft['id']:03d} layout={draft['layout']!r} 不是 0 或 5")
        reviews.append(
            Review(
                report_id=f"{draft['id']:03d}",
                record_level=_TO_RECORD[record],
                questions=tuple(questions),
                layout="tidy" if draft["layout"] == 5 else "untidy",
                excellent=draft["detail"] == 10,
                tables=None,
            )
        )
    return reviews


def to_lab3_points(review: Review) -> Tuple[List[int], int, int, int]:
    """把 Review 念回 lab 3 的方言：(questions, record, layout, detail)。"""
    questions = [LAB3_QUESTION_POINTS[level] for level in review.questions]
    record = LAB3_RECORD_POINTS[review.record_level]
    layout = 5 if review.layout == "tidy" else 0
    detail = 10 if review.excellent else 0
    return questions, record, layout, detail
