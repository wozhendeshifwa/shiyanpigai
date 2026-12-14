# -*- coding: utf-8 -*-
"""正文批注：在报告正文的页面空白处写红字，指出截图或表格的具体问题。

`docs/grading/lab-reports.md`「截图核查」要求逐张核对学生截图，发现错误时
**在截图旁用红字标出**，写清"错在哪里"和"应如何改正"；同页放不下就在首页
批改意见里注明页码、截图位置和具体问题。调用方负责把未放置的批注汇总到封面。

设计取舍
--------
批注要落在"不遮挡原图或正文"的位置，所以先算页面已占用的矩形，再在空白条带里
找一块够大的地方。找不到就退化为文本注释（PyMuPDF 的 Text annotation，读者点开
才看），同时交给调用方汇总到封面。满版且无空白时，图标贴边放置。

不变量
------
1. 批注**不写进页面文字层**，除非确实放在了空白处；被挤成文本注释时它仍是注释，
   不会污染正文可提取文本。
2. 页码从 1 起，越界即抛。
3. 返回放置明细，调用方据此决定哪些要回写封面。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil
from typing import List, Optional, Sequence, Tuple

import pymupdf

from .cover import CJK_FONT_KEY, RED, _cjk_font_path
from .workspace import Note

NOTE_SIZES = (9.0, 8.0)          # 正文批注字号，自上而下试
NOTE_MARGIN = 6.0                # 与已占用矩形的空隙
NOTE_MIN_HEIGHT = 22.0
NOTE_MAX_WIDTH = 210.0
NOTE_MIN_WIDTH = 120.0           # 一栏至少这么宽才值得再排一栏
PAD_X, PAD_Y = 3.0, 2.0          # 文字与外框之间的内边距


@dataclass
class NoteReport:
    """批注放置结果。"""

    placed: List[Tuple[int, int]] = field(default_factory=list)    # (页码, 批注序号)
    annotations: List[Tuple[int, int]] = field(default_factory=list)  # 退化为文本注释的
    unplaced: List[Tuple[int, str]] = field(default_factory=list)  # (页码, 文字)，交给封面


def add_notes(document: pymupdf.Document, notes: Sequence[Note], *, margin: float = 68.0) -> NoteReport:
    """把批注写进 ``document``。

    :param document: 批改副本（原地修改）。
    :param notes: 批注列表；``rect`` 非空时优先用它，否则自动找空白。
    :param margin: 正文左右边距，批注不越过它。
    :raises ValueError: 页码越界。
    :returns: 哪些落在页面上、哪些退化成注释、哪些要回写封面。
    """
    report = NoteReport()
    page_blocks = {}

    for index, note in enumerate(notes):
        if not 1 <= note.page <= document.page_count:
            raise ValueError(f"批注页码 {note.page} 超出文档页数 {document.page_count}")
        page = document[note.page - 1]
        if note.page not in page_blocks:
            page_blocks[note.page] = _occupied(page)
        blockers = page_blocks[note.page]

        anchor = pymupdf.Rect(*note.rect) if note.rect else None
        slot = _place(page, blockers, note.text, margin, anchor)
        if slot is not None:
            report.placed.append((note.page, index))
            blockers.append(slot)
            continue

        annotation = page.add_text_annot(
            _annotation_point(page, margin, blockers),
            note.text,
            icon="Comment",
        )
        annotation.set_colors(stroke=RED)
        annotation.update()
        blockers.append(annotation.rect)
        report.annotations.append((note.page, index))
        # 退化为注释的也要回写封面：读者可能不会点开注释。
        report.unplaced.append((note.page, note.text))

    return report


def _occupied(page) -> List[pymupdf.Rect]:
    """页面上已经占用的矩形：文字、图片、图形。"""
    boxes = [pymupdf.Rect(w[:4]) for w in page.get_text("words") if w[4].strip()]
    boxes += [pymupdf.Rect(item["bbox"]) for item in page.get_image_info()]
    # 单根表格线的矩形宽度或高度为零，按笔画半宽扩展后才能检测相交。
    for drawing in page.get_drawings():
        pad = (drawing.get("width") or 1.0) / 2
        boxes.append(drawing["rect"] + (-pad, -pad, pad, pad))
    boxes += [annot.rect for annot in page.annots()]
    return boxes


def _place(page, blockers, text: str, margin: float, anchor: Optional[pymupdf.Rect]):
    """在页面空白处放一段批注；放不下返回 None。

    ``anchor`` 给定时优先贴在它下方（批注要挨着它评论的截图），否则自下而上扫。
    """
    # PyMuPDF 的写入及文字坐标均以未旋转的页面为准。整框参与避让和边界检查。
    bounds = page.rect * page.derotation_matrix
    margin = max(1.0, margin)
    width = min(NOTE_MAX_WIDTH, bounds.width - 2 * margin)
    if width < NOTE_MIN_WIDTH:
        return None
    for size in NOTE_SIZES:
        needed = _measure(page, text, size, width - 2 * PAD_X)
        height = max(NOTE_MIN_HEIGHT, ceil(needed) + 2 * PAD_Y)
        for frame in _candidates(bounds, margin, width, height, anchor):
            if not bounds.contains(frame) or (anchor is not None and frame.intersects(anchor)):
                continue
            if any(frame.intersects(b) for b in blockers):
                continue
            if _write(page, frame, text, size):
                return frame
    return None


def _candidates(bounds, margin, width, height, anchor):
    """候选位置：先锚点下方，再自下而上扫两栏。

    靠右时把整个框向左移，所有候选框都保持测量时的宽度。
    """
    right = bounds.width - margin
    if anchor is not None:
        left = min(max(margin, anchor.x0), right - width)
        for y in (anchor.y1 + NOTE_MARGIN, anchor.y0 - height - NOTE_MARGIN):
            yield pymupdf.Rect(left, y, left + width, y + height)

    columns = [margin]
    right_column_start = margin + width + NOTE_MARGIN
    if right_column_start + NOTE_MIN_WIDTH <= right:
        columns.append(min(right_column_start, right - width))

    y = bounds.height - 40 - height
    while y > 60:
        for left in columns:
            yield pymupdf.Rect(left, y, left + width, y + height)
        y -= height + NOTE_MARGIN


def _measure(page, text: str, size: float, width: float) -> float:
    probe = 2000.0
    shape = page.new_shape()
    remaining = shape.insert_textbox(
        pymupdf.Rect(0, 0, width, probe), text,
        fontname=CJK_FONT_KEY, fontfile=_cjk_font_path(), fontsize=size, color=RED,
    )
    shape.finish()
    return probe - remaining


def _write(page, frame, text: str, size: float) -> bool:
    """文字和红框一起提交。排版溢出时丢弃整个形状，继续尝试其他位置。"""
    shape = page.new_shape()
    remaining = shape.insert_textbox(
        frame + (PAD_X, PAD_Y, -PAD_X, -PAD_Y), text,
        fontname=CJK_FONT_KEY, fontfile=_cjk_font_path(), fontsize=size, color=RED,
    )
    if remaining < 0:
        return False
    shape.draw_rect(frame)
    shape.finish(color=RED, width=0.5)
    shape.commit()
    return True


def _annotation_point(page, margin: float, blockers) -> pymupdf.Point:
    """注释图标在阅读器中始终朝上。先在可见页面的两侧找空位，再转回写入坐标。"""
    side = 20  # 为 Comment 图标留出空隙
    last_x = max(0, page.rect.width - side)
    inset = min(max(0, margin - 24), last_x)
    rows = range(0, max(0, int(page.rect.height) - side) + 1, side + 2)
    for y in rows:
        for x in (inset, last_x - inset, 0, last_x):
            slot = pymupdf.Rect(x, y, x + side, y + side) * page.derotation_matrix
            if not any(slot.intersects(b) for b in blockers):
                return pymupdf.Point(x, y) * page.derotation_matrix

    # 满版截图没有空白边距，仍保留可点击的注释，按本页注释数错开。
    index = sum(1 for _ in page.annots())
    return pymupdf.Point(0, rows[index % len(rows)]) * page.derotation_matrix
