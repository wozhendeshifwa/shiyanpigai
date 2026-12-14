# -*- coding: utf-8 -*-
"""`scripts.audit` 的测试。

合成测试直接调用 audit，历史批次通过私有配置读取。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.audit import (
    ERROR,
    INFO,
    WARNING,
    CoverFacts,
    Finding,
    Gradebook,
    Submission,
    audit,
    summarise,
)

LABEL = "000000001001"


def cover(has_comment=True, has_signature=True, final_score=91, printed_score: int | None = 91,
          page_count: int | None = 6):
    return CoverFacts(
        has_comment=has_comment,
        has_signature=has_signature,
        final_score=final_score,
        printed_score=printed_score,
        page_count=page_count,
    )


def submission(filename=f"{LABEL}_样本_实验2报告.pdf", sid=LABEL, experiment_no=2,
               graded: CoverFacts | None = cover()):
    return Submission(
        filename=filename,
        sid=sid,
        experiment_no=experiment_no,
        graded=graded,
    )


def book(scores=None, experiment=2):
    return Gradebook(by_experiment={experiment: scores if scores is not None else {LABEL: 91}})


def kinds(findings):
    return sorted(f.kind for f in findings)


# --- 纯函数性质 -------------------------------------------------------------

def test_audit_is_pure_and_deterministic():
    batch = [submission()]
    gradebook = book()
    first = audit(batch, gradebook, experiment=2)
    second = audit(batch, gradebook, experiment=2)
    assert [str(f) for f in first] == [str(f) for f in second]


def test_clean_batch_produces_no_error():
    findings = audit([submission()], book(), experiment=2)
    assert [f for f in findings if f.severity == ERROR] == []


def test_every_finding_is_locatable():
    """每条 error/warning 都能定位：有学号或文件名。"""
    broken = [
        Submission("weird-name.pdf", None, None, None),
        submission(f"{LABEL}_样本_实验2报告.pdf", graded=None),
        submission("000000001002_样本_实验2报告.pdf", sid="000000001002",
                   graded=cover(has_comment=False, final_score=120)),
    ]
    findings = audit(broken, book(), experiment=2)
    for finding in findings:
        if finding.severity in (ERROR, WARNING):
            assert finding.subject or finding.context, finding


# --- 逐项检查 ---------------------------------------------------------------

def test_unparsed_filename_is_an_error():
    findings = audit([Submission("样本_实验2报告.pdf", None, None, None)], book(), experiment=2)
    assert "unparsed_filename" in kinds(findings)


def test_experiment_mismatch_is_an_error():
    findings = audit([submission(experiment_no=1)], book(), experiment=2)
    assert "experiment_mismatch" in kinds(findings)


def test_duplicate_sid_is_an_error():
    batch = [submission(), submission(f"{LABEL}_样本_实验2报告(1).pdf")]
    findings = audit(batch, book(), experiment=2)
    duplicate = [f for f in findings if f.kind == "duplicate"]
    assert len(duplicate) == 1
    assert duplicate[0].severity == ERROR


def test_missing_graded_copy_is_an_error():
    findings = audit([submission(graded=None)], book(), experiment=2)
    assert "missing_graded" in kinds(findings)


@pytest.mark.parametrize("field", ["has_comment", "has_signature"])
def test_missing_cover_mark_is_an_error(field):
    findings = audit([submission(graded=cover(**{field: False}))], book(), experiment=2)
    assert [f for f in findings if f.severity == ERROR]


def test_score_out_of_range_is_an_error():
    findings = audit([submission(graded=cover(final_score=100, printed_score=100))],
                     book({LABEL: 100}), experiment=2)
    assert "score_out_of_range" in kinds(findings)


def test_printed_score_mismatch_is_an_error():
    findings = audit([submission(graded=cover(final_score=88, printed_score=91))],
                     book(), experiment=2)
    assert "score_glyph_mismatch" in kinds(findings)


def test_unreadable_printed_score_is_only_a_warning():
    """看不到 ≠ 确认没有：读不到红字降为 warning，不误判为错误。"""
    findings = audit([submission(graded=cover(printed_score=None))], book(), experiment=2)
    assert "score_glyph_unreadable" in kinds(findings)
    assert [f for f in findings if f.severity == ERROR] == []


def test_pdf_disagrees_with_gradebook():
    findings = audit([submission(graded=cover(final_score=88, printed_score=88))],
                     book({LABEL: 92}), experiment=2)
    assert "score_mismatch" in kinds(findings)


def test_missing_from_gradebook():
    findings = audit([submission()], book({}), experiment=2)
    assert "missing_in_gradebook" in kinds(findings)


def test_mean_uses_submitters_not_whole_column():
    """整列有 97 个分，本批只有 1 人；判定必须只看这一批。"""
    column = {f"0000000020{i:02d}": 70 for i in range(1, 97)}
    column[LABEL] = 91
    findings = audit([submission(graded=cover(final_score=91, printed_score=91))],
                     Gradebook(by_experiment={2: column}), experiment=2)
    assert "mean_off_target" not in kinds(findings)
    assert "column_mean" in kinds(findings)


def test_decimal_tolerance_is_inclusive_for_both_target_and_mean():
    assert "mean_off_target" not in kinds(
        audit([submission()], book(), experiment=2, target=91.2, tolerance=0.2)
    )
    scores = {f"0000000020{i:02d}": (92 if i == 1 else 91) for i in range(1, 6)}
    batch = [submission(f"{sid}_样本_实验2报告.pdf", sid=sid,
                        graded=cover(final_score=points, printed_score=points))
             for sid, points in scores.items()]
    for tolerance, exceeds in ((0.2, False), (0.199999, True)):
        result = audit(batch, book(scores), experiment=2, target=91, tolerance=tolerance)
        assert ("mean_off_target" in kinds(result)) == exceeds


@pytest.mark.parametrize("target,tolerance", [
    (91, -0.5), (91, float("nan")), (91, float("inf")), (float("nan"), 0.5),
])
def test_mean_check_rejects_an_invalid_bound(target, tolerance):
    with pytest.raises(ValueError):
        audit([submission()], book(), experiment=2, target=target, tolerance=tolerance)


@pytest.mark.parametrize("option,value", [
    ("--tolerance", "-1"), ("--tolerance", "nan"), ("--target-mean", "inf"),
])
def test_cli_rejects_invalid_bounds_before_reading_input(option, value):
    from scripts.verify_batch import main

    with pytest.raises(SystemExit) as exc:
        main(["--submitted", "empty", "--graded", "empty", "--xlsx", "empty", option, value])
    assert exc.value.code == 2


def test_mean_off_target_uses_submitters():
    batch = [submission(f"0000000020{i:02d}_样本_实验2报告.pdf", sid=f"0000000020{i:02d}",
                        graded=cover(final_score=70, printed_score=70))
             for i in range(1, 11)]
    scores = {f"0000000020{i:02d}": 70 for i in range(1, 11)}
    findings = audit(batch, Gradebook(by_experiment={2: scores}), experiment=2)
    assert "mean_off_target" in kinds(findings)


def test_orphan_graded_is_a_warning_not_an_error():
    findings = audit(
        [submission()], book(), experiment=2,
        graded_filenames=[f"{LABEL}_样本_实验2报告_批改.pdf", "000000001002_样本_实验2报告_批改.pdf"],
    )
    assert "orphan_graded" in kinds(findings)
    assert [f for f in findings if f.severity == ERROR] == []


def test_empty_column_is_an_error():
    findings = audit([submission()], book({}), experiment=2)
    assert "empty_column" in kinds(findings)


def test_page_count_change_is_an_error():
    """批改只加标记，不该改页数。"""
    changed = Submission(
        filename=f"{LABEL}_样本_实验2报告.pdf", sid=LABEL, experiment_no=2,
        graded=cover(page_count=5), original_pages=6,
    )
    findings = audit([changed], book(), experiment=2)
    assert "page_count_changed" in kinds(findings)


def test_unknown_page_count_does_not_raise():
    """原件页数未知时这条无从判起，不能误报。"""
    unknown = Submission(
        filename=f"{LABEL}_样本_实验2报告.pdf", sid=LABEL, experiment_no=2,
        graded=cover(page_count=None), original_pages=None,
    )
    findings = audit([unknown], book(), experiment=2)
    assert "page_count_changed" not in kinds(findings)
    assert [f for f in findings if f.severity == ERROR] == []


# --- 接口契约 ---------------------------------------------------------------

@pytest.mark.parametrize("experiment", [0, 7, -1])
def test_experiment_must_be_in_range(experiment):
    with pytest.raises(ValueError):
        audit([submission()], book(), experiment=experiment)


def test_empty_batch_rejected():
    with pytest.raises(ValueError):
        audit([], book(), experiment=2)


def test_summarise_counts_by_severity():
    findings = [Finding("a", ERROR, "x", "m"), Finding("b", WARNING, "x", "m"),
                Finding("c", INFO, "x", "m")]
    assert summarise(findings) == {ERROR: 1, WARNING: 1, INFO: 1}


# --- 命令行 -----------------------------------------------------------------

def _synthetic_batch(tmp_path, *, score=91):
    import openpyxl
    import pymupdf

    from scripts.batchio import SIGNATURE_NAME

    submitted = tmp_path / "submitted"
    graded = tmp_path / "实验2批改"
    submitted.mkdir()
    graded.mkdir()
    stem = f"{LABEL}_样本_实验2报告"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        pdf.save(submitted / f"{stem}.pdf")
        page.insert_text((50, 60), f"批改意见 最终得分：{score} {SIGNATURE_NAME}", fontname="china-s")
        page.insert_text((50, 100), str(score), fontsize=16, color=(1, 0, 0))
        pdf.save(graded / f"{stem}_批改.pdf")

    xlsx = tmp_path / "计算机网络实验报告成绩单.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet["A3"] = LABEL
    sheet["D3"] = score
    workbook.save(xlsx)
    workbook.close()
    return submitted, graded, xlsx


def test_cli_does_not_truncate_fractional_scores_when_checking_pdf(tmp_path):
    import openpyxl

    from scripts.batchio import read_gradebook
    from scripts.verify_batch import main

    submitted, graded, xlsx = _synthetic_batch(tmp_path)
    (graded / "双轮结果.json").write_text(json.dumps([
        {"sid": LABEL, "qwen3.6-flash": 88, "qwen3.7-plus": 93, "score": 91},
    ]), encoding="utf-8")
    workbook = openpyxl.load_workbook(xlsx)
    sheet = workbook.active
    assert sheet is not None
    sheet["D3"] = 91.9
    workbook.save(xlsx)
    workbook.close()
    assert read_gradebook(str(xlsx)).scores(2)[LABEL] == 91
    args = ["--submitted", str(submitted), "--graded", str(graded), "--xlsx", str(xlsx),
            "--experiment", "2"]
    assert main(args + ["--strict"]) == 1
    assert main(args) == 1


def test_cli_requires_both_rounds_and_recomputes_before_accepting_outputs(tmp_path):
    from scripts.verify_batch import main

    submitted, graded, xlsx = _synthetic_batch(tmp_path, score=100)
    args = ["--submitted", str(submitted), "--graded", str(graded), "--xlsx", str(xlsx),
            "--experiment", "2", "--strict"]
    path = graded / "双轮结果.json"
    assert main(args) == 1
    for content in ["{", "null", "[]", "{}"]:
        path.write_text(content, encoding="utf-8")
        assert main(args) == 1
    row = {"sid": LABEL, "qwen3.6-flash": 94, "qwen3.7-plus": 100, "score": 100}
    duplicated = json.dumps([row]).replace('"score": 100', '"score": 99, "score": 100')
    path.write_text(duplicated, encoding="utf-8")
    assert main(args) == 1
    path.write_text(json.dumps([row]), encoding="utf-8")
    assert main(args) == 0
    # 只改第一轮使分差变为 5，PDF、成绩单、结果清单即使一致也应失败。
    row["qwen3.6-flash"] = 95
    path.write_text(json.dumps([row]), encoding="utf-8")
    assert main(args) == 1


def test_cli_cannot_bypass_round_results_with_historical_flags(tmp_path):
    from scripts.verify_batch import main

    submitted, graded, xlsx = _synthetic_batch(tmp_path)
    args = ["--submitted", str(submitted), "--graded", str(graded), "--xlsx", str(xlsx),
            "--experiment", "2", "--strict"]
    assert main(args + ["--legacy-calibration"]) == 0
    (graded / "双轮结果.json").write_text("null", encoding="utf-8")
    for flags in (["--legacy-calibration"], ["--target-mean", "91"], ["--tolerance", "1"]):
        assert main(args + flags) == 2


def test_cli_honours_mean_tolerance(tmp_path, capsys):
    from scripts.verify_batch import main

    submitted, graded, xlsx = _synthetic_batch(tmp_path)
    args = ["--submitted", str(submitted), "--graded", str(graded), "--xlsx", str(xlsx),
            "--experiment", "2", "--target-mean", "90"]
    assert main(args + ["--tolerance", "2"]) == 0
    assert main(args + ["--tolerance", "1"]) == 0
    assert main(args + ["--tolerance", "0.5"]) == 1
    assert "超过 ±0.5" in capsys.readouterr().out
    assert main(args + ["--tolerance", "0.25"]) == 1
    assert "超过 ±0.25" in capsys.readouterr().out


def test_cli_without_dependencies():
    script = Path(__file__).resolve().parents[1] / "scripts" / "verify_batch.py"
    command = [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(script)]
    help_result = subprocess.run(command + ["--help"], capture_output=True, encoding="utf-8")
    assert help_result.returncode == 0
    assert "--tolerance" in help_result.stdout

    args = ["--submitted", "sample", "--graded", "graded", "--xlsx", "book.xlsx"]
    result = subprocess.run(command + args, capture_output=True, encoding="utf-8")
    assert result.returncode == 2
    assert "缺少依赖" in result.stderr
    assert "pip install pymupdf" in result.stderr
    assert "Traceback" not in result.stderr


def _run_private_test(root, node, *, absent=""):
    env = dict(os.environ, GRADING_DATA_ROOT=str(root), GRADING_DATA_ABSENT=absent)
    env.pop("PYTEST_ADDOPTS", None)
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "pytest", "-p", "no:cacheprovider", "-q", node],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, encoding="utf-8",
    )


def test_private_regression_requires_data_unless_explicitly_absent(tmp_path):
    node = "tests/test_score.py::test_lab3_adapter_round_trips"
    missing = _run_private_test(tmp_path, node)
    assert missing.returncode == 1
    assert "详细内容已隐藏" in missing.stdout
    skipped = _run_private_test(tmp_path, node, absent="1")
    assert skipped.returncode == 0
    assert "1 skipped" in skipped.stdout


def test_private_regression_refuses_incomplete_submissions_and_masks_paths(tmp_path):
    submitted, _, _ = _synthetic_batch(tmp_path)
    private_folder = "private-path-sentinel"
    (tmp_path / private_folder).mkdir()
    config = {"lab2": ".", "lab3": ".", "submitted": {"2": [submitted.name, private_folder]}}
    (tmp_path / "回归路径.json").write_text(json.dumps(config), encoding="utf-8")

    result = _run_private_test(tmp_path, "tests/test_audit.py::test_real_batches_have_no_errors[2]")
    assert result.returncode == 1
    assert "详细内容已隐藏" in result.stdout
    assert private_folder not in result.stdout + result.stderr


# --- 真实三批回归 -----------------------------------------------------------

@pytest.mark.real_data
@pytest.mark.parametrize("experiment", [1, 2, 3])
def test_real_batches_have_no_errors(experiment, grading_data):
    from scripts.batchio import graded_filenames, read_gradebook, read_submissions

    directories = grading_data["submitted"][str(experiment)]
    assert directories and all(any(path.glob("*.pdf")) for path in directories)
    root = grading_data["root"]
    xlsx = root / "计算机网络实验报告成绩单.xlsx"
    graded = root / f"实验{experiment}批改"

    findings = audit(
        read_submissions(directories, str(graded)),
        read_gradebook(str(xlsx), [experiment], require_integers=True),
        experiment=experiment,
        graded_filenames=graded_filenames(str(graded)),
    )
    errors = [f for f in findings if f.severity == ERROR]
    assert len(errors) == 0
