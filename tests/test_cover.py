# -*- coding: utf-8 -*-
"""`scripts.cover` 的测试。

封面在内存里现造：不需要真实学生 PDF，也不把学生数据带进公开仓库。
造两种封面——表格线画成矩形（真实封面的常态）和画成线段——两种都要能定位。
"""
from __future__ import annotations

import io
import os

import pytest

import pymupdf

from scripts.batchio import COMMENT_HEADER, SIGNATURE_NAME
from scripts.cover import (
    CJK_FONT_PATH as FONT,
    CoverMarks,
    CoverOverride,
    StampError,
    stamp,
)

needs_font = pytest.mark.skipif(not os.path.exists(FONT), reason="没有中文字体")
needs_pil = pytest.mark.skipif(
    not __import__("importlib").util.find_spec("PIL"), reason="没有 Pillow"
)


def make_cover(boxes="re"):
    """造一页封面：分数/教师签名表格 + 手写签名锚点 + 学院名。"""
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_font(fontname="cjk", fontfile=FONT)

    if boxes == "re":
        page.draw_rect(pymupdf.Rect(430, 60, 566, 160), color=(0, 0, 0), width=0.7)
    else:
        for x in (430, 566):
            page.draw_line(pymupdf.Point(x, 60), pymupdf.Point(x, 160), color=(0, 0, 0))
        for y in (60, 160):
            page.draw_line(pymupdf.Point(430, y), pymupdf.Point(566, y), color=(0, 0, 0))
    # 内部分隔线
    page.draw_line(pymupdf.Point(430, 110), pymupdf.Point(566, 110), color=(0, 0, 0))
    page.draw_line(pymupdf.Point(472, 60), pymupdf.Point(472, 160), color=(0, 0, 0))

    page.insert_text((436, 92), "分数", fontsize=10.5, fontname="cjk")
    page.insert_text((436, 140), "教师签名", fontsize=9, fontname="cjk")
    page.insert_text((100, 560), "手写签名", fontsize=12, fontname="cjk")
    page.insert_text((100, 700), "郑州大学计算机与人工智能学院", fontsize=12, fontname="cjk")
    return document


def signature_png(tmp_path):
    """一张小的透明签名图。"""
    from PIL import Image

    path = tmp_path / "sig.png"
    Image.new("RGBA", (200, 80), (0, 0, 0, 0)).save(path)
    return str(path)


def page_text(document):
    return document[0].get_text()


# --- 定位：矩形线与线段线都要认 ---------------------------------------------

@pytest.mark.parametrize("boxes", ["re", "l"])
@needs_font
def test_locates_cell_drawn_as_rect_or_line(boxes):
    """真实封面的表格线大多是矩形；只认线段会漏掉绝大部分。"""
    document = make_cover(boxes=boxes)
    report = stamp(document, CoverMarks(score=91))
    assert report.source == "label-lines", f"{boxes} 画的表格线没被识别"
    assert report.score_cell is not None
    assert 460 < report.score_cell.x0 < 490, report.score_cell
    document.close()


@needs_font
def test_rect_table_is_the_regression_case():
    """回归：旧 apply_signature.table_lines 只认 l，矩形线会退回 DEFAULT_CELL。"""
    document = make_cover(boxes="re")
    report = stamp(document, CoverMarks(score=91))
    assert report.source != "default"
    document.close()


@needs_font
def test_falls_back_to_default_when_no_vector_table():
    # 只有标签，无可用于确定单元格的矢量线条。
    document_plain = pymupdf.open()
    plain = document_plain.new_page(width=595, height=842)
    plain.insert_font(fontname="cjk", fontfile=FONT)
    plain.insert_text((436, 92), "分数", fontsize=10.5, fontname="cjk")
    report = stamp(document_plain, CoverMarks(score=91))
    assert report.source == "default"
    document_plain.close()


@needs_font
def test_override_wins_and_is_reported():
    document = make_cover(boxes="re")
    override = CoverOverride(score_cell=(300, 300, 400, 340))
    report = stamp(
        document, CoverMarks(score=88),
        overrides={"000000001001": override}, report_id="000000001001",
    )
    assert report.source == "override"
    assert report.score_cell == pymupdf.Rect(300, 300, 400, 340)
    document.close()


# --- 分数 -------------------------------------------------------------------

@needs_font
def test_score_is_readable_after_stamping():
    document = make_cover()
    stamp(document, CoverMarks(score=91))
    assert "91" in page_text(document)
    document.close()


@needs_font
def test_no_marks_changes_nothing():
    document = make_cover()
    before = page_text(document)
    report = stamp(document, CoverMarks())
    assert page_text(document) == before
    assert report.score_cell is None
    document.close()


# --- 签名 -------------------------------------------------------------------

@needs_font
@needs_pil
def test_signature_adds_image_and_invisible_text(tmp_path):
    document = make_cover()
    before = len(document[0].get_images(full=True))
    stamp(document, CoverMarks(signature_png=signature_png(tmp_path)))
    page = document[0]
    assert len(page.get_images(full=True)) == before + 1
    # 不可见文字层：图看不见，但文字搜得到——verify_batch 的签名检查靠它。
    assert page.search_for(SIGNATURE_NAME)
    document.close()


@needs_font
@needs_pil
def test_missing_signature_file_raises(tmp_path):
    document = make_cover()
    with pytest.raises(StampError):
        stamp(document, CoverMarks(signature_png=str(tmp_path / "nope.png")))
    document.close()


# --- 批改意见 ---------------------------------------------------------------

@needs_font
def test_comment_lines_all_present():
    document = make_cover()
    lines = ["实验记录：完整", "问题与分析：4 题均作答", "加分：+5（排版整齐）", "最终得分：91"]
    report = stamp(document, CoverMarks(comment=lines))
    text = page_text(document)
    assert COMMENT_HEADER in text
    for line in lines:
        assert line.strip() in text, line
    assert report.comment_rect is not None
    document.close()


@needs_font
def test_calibrated_score_replaces_all_stale_draft_score_lines(tmp_path):
    from scripts.batchio import read_cover

    path = tmp_path / "synthetic.pdf"
    with make_cover() as document:
        stamp(document, CoverMarks(
            score=91, comment=["最终得分：70", "记录完整。", "最终得分: 78"],
        ))
        document.save(path)
    with pymupdf.open(path) as saved:
        text = saved[0].get_text()
        assert isinstance(text, str)
        assert text.count("最终得分") == 1
        assert text.rstrip().endswith("最终得分：91")
    facts = read_cover(str(path))
    assert facts.final_score == facts.printed_score == 91


@needs_font
def test_comment_sits_between_signature_and_college():
    document = make_cover()
    report = stamp(document, CoverMarks(comment=["实验记录：完整"]))
    sig = document[0].search_for("手写签名")[0]
    college = document[0].search_for("郑州大学计算机与人工智能学院")[0]
    assert report.comment_rect is not None
    assert report.comment_rect.y0 >= sig.y1
    assert report.comment_rect.y1 <= college.y0
    document.close()


@needs_font
def test_comment_too_long_raises_and_does_not_grow_page():
    """放不下就抛，不偷偷加页、不改 mediabox。"""
    document = make_cover()
    height_before = document[0].rect.height
    pages_before = document.page_count
    huge = ["这是一条特别长的批改意见。" * 200]
    with pytest.raises(StampError):
        stamp(document, CoverMarks(comment=huge))
    assert document[0].rect.height == height_before
    assert document.page_count == pages_before
    document.close()


# --- 不变量 -----------------------------------------------------------------

@needs_font
@needs_pil
def test_page_count_never_changes(tmp_path):
    document = make_cover()
    before = document.page_count
    stamp(document, CoverMarks(score=91, signature_png=signature_png(tmp_path), comment=["记录完整"]))
    assert document.page_count == before
    document.close()


@needs_font
def test_comment_override_top_is_honoured():
    document = make_cover()
    report = stamp(
        document, CoverMarks(comment=["记录完整"]),
        overrides={"000000001002": CoverOverride(comment_top=200)}, report_id="000000001002",
    )
    assert report.comment_rect is not None
    assert report.comment_rect.y0 < 210
    document.close()


def test_empty_document_rejected():
    document = pymupdf.open()
    with pytest.raises(StampError):
        stamp(document, CoverMarks(score=91))
    document.close()


@needs_font
def test_document_round_trips_through_bytes():
    """盖完之后能存成字节再读回来，文字与页数都在——产物是真 PDF。"""
    document = make_cover()
    stamp(document, CoverMarks(score=87))
    data = document.tobytes()
    document.close()
    again = pymupdf.open(stream=data, filetype="pdf")
    assert again.page_count == 1
    assert "87" in again[0].get_text()
    again.close()


# --- 真实封面回归 -----------------------------------------------------------

@pytest.mark.real_data
def test_real_covers_find_the_score_cell(grading_data):
    """真实封面上，分数格必须包住已经印好的那个红分数。

    只读、只定位，不写盘：这些是已发布的产物，不能动。
    """
    from scripts.cover import LABEL_SCORE, _cell_right_of, _label_box

    files = sorted((grading_data["root"] / "实验3批改").glob("*.pdf"))
    checked = 0
    misses = 0
    for path in files:
        document = pymupdf.open(path)
        try:
            page = document[0]
            label = _label_box(page, LABEL_SCORE)
            cell = _cell_right_of(page, label) if label else None
            glyph = _printed_score(page)
            if cell is None or glyph is None:
                continue
            checked += 1
            if not cell.contains(glyph):
                misses += 1
        finally:
            document.close()
    assert checked > 80, f"只核了 {checked} 份，样本太少"
    assert misses == 0, f"分数格定位偏差共 {misses} 份"


def _printed_score(page):
    """页面上那枚偏红的纯数字（各批实测恰好一个）。"""
    import re

    found = set()
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                text = span["text"].strip()
                red, green, blue = (
                    (span["color"] >> 16) & 0xFF, (span["color"] >> 8) & 0xFF, span["color"] & 0xFF
                )
                if (
                    re.fullmatch(r"\d{1,3}", text)
                    and span["size"] >= 14
                    and red > 120 and green < 90 and blue < 90
                ):
                    found.add(pymupdf.Rect(span["bbox"]))
    return found.pop() if len(found) == 1 else None
