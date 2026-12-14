# -*- coding: utf-8 -*-
"""批次检查：给定一批提交与成绩单，产出 findings。

这是 `verify_batch.py` 的全部判定逻辑，但它是**纯函数**：不读文件、不 print、
不退出。文件系统在 `scripts/batchio.py`，退出码在 CLI。

这么切是为了可测：一份"批次"和一份"成绩单"都是普通值，两个都能在内存里造出来。
"""
from __future__ import annotations

import math
import statistics
from fractions import Fraction
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence

from .gradebook import SID_PATTERN
from .score import (
    CEILING, DEFAULT_TARGET, FLASH_MODEL, FLOOR, PLUS_MODEL, TARGET_TOLERANCE, combine_scores,
)

ERROR, WARNING, INFO = "error", "warning", "info"


@dataclass(frozen=True)
class CoverFacts:
    """批改副本首页能读到的事实。

    读不出来的项是 ``None``，不是 ``False`` 或 ``0``——「看不到」和「确认没有」
    是两件事，混成一个值会让检查撒谎。
    """

    has_comment: bool
    has_signature: bool
    final_score: Optional[int]      # 「最终得分：N」那个数
    printed_score: Optional[int]    # 封面「分数」格里的红字
    page_count: Optional[int] = None


@dataclass(frozen=True)
class Submission:
    """一份提交，以及它对应的批改副本（没有则为 None）。"""

    filename: str
    sid: Optional[str]
    experiment_no: Optional[int]
    graded: Optional[CoverFacts]
    original_pages: Optional[int] = None   # 原件的页数，用于确认批改没吞页

    @property
    def stem(self) -> str:
        return self.filename[:-4] if self.filename.lower().endswith(".pdf") else self.filename


@dataclass(frozen=True)
class Gradebook:
    """成绩单：实验号 → 学号 → 分数。"""

    by_experiment: Mapping[int, Mapping[str, int]] = field(default_factory=dict)

    def scores(self, experiment: int) -> Mapping[str, int]:
        return self.by_experiment.get(experiment, {})


@dataclass(frozen=True)
class Finding:
    kind: str
    severity: str
    subject: Optional[str]      # 学号；解析不出时 None
    message: str
    context: Optional[str] = None   # 文件名，供人定位

    def __str__(self) -> str:
        tag = {ERROR: "[FAIL]", WARNING: "[WARN]", INFO: "[INFO]"}[self.severity]
        where = f" ({self.context})" if self.context else ""
        return f"{tag} {self.message}{where}"


def validate_mean_bounds(target: float, tolerance: float) -> None:
    if not math.isfinite(target):
        raise ValueError("目标均值必须是有限数")
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("容差必须是非负有限数")


def audit(
    batch: Sequence[Submission],
    gradebook: Gradebook,
    *,
    experiment: int,
    target: float = DEFAULT_TARGET,
    tolerance: float = TARGET_TOLERANCE,
    graded_filenames: Optional[Sequence[str]] = None,
    round_results: Optional[Sequence[object]] = None,
) -> List[Finding]:
    """检查一批批改产物。

    :param batch: 提交及其批改副本的事实。
    :param gradebook: 成绩单。
    :param experiment: 第几个实验（1-6）。
    :param target: 整批目标均值。
    :param tolerance: 本批均值与目标的允许偏差，含边界。
    :param graded_filenames: 批改目录里的全部文件名，用于发现"批改了但没有提交"。
        给 ``None`` 则跳过这项检查。
    :param round_results: 双轮结果的逐份记录。仅历史校准批次传 None。
    :raises ValueError: 实验号越界，或批次为空。
    """
    if round_results is None:
        validate_mean_bounds(target, tolerance)
        bounds = FLOOR, CEILING
    else:
        bounds = 0, 100
    if not 1 <= experiment <= 6:
        raise ValueError(f"实验号必须在 1-6，收到 {experiment}")
    if not batch:
        raise ValueError("没有可检查的报告")

    findings: List[Finding] = []
    sheet = gradebook.scores(experiment)

    # --- 逐份检查 -------------------------------------------------------
    by_sid: Dict[str, List[str]] = {}
    parsed = 0
    for submission in batch:
        sid = submission.sid
        if sid is None:
            findings.append(Finding(
                kind="unparsed_filename", severity=ERROR, subject=None,
                message="文件名解析不出学号，未纳入检查", context=submission.filename,
            ))
            continue
        parsed += 1
        by_sid.setdefault(sid, []).append(submission.filename)

        if submission.experiment_no is not None and submission.experiment_no != experiment:
            findings.append(Finding(
                kind="experiment_mismatch", severity=ERROR, subject=sid,
                message=f"文件名写的是实验{submission.experiment_no}，本次检查实验{experiment}",
                context=submission.filename,
            ))

        if submission.graded is None:
            findings.append(Finding(
                kind="missing_graded", severity=ERROR, subject=sid,
                message="缺少批改副本", context=submission.stem + "_批改.pdf",
            ))
            continue

        findings.extend(_check_cover(submission, sid, bounds))

    # --- 重复学号 -------------------------------------------------------
    for sid, filenames in sorted(by_sid.items()):
        if len(filenames) > 1:
            findings.append(Finding(
                kind="duplicate", severity=ERROR, subject=sid,
                message=f"同一学号出现 {len(filenames)} 次：" + "、".join(filenames),
                context=None,
            ))

    # --- 与成绩单对账 ---------------------------------------------------
    submitters = {s.sid: s for s in batch if s.sid is not None}
    submitter_scores: List[int] = []
    for sid, submission in sorted(submitters.items()):
        if sid not in sheet:
            findings.append(Finding(
                kind="missing_in_gradebook", severity=ERROR, subject=sid,
                message="成绩单里没有这个学号", context=submission.filename,
            ))
            continue
        published = sheet[sid]
        submitter_scores.append(published)
        pdf_score = submission.graded.final_score if submission.graded else None
        if pdf_score is not None and pdf_score != published:
            findings.append(Finding(
                kind="score_mismatch", severity=ERROR, subject=sid,
                message=f"分数不一致：成绩单={published} PDF={pdf_score}",
                context=submission.filename,
            ))

    # 双轮批次逐份复算合分。仅历史批次按本批提交者核对校准均值。
    if round_results is not None:
        findings.extend(_check_rounds(round_results, submitters, sheet))
    elif submitter_scores:
        mean = statistics.mean(submitter_scores)
        # 用整数总分和输入参数的十进制值比较，避免小数边界因浮点舍入被拒绝。
        exact_mean = Fraction(sum(submitter_scores), len(submitter_scores))
        if abs(exact_mean - Fraction(str(target))) > Fraction(str(tolerance)):
            findings.append(Finding(
                kind="mean_off_target", severity=ERROR, subject=None,
                message=f"本批（{len(submitter_scores)} 人）平均分 {mean:.2f}，"
                        f"偏离目标 {target} 超过 ±{tolerance}",
            ))

    # --- 整列均值：观察值，不参与判定 -----------------------------------
    column = [value for value in sheet.values() if isinstance(value, (int, float))]
    if column:
        column_mean = statistics.mean(column)
        findings.append(Finding(
            kind="column_mean", severity=INFO, subject=None,
            message=f"成绩单该列 {len(column)} 个分数，均值 {column_mean:.2f}"
                    + ("" if not submitter_scores else
                       f"（本批提交者 {len(submitter_scores)} 人）"),
        ))
    else:
        findings.append(Finding(
            kind="empty_column", severity=ERROR, subject=None,
            message=f"成绩单实验{experiment}列没有任何分数",
        ))

    # --- 反向：批改了但没有提交 -----------------------------------------
    if graded_filenames is not None:
        expected = {s.stem + "_批改.pdf" for s in batch if s.sid is not None}
        for name in sorted(set(graded_filenames) - expected):
            findings.append(Finding(
                kind="orphan_graded", severity=WARNING, subject=None,
                message="有批改副本但没有对应提交（补批会触发，需确认是否串批次）",
                context=name,
            ))

    return findings


def _check_rounds(
    rows: Sequence[object], submitters: Mapping[str, Submission], sheet: Mapping[str, int],
) -> List[Finding]:
    found = []
    seen = set()
    for number, row in enumerate(rows, start=1):
        where = f"双轮结果第 {number} 条"
        if not isinstance(row, dict):
            found.append(Finding("invalid_round", ERROR, None, "双轮记录应为对象", where))
            continue
        sid = row.get("sid")
        if not isinstance(sid, str) or not SID_PATTERN.fullmatch(sid):
            found.append(Finding("invalid_round_sid", ERROR, None, "双轮结果缺少有效学号", where))
            continue
        if sid in seen:
            found.append(Finding("duplicate_round", ERROR, sid, "双轮结果中学号重复", where))
            continue
        seen.add(sid)
        if sid not in submitters:
            found.append(Finding("orphan_round", ERROR, sid, "双轮结果没有对应提交", where))
            continue
        submission = submitters[sid]
        try:
            final = combine_scores(row[FLASH_MODEL], row[PLUS_MODEL])
        except (KeyError, ValueError) as error:
            found.append(Finding("invalid_round", ERROR, sid, f"双轮分数无效：{error}", where))
            continue
        if type(row.get("score")) is not int or row["score"] != final:
            found.append(Finding("round_result_mismatch", ERROR, sid,
                                 f"双轮结果里的最终得分应为 {final}", where))
        if submission.graded and submission.graded.final_score != final:
            found.append(Finding("round_pdf_mismatch", ERROR, sid,
                                 f"PDF 与双轮复算得分 {final} 不一致", submission.filename))
        if sid in sheet and sheet[sid] != final:
            found.append(Finding("round_gradebook_mismatch", ERROR, sid,
                                 f"成绩单与双轮复算得分 {final} 不一致", submission.filename))
    for sid in sorted(submitters.keys() - seen):
        found.append(Finding("missing_round", ERROR, sid, "提交缺少双轮结果", submitters[sid].filename))
    return found


def _check_cover(submission: Submission, sid: str, bounds: tuple[int, int]) -> List[Finding]:
    facts = submission.graded
    assert facts is not None
    found: List[Finding] = []

    if not facts.has_comment:
        found.append(Finding("missing_comment", ERROR, sid, "首页缺「批改意见」", submission.filename))
    if not facts.has_signature:
        found.append(Finding("missing_signature", ERROR, sid, "首页缺教师签名", submission.filename))

    # 批改只应在首页加标记，不该改变页数。原件页数未知时这条无从判起。
    if (
        submission.original_pages is not None
        and facts.page_count is not None
        and facts.page_count != submission.original_pages
    ):
        found.append(Finding(
            "page_count_changed", ERROR, sid,
            f"页数从 {submission.original_pages} 变成 {facts.page_count}，原件可能被改写",
            submission.filename,
        ))

    if facts.final_score is None:
        found.append(Finding("missing_score", ERROR, sid, "首页读不到「最终得分」", submission.filename))
    else:
        low, high = bounds
        if not low <= facts.final_score <= high:
            found.append(Finding(
                "score_out_of_range", ERROR, sid,
                f"分数 {facts.final_score} 不在 [{low}, {high}]", submission.filename,
            ))
        if facts.printed_score is None:
            found.append(Finding(
                "score_glyph_unreadable", WARNING, sid,
                "封面「分数」格读不到红字，无法核实印刷分与批改意见是否一致",
                submission.filename,
            ))
        elif facts.printed_score != facts.final_score:
            found.append(Finding(
                "score_glyph_mismatch", ERROR, sid,
                f"封面印的分数 {facts.printed_score} 与批改意见里的 {facts.final_score} 不一致",
                submission.filename,
            ))
    return found


def summarise(findings: Sequence[Finding]) -> Dict[str, int]:
    """按 severity 计数，供 CLI 决定退出码与打印摘要。"""
    counts = {ERROR: 0, WARNING: 0, INFO: 0}
    for finding in findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
    return counts
