# -*- coding: utf-8 -*-
"""`scripts.extract`、`scripts.metrics`、`scripts.novelty`、`scripts.gradebook` 的测试。

度量与新颖度是纯函数，用内存里造的 `Report` 测；提取要真 PDF，用现造的封面测。
真实批次回归在末尾，通过本机配置运行。
"""
from __future__ import annotations

import os

import pymupdf
import pytest

from scripts.extract import Report, Shot, read_reports
from scripts.gradebook import read_column, write_scores
from scripts.metrics import measure, measure_all
from scripts.novelty import analyse, boilerplate

FONT = r"C:\Windows\Fonts\simhei.ttf"
needs_font = pytest.mark.skipif(not os.path.exists(FONT), reason="没有中文字体")


def report(text_pages, shots=(), sid="000000001003", student="样本", name=None):
    return Report(
        filename=name or f"{sid}_{student}_实验3报告.pdf",
        sid=sid,
        student=student,
        experiment_no=3,
        pages=tuple(text_pages),
        shots=tuple(shots),
    )


# --- 记录区：两套版式都要认 ------------------------------------------------

def test_record_section_layout_a():
    page = "【实验目的】\n【实验内容】\n【实验记录】\n第一步，命令如下。\n【问题与分析】\n1、问题"
    result = measure(report([page]))
    assert result.record_header == "【实验记录】"
    assert result.record_chars > 0


def test_record_section_layout_b():
    """版式 B 用【实验步骤与结果记录】。只认 A 会把这整段判成空白。"""
    page = "【实验目的】\n【实验内容】\n【实验步骤与结果记录】\n第一步，命令如下。\n【问题与分析】\n1、问题"
    result = measure(report([page]))
    assert result.record_header == "【实验步骤与结果记录】"
    assert result.record_chars > 0


def test_missing_both_headers_reports_no_header():
    result = measure(report(["完全无关的文字"]))
    assert result.record_header is None
    assert result.record_chars == 0


def test_layout_a_includes_content_of_nested_record_heading():
    page = "【实验记录】\n\n【实验步骤与结果记录】\n实际写了很长的过程说明。\n【问题与分析】\n1、问题"
    result = measure(report([page]))
    assert result.record_header == "【实验记录】"
    assert result.record_chars >= len("实际写了很长的过程说明。")


def test_record_is_empty_when_no_text_and_no_shots():
    assert measure(report(["【实验记录】\n【问题与分析】"])).record_is_empty


def test_record_not_empty_with_screenshots():
    """记录区那一页的截图要算进记录区。"""
    metrics = measure(report(
        ["【实验记录】\n内容", "【问题与分析】\n1、答案"],
        shots=(Shot(page=1, area=50000),),
    ))
    assert metrics.record_shots == 1
    assert not metrics.record_is_empty


# --- 题数与表格 -------------------------------------------------------------

def test_counts_questions():
    page = "【实验记录】\nx\n【问题与分析】\n1、第一题答案\n2、第二题答案\n3、第三题答案"
    result = measure(report([page]))
    assert result.question_count == 3
    assert "1" in result.question_chars and "3" in result.question_chars


def test_detects_tables():
    assert measure(report(["【实验记录】\nx\n表2.1 内容"])).has_table21
    assert measure(report(["【实验记录】\nx\n表 2.2 内容"])).has_table22
    assert not measure(report(["没有表格"])).has_table21


def test_placeholders_detected():
    result = measure(report(["【实验记录】\n请在下方插入截图"]))
    assert "请在下方插入" in result.placeholders


# --- 截图归属 ---------------------------------------------------------------

def test_shots_attributed_by_page_range():
    pages = ["封面", "【实验记录】\n内容", "【问题与分析】\n1、答案"]
    metrics = measure(report(
        pages,
        shots=(Shot(page=2, area=50000), Shot(page=3, area=50000), Shot(page=3, area=60000)),
    ))
    assert metrics.record_shots == 1
    assert metrics.qa_shots == 2


def test_shots_before_record_header_excluded():
    pages = ["封面", "【实验记录】\n内容", "【问题与分析】"]
    metrics = measure(report(pages, shots=(Shot(page=1, area=50000),)))
    assert metrics.record_shots == 0


def test_measure_all_keeps_order():
    reports = [report(["a"], name="第二份.pdf"), report(["b"], name="第一份.pdf")]
    assert [m.filename for m in measure_all(reports)] == [r.filename for r in reports]


# --- 新颖度 -----------------------------------------------------------------

def _boilerplate_report(common: str, unique: str, sid: str):
    return report([f"【实验记录】\n{common}。{unique}。\n【问题与分析】"], sid=sid)


def test_shared_sentences_counted_as_boilerplate():
    common = "第一步，确保已切换至 root 用户并检查网络命名空间的状态"
    reports = [_boilerplate_report(common, f"我做的是第{i}次实验并观察到具体数值{i}", f"00000003{i:04d}")
               for i in range(1, 7)]
    results = analyse(reports)
    assert all(r.shared_chars > 0 for r in results)
    assert any(r.unique_chars > 0 for r in results)


def test_boilerplate_lists_sentences_above_threshold():
    common = "第一步，确保已切换至 root 用户并检查网络命名空间的状态"
    reports = [_boilerplate_report(common, f"独特内容{i}号报告里写下的观测结果", f"00000003{i:04d}")
               for i in range(1, 7)]
    found = boilerplate(reports, minimum=4)
    # 句子切分去掉了空白与标点，比较时同样归一化。
    normalised = [s.replace(" ", "") for s in found]
    assert any("确保已切换至root用户" in s for s in normalised), found


def test_repeating_a_sentence_in_one_report_does_not_make_it_shared():
    sentence = "帧12的到达时间与上一条记录相差很小。"
    values = analyse([report(["【实验记录】" + sentence * 4])])[0]
    assert values.shared_chars == 0
    assert values.unique_chars > 0
    assert values.numeric_marks == 4


def test_novelty_of_empty_record_is_zero_pct():
    results = analyse([report(["【实验记录】\n【问题与分析】"])])
    assert results[0].record_chars == 0
    assert results[0].unique_pct == 0


# --- 提取：真 PDF -----------------------------------------------------------

def make_pdf(path, pages=2, with_shot=True):
    document = pymupdf.open()
    for number in range(pages):
        page = document.new_page(width=595, height=842)
        page.insert_font(fontname="cjk", fontfile=FONT)
        page.insert_text((80, 100), f"第{number+1}页 正文", fontsize=12, fontname="cjk")
    if with_shot:
        # 插一张够大的图片，充当截图
        page = document[0]
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 200), False)
        pix.set_rect(pix.irect, (200, 40, 40))
        page.insert_image(pymupdf.Rect(100, 300, 400, 600), pixmap=pix)
        page.insert_image(pymupdf.Rect(100, 610, 120, 630), pixmap=pix)
    document.save(path)
    document.close()
    return path


@needs_font
def test_read_report_parses_filename(tmp_path):
    path = make_pdf(str(tmp_path / "000000001003_样本_实验3报告.pdf"))
    from scripts.extract import read_report

    result = read_report(path)
    assert result.sid == "000000001003"
    assert result.student == "样本"
    assert result.experiment_no == 3
    assert len(result.pages) == 2


@needs_font
def test_read_report_handles_dash_separator(tmp_path):
    path = make_pdf(str(tmp_path / "000000001005-样本-实验3报告.pdf"))
    from scripts.extract import read_report

    assert read_report(path).sid == "000000001005"


@needs_font
def test_unparseable_filename_gives_none_sid(tmp_path):
    path = make_pdf(str(tmp_path / "随便一个名字.pdf"))
    from scripts.extract import read_report

    assert read_report(path).sid is None


@needs_font
def test_read_reports_sorts_by_sid(tmp_path):
    make_pdf(str(tmp_path / "000000001004_样本_实验3报告.pdf"))
    make_pdf(str(tmp_path / "000000001001_样本_实验3报告.pdf"))
    results = read_reports([str(tmp_path)])
    assert [r.sid for r in results] == ["000000001001", "000000001004"]


@needs_font
def test_large_image_counted_small_one_ignored(tmp_path):
    path = make_pdf(str(tmp_path / "000000001003_样本_实验3报告.pdf"), with_shot=True)
    from scripts.extract import read_report

    result = read_report(path)
    assert result.shots == (Shot(page=1, area=90000),)


# --- 成绩单 -----------------------------------------------------------------

def make_book(tmp_path, rows):
    import openpyxl

    path = tmp_path / "book.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet["A1"] = "成绩单"
    sheet["A2"], sheet["B2"], sheet["C2"] = "学号", "姓名", "实验一"
    for index, (sid, name) in enumerate(rows, start=3):
        sheet.cell(row=index, column=1, value=sid)
        sheet.cell(row=index, column=2, value=name)
    workbook.save(path)
    workbook.close()
    return str(path)


def test_write_scores_writes_and_reports_missing(tmp_path):
    path = make_book(tmp_path, [("000000001001", "甲"), ("000000001002", "乙")])
    result = write_scores(path, 1, {"000000001001": 91, "000000001006": 88})
    assert result.updated == 1
    assert result.missing == ["000000001006"]
    assert read_column(path, 1) == {"000000001001": 91}


def test_write_scores_dry_run_does_not_touch_file(tmp_path):
    path = make_book(tmp_path, [("000000001001", "甲")])
    write_scores(path, 1, {"000000001001": 91}, apply=False)
    assert read_column(path, 1) == {}


def test_write_scores_rejects_bad_experiment(tmp_path):
    path = make_book(tmp_path, [("000000001001", "甲")])
    with pytest.raises(ValueError):
        write_scores(path, 7, {"000000001001": 91})


# --- 真实批次回归 -----------------------------------------------------------

@pytest.mark.real_data
def test_real_lab3_records_are_extractable(grading_data):
    """97 份里至少 95 份能切出非空的记录区。

    这条直接抓住「只认版式 A 标题」的缺陷：版式 B 的报告会被切成空。
    """
    directories = grading_data["submitted"]["3"]
    metrics = measure_all(read_reports(directories))
    assert len(metrics) == 97
    assert sum(m.record_chars == 0 for m in metrics) <= 2


@pytest.mark.real_data
def test_real_lab3_layout_b_reports_are_found(grading_data):
    """版式 B 的报告必须被认出来，不能算成「没有记录区」。"""
    directories = grading_data["submitted"]["3"]
    metrics = measure_all(read_reports(directories))
    layout_b = [m for m in metrics if m.record_header == "【实验步骤与结果记录】"]
    assert layout_b, "一份版式 B 都没识别出来"
    assert all(m.record_chars > 0 for m in layout_b)
