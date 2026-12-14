# -*- coding: utf-8 -*-
"""度量记录区和问题与分析的篇幅、题数、表格与截图分布，供人工复核。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .extract import Report

# 两种标题都可能出现，不能只识别第一种。
RECORD_HEADERS = ("【实验记录】", "【实验步骤与结果记录】")
QA_HEADER = "【问题与分析】"

# 模板占位符：学生没删干净的提示语
PLACEHOLDERS = (
    "请在下方插入", "请删除", "待填", "[填", "此处可以插入", "此处插入", "示例结果如下",
    "具体数量以实际抓包为准", "ABC123", "以实际抓包为准", "假设抓到",
)

# 以下词只提示实验二的复核点，不直接决定扣分。
SUSPECT = ("202.192.64", "detectportal", "Data:", "IPV4_zzu", "ipv4_zzu")

QUESTION_PATTERN = re.compile(r"(?m)^\s*([1-9])\s*[、.．]")


@dataclass(frozen=True)
class ReportMetrics:
    filename: str
    sid: Optional[str]
    student: Optional[str]
    page_count: int
    record_header: Optional[str]     # 实际用的是哪个标题；None = 两个都没找到
    record_chars: int                # 记录区正文字数（去空白）
    qa_chars: int
    question_chars: Dict[str, int]
    question_count: int
    has_table21: bool
    has_table22: bool
    placeholders: Tuple[str, ...]
    suspect: Tuple[str, ...]
    record_shots: int
    qa_shots: int

    @property
    def record_is_empty(self) -> bool:
        """记录区正文不足 80 字且没有截图时，提示人工复核。"""
        return self.record_chars < 80 and self.record_shots == 0


def measure(report: Report) -> ReportMetrics:
    text = report.text
    record, header = _section(text, RECORD_HEADERS, (QA_HEADER,))
    qa = _section(text, (QA_HEADER,), ())[0]
    questions = _questions(qa)

    record_start = _page_of(report, RECORD_HEADERS)
    qa_start = _page_of(report, (QA_HEADER,))
    # 区间左闭右开：含【问题与分析】的那一页算问答区。旧实现两头都闭，
    # 同一页的截图会同时计入记录区与问答区，两边都被抬高。
    record_end = qa_start if qa_start is not None else len(report.pages) + 1
    record_shots = [
        s for s in report.shots
        if record_start is not None and record_start <= s.page < record_end
    ]
    qa_shots = [s for s in report.shots if qa_start is not None and s.page >= qa_start]

    return ReportMetrics(
        filename=report.filename,
        sid=report.sid,
        student=report.student,
        page_count=len(report.pages),
        record_header=header,
        record_chars=_char_count(record),
        qa_chars=_char_count(qa),
        question_chars={key: _char_count(value) for key, value in questions.items()},
        question_count=len(questions),
        has_table21=("表2.1" in text or "表 2.1" in text),
        has_table22=("表2.2" in text or "表 2.2" in text),
        placeholders=tuple(mark for mark in PLACEHOLDERS if mark in text),
        suspect=tuple(mark for mark in SUSPECT if mark in text),
        record_shots=len(record_shots),
        qa_shots=len(qa_shots),
    )


def measure_all(reports: Sequence[Report]) -> List[ReportMetrics]:
    return [measure(report) for report in reports]


def _section(text: str, starts: Sequence[str], ends: Sequence[str]) -> Tuple[str, Optional[str]]:
    """取两段标题之间的正文；返回 (正文, 命中的那个起始标题)。

    起始标题按顺序试，第一个找到的胜出——版式 B 的报告没有【实验记录】，
    只试一个会把整段记录区判成空白。
    """
    for header in starts:
        index = text.find(header)
        if index < 0:
            continue
        begin = index + len(header)
        end = len(text)
        for marker in ends:
            found = text.find(marker, begin)
            if 0 <= found < end:
                end = found
        return text[begin:end], header
    return "", None


def _questions(qa: str) -> Dict[str, str]:
    matches = list(QUESTION_PATTERN.finditer(qa))
    out: Dict[str, str] = {}
    for position, match in enumerate(matches):
        stop = matches[position + 1].start() if position + 1 < len(matches) else len(qa)
        out[match.group(1)] = qa[match.end():stop].strip()
    return out


def _page_of(report: Report, headers: Sequence[str]) -> Optional[int]:
    for number, page in enumerate(report.pages, start=1):
        if any(header in page for header in headers):
            return number
    return None


def _char_count(text: str) -> int:
    return len(re.sub(r"\s+", "", text))
