# -*- coding: utf-8 -*-
"""`scripts.score` 的测试，全部穿过那个公开的 `score` 函数。

历史批次通过本机配置读取。
"""
from __future__ import annotations

import json
import os
import statistics

import pytest

from scripts.adapters import from_lab2, from_lab3, to_lab3_points
from scripts.score import CEILING, FLOOR, Review, ReviewError, combine_scores, raw_score, score


@pytest.mark.parametrize(("flash", "plus", "expected"), [
    (88, 93, 91), (93, 88, 91), (88, 89, 89), (95, 91, 93),
    (99, 93, 93), (87, 93, 93), (100, 100, 100), (64, 62, 63), (0, 0, 0),
])
def test_combine_two_independent_scores(flash, plus, expected):
    assert combine_scores(flash, plus) == expected


@pytest.mark.parametrize("bad", [None, True, -1, 101, "88", 88.0])
def test_no_fallback_if_one_score_is_invalid(bad):
    with pytest.raises(ReviewError):
        combine_scores(bad, 93)
    with pytest.raises(ReviewError):
        combine_scores(93, bad)


def review(report_id="001", record_level="full", questions=("ok",), layout="tidy",
           excellent=False, tables=None):
    return Review(
        report_id=report_id,
        record_level=record_level,
        questions=tuple(questions),
        layout=layout,
        excellent=excellent,
        tables=tables,
    )


# --- 1. 确定性 ---------------------------------------------------------------

def test_same_input_same_output():
    batch = [review("001", "brief", ("ok", "minor")), review("002", "full", ("wrong",))]
    assert score(batch) == score(batch)


# --- 2. 长度与顺序 -----------------------------------------------------------

def test_length_and_order_preserved():
    raws = [review(f"{i:03d}", "full", ("ok",)) for i in range(1, 6)]
    raws[0] = review("001", "empty", ("missing",))
    finals, params = score(raws)
    assert len(finals) == 5
    assert params["n"] == 5
    assert finals[0] < finals[-1]


# --- 3. 值域 ----------------------------------------------------------------

def test_scores_within_clamp():
    batch = [review(f"{i:03d}", "empty", ("missing",)) for i in range(50)]
    batch += [review(f"9{i:02d}", "full", ("ok",) * 4, excellent=True) for i in range(50)]
    finals, _ = score(batch)
    assert all(FLOOR <= value <= CEILING for value in finals)


# --- 4. 均值贴住目标 ---------------------------------------------------------

def test_mean_close_to_target():
    """均值贴住目标；并列组粒度决定了不可能任意精确，容差用文档的 ±0.5。"""
    batch = [review(f"{i:03d}", "brief", ("minor", "ok")) for i in range(60)]
    finals, params = score(batch)
    assert abs(statistics.mean(finals) - 91.0) <= 0.5
    assert params["target_delta"] == pytest.approx(statistics.mean(finals) - 91.0, abs=1e-4)


def test_target_delta_reports_the_gap_it_cannot_close():
    """三份同分报告的最终分必须相同，无法精确达到非整数目标。"""
    batch = [review(f"{i:03d}", "brief", ("ok",)) for i in range(3)]
    _, params = score(batch, target=91.25)
    assert params["target_delta"] == -0.25


# --- 5. 单调不长序 -----------------------------------------------------------

def test_monotone_in_raw():
    batch = [
        review("001", "full", ("ok",)),
        review("002", "brief", ("ok",)),
        review("003", "full", ("ok", "minor")),
        review("004", "template", ("wrong",)),
        review("005", "empty", ("missing", "missing")),
    ]
    finals, _ = score(batch)
    pairs = [(raw_score(a), b) for a, b in zip(batch, finals)]
    for (raw_a, final_a) in pairs:
        for (raw_b, final_b) in pairs:
            if raw_a < raw_b:
                assert final_a <= final_b


# 本机批次回归

@pytest.mark.real_data
def test_lab3_reproduces_published_scores(grading_data):
    drafts, roster, published = _load_lab3(grading_data["lab3"])
    reviews = from_lab3(drafts)
    finals, params = score(reviews)

    assert params["n"] == 97
    expected = {entry["sid"]: entry["score"] for entry in published}
    actual = {entry["sid"]: final for entry, final in zip(roster, finals)}
    assert len(actual) == len(expected) == len(roster) == len(published)
    mismatches = sum(actual.get(sid) != value for sid, value in expected.items())
    assert mismatches == 0
    assert abs(params["target_delta"]) <= 0.5


@pytest.mark.real_data
def test_lab3_raw_scores_match_drafts(grading_data):
    """批改人写在草稿里的 raw 与 canonical rubric 重算的一致。"""
    drafts, _, _ = _load_lab3(grading_data["lab3"])
    reviews = from_lab3(drafts)
    assert all(raw_score(r) == d["raw"] for r, d in zip(reviews, drafts, strict=True))


@pytest.mark.real_data
def test_lab3_adapter_round_trips(grading_data):
    """adapter 的映射是可逆的：方言 → Review → 方言 原样返回。"""
    drafts, _, _ = _load_lab3(grading_data["lab3"])
    mismatches = sum(
        to_lab3_points(canon) != (draft["questions"], draft["record"], draft["layout"], draft["detail"])
        for draft, canon in zip(drafts, from_lab3(drafts), strict=True)
    )
    assert mismatches == 0


# --- 7. lab 2 形状（旧规则按设计不再复现）-----------------------------------

@pytest.mark.real_data
def test_lab2_batch_is_scorable(grading_data):
    records = _load_lab2(grading_data["lab2"])
    reviews = from_lab2(records)
    finals, params = score(reviews)
    assert params["n"] == 96
    assert all(FLOOR <= value <= CEILING for value in finals)
    # 并列组使最终均值只能按组变化。
    assert abs(statistics.mean(finals) - 91.0) <= 0.5
    assert abs(params["target_delta"]) <= 0.5


# --- 8. 非法输入 -------------------------------------------------------------

@pytest.mark.parametrize("record_level", [None, []])
def test_missing_field_is_an_error_not_a_default(record_level):
    with pytest.raises(ReviewError, match="record_level"):
        score([review(record_level=record_level)])


def test_error_message_names_every_bad_report():
    batch = [
        review("sample-A", "bogus"),
        review("sample-B", "full", ("ok", "nonsense")),
        review("sample-C", "full", ("ok",), layout="Tidy"),
    ]
    with pytest.raises(ReviewError) as caught:
        score(batch)
    message = str(caught.value)
    assert all(label in message for label in ("sample-A", "sample-B", "sample-C"))
    assert "questions[1]" in message


@pytest.mark.parametrize("tables", ["unknown", [], {}])
def test_invalid_table_state_is_a_review_error(tables):
    with pytest.raises(ReviewError, match="sample tables"):
        score([review("sample", tables=tables)])


@pytest.mark.parametrize(("record", "layout"), [({}, []), ([], {})])
def test_unhashable_levels_are_reported_together(record, layout):
    with pytest.raises(ReviewError) as caught:
        score([review("sample", record_level=record, questions=([],), layout=layout)])
    message = str(caught.value)
    assert all(field in message for field in ("record_level", "questions[0]", "layout"))


@pytest.mark.parametrize("target", [70, 80, 90])
def test_custom_target_handles_a_low_outlier_without_breaking_order(target):
    a = review("A", "brief", ("ok", "missing"), layout="tidy")
    b = review("B", "empty", ("missing",) * 4, layout="untidy")
    assert [raw_score(a), raw_score(b)] == [83, 55]
    finals, params = score([a, b], target=target)
    assert 70 <= finals[1] <= finals[0] <= 95
    assert abs(params["target_delta"]) <= 0.5


@pytest.mark.parametrize("target", [float("inf"), float("nan"), 69, 96])
def test_unreachable_target_is_a_validation_error(target):
    with pytest.raises(ValueError, match="目标"):
        score([review()], target=target)


def test_empty_batch_rejected():
    with pytest.raises(ValueError):
        score([])


def test_single_report_pins_to_target():
    """不变量 7：只有一份时输出恒为目标均值。"""
    for raw in ("full", "brief", "template", "empty"):
        finals, _ = score([review("001", raw, ("ok",))])
        assert finals == [91]


# --- 细则本身 ---------------------------------------------------------------

def test_rubric_numbers_match_the_document():
    assert raw_score(review("x", "full", ("ok", "ok"))) == 85 + 5
    assert raw_score(review("x", "brief", ("ok",), layout="untidy")) == 85 - 2
    assert raw_score(review("x", "full", ("wrong",), layout="untidy")) == 85 - 4
    assert raw_score(review("x", "empty", ("missing",), layout="untidy")) == 85 - 10 - 5
    assert raw_score(review("x", "full", ("ok",), excellent=True)) == 85 + 5 + 10


def test_raw_is_not_clamped():
    """不变量 6：原始分可以越界，clamp 只作用于最终分。"""
    assert raw_score(review("x", "empty", ("missing",) * 6, layout="untidy", excellent=False)) == 85 - 10 - 30
    assert raw_score(review("x", "full", ("ok",) * 6, excellent=True)) == 85 + 5 + 10


def test_invalid_excellence_is_not_silently_converted_into_a_bonus():
    record = dict(index=1, record_level="full", q1="ok", q2="ok", q3="ok", q4="ok",
                  layout="tidy", excellent="false", tables="complete")
    with pytest.raises(ReviewError, match="excellent"):
        score(from_lab2([record]))


@pytest.mark.parametrize(("key", "value"), [
    ("detail", 9), ("detail", True), ("layout", False), ("record", {}),
    ("questions", []), ("questions", [[]]),
])
def test_draft_adapter_rejects_illegal_values(key, value):
    body = dict(id=1, record=0, questions=[0], layout=5, detail=0)
    body[key] = value
    with pytest.raises(ReviewError, match=key):
        from_lab3([body])


def test_table_rule_lowers_only_ok_questions():
    partial = review("x", "full", ("ok", "wrong", "missing"), tables="partial")
    _, params = score([partial])
    assert params["raw_mean"] == raw_score(partial) == 85 + 5 - 2 - 4 - 5
    # tables=None（lab 3）跳过该规则，不双扣。
    unknown = review("x", "full", ("ok",), tables=None)
    assert raw_score(unknown) == 85 + 5


# --- 真实数据装载 -----------------------------------------------------------

def _load_lab2(directory):
    records = []
    for name in ("reviews_part1.json", "reviews_part2.json"):
        path = os.path.join(directory, name)
        with open(path, encoding="utf-8") as handle:
            records.extend(json.load(handle))
    return sorted(records, key=lambda r: r["index"])


def _load_lab3(directory):
    with open(os.path.join(directory, "清点.json"), encoding="utf-8") as handle:
        roster = json.load(handle)
    with open(os.path.join(directory, "校准结果.json"), encoding="utf-8") as handle:
        published = json.load(handle)
    drafts = []
    for entry in roster:
        path = os.path.join(directory, "复核草稿", f"{entry['id']:03d}.json")
        with open(path, encoding="utf-8") as handle:
            drafts.append(json.load(handle))
    return drafts, roster, published
