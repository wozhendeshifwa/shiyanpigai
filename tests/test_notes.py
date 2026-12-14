# -*- coding: utf-8 -*-
"""`scripts.notes` 的测试：正文批注不能丢、不能盖正文。"""
from __future__ import annotations

import os

import pytest

import pymupdf

from scripts.cover import CJK_FONT_PATH as FONT
from scripts.notes import add_notes
from scripts.workspace import Note

needs_font = pytest.mark.skipif(not os.path.exists(FONT), reason="没有中文字体")


def blank_document(pages=3):
    document = pymupdf.open()
    for _ in range(pages):
        page = document.new_page(width=595, height=842)
        page.insert_font(fontname="cover-cjk", fontfile=FONT)
        page.insert_text((100, 80), "正文内容", fontsize=12, fontname="cover-cjk")
    return document


@needs_font
def test_note_lands_on_its_page():
    document = blank_document(3)
    report = add_notes(document, [Note(page=2, rect=None, text="第2页：截图不清楚。")])
    assert report.placed == [(2, 0)]
    assert document[1].search_for("截图不清楚")
    document.close()


@needs_font
def test_note_does_not_overlap_body_text():
    """批注不能盖在正文上。"""
    document = blank_document(1)
    page = document[0]
    add_notes(document, [Note(page=1, rect=None, text="批注：核对表 3.1。")])
    body = page.search_for("正文内容")[0]
    frame = page.search_for("批注：核对表")[0]
    assert not frame.intersects(body)
    document.close()


@needs_font
def test_note_avoids_horizontal_table_line():
    """矢量横线自身的外接矩形高度为零，线条笔画仍占空间。"""
    with blank_document(1) as document:
        page = document[0]
        page.draw_line((50, 350), (540, 350), width=2)
        report = add_notes(document, [Note(1, (80, 300, 500, 340), "请核对表格。")])
        assert report.placed == [(1, 0)]
        frame = page.get_drawings()[-1]["rect"]
        assert not frame.intersects(pymupdf.Rect(50, 349, 540, 351))


@needs_font
def test_many_notes_all_get_a_place():
    """同一页多条批注要各占一处，不能互相覆盖。"""
    document = blank_document(1)
    notes = [Note(page=1, rect=None, text=f"第{i}条：请补截图。") for i in range(8)]
    report = add_notes(document, notes)
    assert len(report.placed) == 8
    frames = [d["rect"] for d in document[0].get_drawings()]
    assert len(frames) == 8
    assert all(not frame.intersects(other) for i, frame in enumerate(frames) for other in frames[:i])
    document.close()


@needs_font
def test_page_out_of_range_raises():
    document = blank_document(2)
    with pytest.raises(ValueError):
        add_notes(document, [Note(page=9, rect=None, text="越界")])
    document.close()


@needs_font
@pytest.mark.parametrize("anchor", [
    (80, 300, 500, 340),    # 正常锚点
    (518, 100, 526, 130),   # 右侧余宽不足
    (200, 800, 400, 836),   # 下方已无空间
])
def test_anchored_note_is_readable_inside_saved_page(anchor):
    text = "截图未显示接口名，请补上接口名。"
    with blank_document(1) as document:
        page = document[0]
        page.draw_rect(anchor, fill=(0.7, 0.7, 0.7))
        report = add_notes(document, [Note(page=1, rect=anchor, text=text)])
        data = document.tobytes()

    with pymupdf.open(stream=data, filetype="pdf") as saved:
        page = saved[0]
        assert saved.page_count == 1
        assert report.placed == [(1, 0)]
        assert report.annotations == report.unplaced == []
        hits = page.search_for(text)
        assert hits
        frame = page.get_drawings()[-1]["rect"]
        assert page.rect.contains(frame)
        assert all(frame.contains(hit) for hit in hits)
        assert not frame.intersects(pymupdf.Rect(anchor))
        assert not frame.intersects(page.search_for("正文内容")[0])


@needs_font
def test_empty_notes_changes_nothing():
    document = blank_document(1)
    before = document[0].get_text()
    report = add_notes(document, [])
    assert document[0].get_text() == before
    assert report.placed == [] and report.annotations == [] and report.unplaced == []
    document.close()


@needs_font
def test_page_count_unchanged():
    document = blank_document(2)
    add_notes(document, [Note(page=1, rect=None, text="批注。"), Note(page=2, rect=None, text="批注二。")])
    assert document.page_count == 2
    document.close()


@needs_font
def test_no_space_between_lines_of_text_falls_back_to_annotation():
    with blank_document(1) as document:
        page = document[0]
        for y in range(60, 820, 12):
            page.insert_text((60, y), "占位" * 40, fontsize=9, fontname="cover-cjk")
        report = add_notes(document, [Note(page=1, rect=None, text="放不下的批注。")])
        assert report.annotations == [(1, 0)]
        assert report.unplaced == [(1, "放不下的批注。")]


@needs_font
@pytest.mark.parametrize("width, height", [(595, 842), (160, 104)])
def test_crowded_page_retains_readable_annotations_and_reports_them_for_cover(width, height):
    """正文放不下时保留两条可点击的注释，不盖住已占用区域。"""
    texts = ["截图模糊，请重新截取。", "接口名缺失，请补上接口名。"]
    occupied = pymupdf.Rect(0, 0, width - 60, height)
    with pymupdf.open() as document:
        page = document.new_page(width=width, height=height)
        page.draw_rect(occupied, fill=(0.7, 0.7, 0.7))
        report = add_notes(document, [Note(page=1, rect=None, text=text) for text in texts])
        data = document.tobytes()

    assert report.placed == []
    assert report.annotations == [(1, 0), (1, 1)]
    assert report.unplaced == [(1, text) for text in texts]
    with pymupdf.open(stream=data, filetype="pdf") as saved:
        page = saved[0]
        assert saved.page_count == 1
        text = page.get_text()
        assert isinstance(text, str) and not text.strip()
        annotations = list(page.annots())
        assert [a.info["content"] for a in annotations] == texts
        assert all(page.rect.contains(a.rect) for a in annotations)
        assert all(not occupied.intersects(a.rect) for a in annotations)
        assert not annotations[0].rect.intersects(annotations[1].rect)
