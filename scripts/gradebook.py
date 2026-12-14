# -*- coding: utf-8 -*-
"""成绩单读写。实验一至六使用活动表的 C 至 H 列。

读取单元格值，不计算公式。openpyxl 保存后会丢失公式的缓存值，
此时 data_only=True 读到的是 None。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, Mapping

COLUMN_BY_EXPERIMENT = {1: 3, 2: 4, 3: 5, 4: 6, 5: 7, 6: 8}
FIRST_DATA_ROW = 3
SID_PATTERN = re.compile(r"^\d{12}$")


@dataclass
class WriteResult:
    updated: int = 0
    missing: list = field(default_factory=list)      # 分数里给了但成绩单没有的学号
    rows: Dict[str, int] = field(default_factory=dict)   # 学号 → 行号


def write_scores(
    xlsx_path: str, experiment: int, scores: Mapping[str, int], *, apply: bool = True
) -> WriteResult:
    """把 ``scores`` 写进 ``experiment`` 那一列。

    :param apply: False 只算不写（干跑）。
    :raises ValueError: 实验号越界。
    """
    if experiment not in COLUMN_BY_EXPERIMENT:
        raise ValueError(f"实验号必须在 1-6，收到 {experiment}")
    column = COLUMN_BY_EXPERIMENT[experiment]

    import openpyxl

    workbook = openpyxl.load_workbook(xlsx_path)
    sheet = workbook.active
    if sheet is None:
        workbook.close()
        raise ValueError("成绩单缺少活动表")
    remaining = dict(scores)
    result = WriteResult()

    for number, row in enumerate(sheet.iter_rows(min_row=FIRST_DATA_ROW), start=FIRST_DATA_ROW):
        cell = row[0]
        sid = str(cell.value).strip() if cell.value is not None else ""
        if not SID_PATTERN.fullmatch(sid):
            continue
        if sid not in remaining:
            continue
        sheet.cell(row=number, column=column, value=remaining.pop(sid))
        result.updated += 1
        result.rows[sid] = number

    result.missing = sorted(remaining)

    if apply:
        workbook.save(xlsx_path)
    workbook.close()
    return result


def read_columns(
    xlsx_path: str, experiments: Iterable[int], *, require_integers: bool = False
) -> Dict[int, Dict[str, int]]:
    """读取指定实验并保留最后一个有效分数。对账时拒绝小数，普通读取沿用截断规则。"""
    import openpyxl

    workbook = openpyxl.load_workbook(xlsx_path, data_only=True)
    try:
        indices = {n: COLUMN_BY_EXPERIMENT[n] - 1 for n in experiments}
        if not indices:
            return {}
        scores: Dict[int, Dict[str, int]] = {n: {} for n in indices}
        sheet = workbook.active
        if sheet is None:
            raise ValueError("成绩单缺少活动表")
        for row in sheet.iter_rows(min_row=FIRST_DATA_ROW, values_only=True):
            if not row or row[0] is None:
                continue
            sid = str(row[0]).strip()
            if not SID_PATTERN.fullmatch(sid):
                continue
            for experiment, index in indices.items():
                value = row[index] if index < len(row) else None
                if isinstance(value, (int, float)):
                    if require_integers and (isinstance(value, bool) or value != int(value)):
                        raise ValueError(f"实验{experiment}列含非整数成绩，无法对账")
                    scores[experiment][sid] = int(value)
        return scores
    finally:
        workbook.close()


def read_column(xlsx_path: str, experiment: int) -> Dict[str, int]:
    """读某一列已有的分数（只认数字）。"""
    if experiment not in COLUMN_BY_EXPERIMENT:  # 单列入口在打开文件前就报错
        raise KeyError(experiment)
    return read_columns(xlsx_path, (experiment,))[experiment]
