# -*- coding: utf-8 -*-
"""新批次分别按细则求两轮原始分，逐份合并。旧批次的 score() 只用于历史复算。

评分细则见 docs/grading/lab-reports.md。各格式的批改草稿由 scripts.adapters 转成 Review。

历史校准的约定
--------------
1. ``len(scores) == len(reviews)``，顺序即输入顺序。
2. 每个分数是 ``[70, 95]`` 内的整数。
3. 均值尽量贴住目标，与目标相差不超过 0.5（``docs/grading/lab-reports.md`` 的
   校验容差）。做不到更近是结构性的：原始分相同的报告最终分必然相同，一批
   分数之和因此按「并列组大小」跳变，目标总和可能落在两档之间。实际偏差报在
   ``params["target_delta"]`` 里，别用 0.02 这种假设去断言。
4. 映射单调，原始分相同的报告得到相同的最终分。
5. 确定性：同一输入两次调用结果相同。
6. 原始分无界；``[70, 95]`` 只约束最终分。
7. 只有一份报告时，输出恒为目标均值（不做批次校准）。

第 7 条是数学上唯一自洽的结果，但它很安静：不要对单份报告调用 :func:`score`
来做「批改」，那只说明批次只有一个人。
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import List, Sequence, Tuple, TypedDict

# --- 评分细则（docs/grading/lab-reports.md「评分细则」「执行口径」）-----------

BASE = 85                                        # 完整合格的基准分
FLASH_MODEL = "qwen3.6-flash"
PLUS_MODEL = "qwen3.7-plus"
MAX_AVERAGE_GAP = 5
RECORD_DEDUCTION = {"full": 0, "brief": 2, "template": 6, "empty": 10}
QUESTION_DEDUCTION = {"ok": 0, "minor": 2, "wrong": 4, "missing": 5}
LAYOUT_BONUS = 5                                 # 排版整齐
EXCELLENT_BONUS = 10                             # 分析详细、截图清晰
FLOOR, CEILING = 70, 95

REPORT_LEVELS = frozenset(RECORD_DEDUCTION)
QUESTION_LEVELS = frozenset(QUESTION_DEDUCTION)
LAYOUT_LEVELS = frozenset({"tidy", "untidy"})
TABLE_LEVELS = frozenset({"complete", "partial"})

DEFAULT_TARGET = 91.0
# 并列组使校准后的均值只能按组变动。
TARGET_TOLERANCE = 0.5


@dataclass(frozen=True)
class Review:
    """一份报告的批改结论，已脱离具体批改格式。"""

    report_id: str
    record_level: str                      # full | brief | template | empty
    questions: Tuple[str, ...]             # 变长；ok | minor | wrong | missing
    layout: str                            # tidy | untidy
    excellent: bool
    tables: str | None = None              # complete | partial | None（未知，跳过该规则）


class ReviewError(ValueError):
    """一批草稿里有不合法的项；消息里列出全部问题。"""


def combine_scores(flash: int, plus: int) -> int:
    """合并同一份报告的两个百分制原始分。差五分仍取均值，半分向上取整。"""
    for model, value in ((FLASH_MODEL, flash), (PLUS_MODEL, plus)):
        if type(value) is not int or not 0 <= value <= 100:
            raise ReviewError(f"{model} 的分数必须是 0 至 100 的整数")
    if abs(flash - plus) > MAX_AVERAGE_GAP:
        return plus
    return (flash + plus + 1) // 2


def _validate(reviews: Sequence[Review]) -> None:
    problems: List[str] = []
    for review in reviews:
        rid = getattr(review, "report_id", None) or "<无标识>"
        if not isinstance(review.record_level, str) or review.record_level not in REPORT_LEVELS:
            problems.append(f"{rid} record_level={review.record_level!r} 不在 {sorted(REPORT_LEVELS)}")
        if not isinstance(review.questions, (tuple, list)):
            problems.append(f"{rid} questions 不是序列")
        else:
            for index, level in enumerate(review.questions):
                if not isinstance(level, str) or level not in QUESTION_LEVELS:
                    problems.append(
                        f"{rid} questions[{index}]={level!r} 不在 {sorted(QUESTION_LEVELS)}"
                    )
        if not isinstance(review.layout, str) or review.layout not in LAYOUT_LEVELS:
            problems.append(f"{rid} layout={review.layout!r} 不在 {sorted(LAYOUT_LEVELS)}")
        if not isinstance(review.excellent, bool):
            problems.append(f"{rid} excellent={review.excellent!r} 不是 bool")
        if review.tables is not None and (
            not isinstance(review.tables, str) or review.tables not in TABLE_LEVELS
        ):
            problems.append(f"{rid} tables={review.tables!r} 应为 {sorted(TABLE_LEVELS)} 之一或 None")
    if problems:
        raise ReviewError(f"{len(problems)} 处草稿不合法：" + "；".join(problems))


def raw_score(review: Review) -> int:
    """一份报告的原始分；不 clamp（不变量 6）。"""
    points = BASE
    points += LAYOUT_BONUS if review.layout == "tidy" else 0
    points += EXCELLENT_BONUS if review.excellent else 0
    points -= RECORD_DEDUCTION[review.record_level]
    points -= sum(QUESTION_DEDUCTION[level] for level in _deductions_after_table_rule(review))
    return points


def _deductions_after_table_rule(review: Review) -> List[str]:
    """表缺项时该题至少记偏简（docs「每题扣分」）。

    lab 2 的批改草稿带 tables 字段，这条规则由本模块施加；lab 3 的草稿没有
    该字段（adapter 传 None），批改人已把表缺项折进题分，这里跳过，免得双扣。
    """
    levels = list(review.questions)
    if review.tables != "partial":
        return levels
    # 未作答的证据比表缺项强，不动它；只把「作答」降为「偏简」。
    return ["minor" if level == "ok" else level for level in levels]


def _calibrate(raws: Sequence[int], target: float) -> Tuple[List[int], float, float]:
    """单调映射到目标均值，clamp 到 [FLOOR, CEILING]。

    形如 ``91 + slope * (raw - mean) + shift``：以批次原始分均值为支点，
    slope 把分布顶端钉到 CEILING，shift 微调使均值落到 target。单调因此是
    结构性的，不是事后检查。
    """
    highest = max(raws)
    mean = statistics.mean(raws)
    slope = min(1.0, (CEILING - target) / (highest - mean)) if highest > mean else 1.0

    def map_scores(shift: float) -> List[int]:
        return [
            max(FLOOR, min(CEILING, round(target + slope * (value - mean) + shift)))
            for value in raws
        ]

    def distance(candidate: float) -> tuple[float, float]:
        return abs(statistics.mean(map_scores(candidate)) - target), abs(candidate)

    # 常规批次保持原有搜索范围。仅在低分被下限抬高、均值仍超标时扩搜。
    shift = min((step / 100 for step in range(-175, 176)), key=distance)
    if distance(shift)[0] > TARGET_TOLERANCE:
        # 未平移时最高分不超过上限，向下平移整个分值区间即可覆盖下限。
        steps = range((FLOOR - CEILING) * 100, -175)
        shift = min((step / 100 for step in steps), key=distance)
    return map_scores(shift), slope, shift


class ScoreSummary(TypedDict):
    n: int
    raw_mean: float
    final_mean: float
    target_delta: float
    slope: float
    shift: float
    target: float
    clamp: list[int]
    n_at_ceiling: int


def score(
    reviews: Sequence[Review], *, target: float = DEFAULT_TARGET
) -> Tuple[List[int], ScoreSummary]:
    """只读复算历史批次的整批校准结果。新批次使用 combine_scores。

    :param reviews: canonical 形状的批改结论，顺序即输出的顺序。
    :param target: 整批目标均值，默认 91。
    :returns: ``(scores, params)``；``params`` 是批次级摘要，不含逐人溯源
        （逐人的扣分明细请留在批改草稿里）。
    :raises ReviewError: 任一草稿不合法；消息含报告标识与全部问题。
    :raises ValueError: 没有输入。
    """
    if not reviews:
        raise ValueError("没有可评分的报告")
    if not FLOOR <= target <= CEILING:
        raise ValueError(f"目标均值必须在 {FLOOR} 至 {CEILING} 之间")
    _validate(reviews)

    raws = [raw_score(review) for review in reviews]
    finals, slope, shift = _calibrate(raws, target)
    final_mean = statistics.mean(finals)

    params: ScoreSummary = {
        "n": len(finals),
        "raw_mean": round(statistics.mean(raws), 4),
        "final_mean": round(final_mean, 4),
        "target_delta": round(final_mean - target, 4),
        "slope": round(slope, 6),
        "shift": round(shift, 4),
        "target": target,
        "clamp": [FLOOR, CEILING],
        "n_at_ceiling": finals.count(CEILING),
    }
    # 显式检查在 Python 优化模式下也生效。
    _check_invariants(raws, finals, target)
    return finals, params


def _check_invariants(raws: Sequence[int], finals: Sequence[int], target: float) -> None:
    out_of_range = [value for value in finals if not FLOOR <= value <= CEILING]
    if out_of_range:
        raise AssertionError(f"分数越界：{out_of_range[:5]}")
    for i, raw_i in enumerate(raws):
        for j, raw_j in enumerate(raws):
            if raw_i < raw_j and finals[i] > finals[j]:
                raise AssertionError(
                    f"校准破坏了单调性：raw[{i}]={raw_i} < raw[{j}]={raw_j}，"
                    f"但 final[{i}]={finals[i]} > final[{j}]={finals[j]}"
                )
    final_mean = statistics.mean(finals)
    if abs(final_mean - target) > TARGET_TOLERANCE:
        raise AssertionError(
            f"均值 {final_mean:.3f} 偏离目标 {target} 超过 {TARGET_TOLERANCE}"
        )
