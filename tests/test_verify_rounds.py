"""逐份核对双轮结果、报告和成绩单，只用合成数据。"""
import pytest

from scripts.audit import ERROR, CoverFacts, Gradebook, Submission, audit
from scripts.batchio import _final_score


SID = "000000001001"
ROW = {"sid": SID, "qwen3.6-flash": 88, "qwen3.7-plus": 93, "score": 91}


def errors(rows, *, pdf=91, book=91):
    cover = CoverFacts(True, True, pdf, pdf)
    report = Submission(f"{SID}_样本_实验4报告.pdf", SID, 4, cover)
    findings = audit([report], Gradebook({4: {SID: book}}), experiment=4, round_results=rows)
    return {item.kind for item in findings if item.severity == ERROR}


@pytest.mark.parametrize("flash,plus,final", [
    (88, 93, 91), (93, 88, 91), (100, 94, 94), (100, 0, 0), (94, 100, 100),
])
def test_rounds_are_verified_without_a_batch_target(flash, plus, final):
    row = {"sid": SID, "qwen3.6-flash": flash, "qwen3.7-plus": plus, "score": final}
    assert not errors([row], pdf=final, book=final)


@pytest.mark.parametrize("rows,kind", [
    ([], "missing_round"),
    ([ROW, ROW], "duplicate_round"),
    ([ROW, dict(ROW, sid="000000001002")], "orphan_round"),
    ([ROW, None], "invalid_round"),
    ([ROW, dict(ROW, sid=1)], "invalid_round_sid"),
    ([{"sid": SID, "qwen3.7-plus": 91, "score": 91}], "invalid_round"),
    ([{"sid": SID, "qwen3.6-flash": 91, "score": 91}], "invalid_round"),
    ([{**ROW, "qwen3.6-flash": True}], "invalid_round"),
    ([{**ROW, "qwen3.7-plus": 101}], "invalid_round"),
    ([dict(ROW, score=91.0)], "round_result_mismatch"),
    ([dict(ROW, score=90)], "round_result_mismatch"),
])
def test_incomplete_or_inconsistent_rows_are_errors(rows, kind):
    assert kind in errors(rows)


def test_matching_pdf_and_gradebook_cannot_override_recomputed_score():
    assert errors([ROW], pdf=90, book=90) == {"round_pdf_mismatch", "round_gradebook_mismatch"}
    assert "score_out_of_range" in errors([ROW], pdf=101)


def test_pdf_fraction_does_not_pass_as_an_integer():
    assert _final_score("批改意见 最终得分：91.5") is None
