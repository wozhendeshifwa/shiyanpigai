# -*- coding: utf-8 -*-
"""统计记录区共用语句。出现频率供人工识别模板参考，不能据此判定作者或扣分。"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import List, Sequence

from .extract import Report
from .metrics import QA_HEADER, RECORD_HEADERS, _section

# 同一句话在至少四份不同报告中出现时，标记为共用文本。
SHARED_THRESHOLD = 4

MIN_SENTENCE_CHARS = 12
NUMERIC_MARK = re.compile(r"(帧|No\.|Frame|端口|stream|Stream|条|个)[^\n]{0,6}\d")


@dataclass(frozen=True)
class Novelty:
    filename: str
    sid: str | None
    student: str | None
    record_chars: int
    shared_chars: int
    unique_chars: int
    unique_pct: int
    numeric_marks: int


def analyse(reports: Sequence[Report]) -> List[Novelty]:
    """逐份统计达到共享阈值的语句和其余语句所占字数。"""
    per_report = []
    document_frequency: Counter = Counter()

    for report in reports:
        record, _ = _section(report.text, RECORD_HEADERS, (QA_HEADER,))
        sentences = _sentences(record)
        per_report.append((sentences, len(NUMERIC_MARK.findall(record))))
        for sentence in set(sentences):
            document_frequency[sentence] += 1

    results: List[Novelty] = []
    for report, (sentences, numeric_marks) in zip(reports, per_report, strict=True):
        total = sum(len(s) for s in sentences)
        shared = sum(len(s) for s in sentences if document_frequency[s] >= SHARED_THRESHOLD)
        unique = total - shared
        results.append(
            Novelty(
                filename=report.filename,
                sid=report.sid,
                student=report.student,
                record_chars=total,
                shared_chars=shared,
                unique_chars=unique,
                unique_pct=round(100 * unique / total) if total else 0,
                numeric_marks=numeric_marks,
            )
        )
    return results


def boilerplate(reports: Sequence[Report], minimum: int = 20) -> List[str]:
    """出现在至少 ``minimum`` 份报告里的句子——模板本体。"""
    frequency: Counter = Counter()
    for report in reports:
        record, _ = _section(report.text, RECORD_HEADERS, (QA_HEADER,))
        for sentence in set(_sentences(record)):
            frequency[sentence] += 1
    return [sentence for sentence, count in frequency.most_common() if count >= minimum]


def _sentences(text: str) -> List[str]:
    """切成句子，去掉过短的碎片。"""
    text = re.sub(r"[ \t]+", "", text)
    text = text.replace("《计算机网络》实验报告", "")
    out = []
    for part in re.split(r"[。；\n]", text):
        cleaned = re.sub(r"[\s，,、]", "", part)
        if len(cleaned) >= MIN_SENTENCE_CHARS:
            out.append(cleaned)
    return out
