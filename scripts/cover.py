# -*- coding: utf-8 -*-
"""封面盖章：把「分数」「教师签名」「批改意见」放到批改副本首页上。

这是封面版面的唯一实现。调用方只需说"这份报告要盖什么"，格子定位、避让、
字号收缩都在里面。

识别线段和矩形绘制的表格。已发布的批改副本保持原样。
排版使用 Windows 黑体 simhei.ttf。签名另需 Pillow 和调用方提供的本地 PNG。

不变量
------
1. 盖章**不改页数**。批改意见放不下就抛 :class:`StampError`，不偷偷加页、不改 mediabox。
2. 盖签名必定同时留下不可见文字层，否则 `verify_batch.py` 的签名检查会失效。
3. 未提供例外格子且无法识别表格时使用默认位置，在结果中标记来源。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Mapping, Optional, Sequence, Tuple

import pymupdf

from .batchio import COMMENT_HEADER, SCORE_PATTERN, SIGNATURE_NAME

# 深红色接近签字笔，打印时不会过艳。
RED = (0.76, 0.0, 0.0)
INK_SIZE = 17                     # 分数那枚红字的字号
COMMENT_SIZES = (10.0, 9.0, 8.0)  # 批改意见的字号，自上而下试
COMMENT_LINE_HEIGHT = 1.25
SIGNATURE_PAD = 6.0               # 与格线留的空隙
SIGNATURE_SCALE = 0.85            # 再缩一圈，四周留白
SIGNATURE_BASELINE_GAP = 4.0
CJK_FONT_PATH = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "simhei.ttf")

# 没有矢量表格线时的兜底格子（只在确实算不出时使用，且会记进 StampReport.source）。
DEFAULT_SIGNATURE_CELL = pymupdf.Rect(473.8, 113.1, 566.4, 156.1)
DEFAULT_SCORE_CELL = pymupdf.Rect(473.8, 68.0, 566.4, 110.0)

# 相隔不到这个距离的两条线算同一条（矩形边常被描两遍）。
LINE_MERGE_TOLERANCE = 1.2
# 厚度不到这个值的矩形当作「一条线」：横线常被画成高 0.7pt 的矩形。
THIN_RECT = 2.0

LABEL_SCORE = ("分数",)
LABEL_SIGNATURE = ("教师", "签名", "教师签名")
TEXT_ANCHOR_SIGNATURE = "手写签名"
TEXT_ANCHOR_COLLEGE = "郑州大学计算机与人工智能学院"

CJK_FONT_KEY = "cover-cjk"
_ASCII_FONT = "helv"


class StampError(ValueError):
    """封面盖不上：格子找不到、意见放不下、签名图读不了。"""


@dataclass(frozen=True)
class CoverMarks:
    """要盖上去的内容。缺省的项就不盖。"""

    score: Optional[int] = None
    signature_png: Optional[str] = None
    comment: Optional[Sequence[str]] = None   # 逐行；不含表头


@dataclass(frozen=True)
class CoverOverride:
    """个别封面的例外格子，由调用方按学号给出。"""

    score_cell: Optional[Tuple[float, float, float, float]] = None
    signature_cell: Optional[Tuple[float, float, float, float]] = None
    comment_top: Optional[float] = None


@dataclass
class StampReport:
    """盖完之后的事实，dry-run 与 --apply 都拿得到。"""

    score_cell: Optional[pymupdf.Rect] = None
    signature_cell: Optional[pymupdf.Rect] = None
    comment_rect: Optional[pymupdf.Rect] = None
    source: str = "label-lines"       # label-lines | default | override
    comment_size: Optional[float] = None
    warnings: List[str] = field(default_factory=list)


def stamp(
    document: pymupdf.Document,
    marks: CoverMarks,
    *,
    overrides: Optional[Mapping[str, CoverOverride]] = None,
    report_id: Optional[str] = None,
) -> StampReport:
    """在首页盖上分数、签名、批改意见。原地修改 ``document``。

    :param document: 批改副本（会被改）。
    :param marks: 要盖的内容。
    :param overrides: 学号 → 例外格子。
    :param report_id: 学号，用于查 ``overrides``。
    :raises StampError: 盖不上；文档未被保存，调用方可以放弃这份。
    """
    if document.page_count == 0:
        raise StampError("文档没有页")
    page = document[0]
    override = (overrides or {}).get(report_id or "", CoverOverride())
    report = StampReport()

    _ensure_cjk_font(page)

    if marks.score is not None:
        cell, source = _locate(page, LABEL_SCORE, override.score_cell, DEFAULT_SCORE_CELL)
        if cell is None:
            raise StampError(f"找不到「分数」格，且没有为 {report_id or '该报告'} 提供 override")
        report.score_cell = cell
        report.source = source
        _draw_score(page, cell, marks.score)

    if marks.signature_png is not None:
        if not os.path.exists(marks.signature_png):
            raise StampError(f"签名图不存在：{marks.signature_png}")
        cell, source = _locate(
            page, LABEL_SIGNATURE, override.signature_cell, DEFAULT_SIGNATURE_CELL
        )
        if cell is None:
            raise StampError(f"找不到「教师签名」格，且没有为 {report_id or '该报告'} 提供 override")
        report.signature_cell = cell
        if marks.score is None:
            report.source = source
        _draw_signature(page, cell, marks.signature_png)

    if marks.comment:
        rect, size = _draw_comment(page, marks.comment, marks.score, override.comment_top)
        report.comment_rect = rect
        report.comment_size = size

    return report


# --- 定位 -------------------------------------------------------------------

def _table_lines(page, region: pymupdf.Rect) -> Tuple[List[float], List[float]]:
    """region 内的水平/竖直线——线段（l）和矩形边（re）都算。

    真实封面的表格线大多是矩形，只认线段会漏掉绝大部分。
    """
    vertical, horizontal = [], []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                start, end = item[1], item[2]
                if abs(start.x - end.x) < 0.6:
                    _add_line(vertical, start.x, min(start.y, end.y), max(start.y, end.y),
                              region, horizontal_axis=False)
                elif abs(start.y - end.y) < 0.6:
                    _add_line(horizontal, start.y, min(start.x, end.x), max(start.x, end.x),
                              region, horizontal_axis=True)
            elif item[0] == "re":
                rect = item[1]
                # 细长矩形是「一条线」，不是格子：一条横线常被画成高 0.7pt 的矩形，
                # 它的竖直短边不是格线，收进来会凭空多出一条竖线（实测把签名格
                # 的右边界从 566.4 拉到 505.3）。只取长边。
                if rect.height <= THIN_RECT:
                    _add_line(horizontal, (rect.y0 + rect.y1) / 2, rect.x0, rect.x1,
                              region, horizontal_axis=True)
                elif rect.width <= THIN_RECT:
                    _add_line(vertical, (rect.x0 + rect.x1) / 2, rect.y0, rect.y1,
                              region, horizontal_axis=False)
                else:
                    for edge_x in (rect.x0, rect.x1):
                        _add_line(vertical, edge_x, rect.y0, rect.y1, region, horizontal_axis=False)
                    for edge_y in (rect.y0, rect.y1):
                        _add_line(horizontal, edge_y, rect.x0, rect.x1, region, horizontal_axis=True)
    return _cluster(vertical), _cluster(horizontal)


def _cluster(values: Sequence[float], tolerance: float = LINE_MERGE_TOLERANCE) -> List[float]:
    """把挨得很近的线合成一条。

    矩形边常被描两遍（473.73 与 473.74 都在），不合并就会把两条几乎重合的线
    当成格子的左右边界，导致格宽只有 0.01pt。
    """
    merged: List[float] = []
    for value in sorted(values):
        if not merged or value - merged[-1] > tolerance:
            merged.append(value)
        else:
            merged[-1] = (merged[-1] + value) / 2
    return merged


def _add_line(bucket, position, low, high, region, *, horizontal_axis):
    if horizontal_axis:
        inside = region.y0 <= position <= region.y1 and high >= region.x0 and low <= region.x1
    else:
        inside = region.x0 <= position <= region.x1 and high >= region.y0 and low <= region.y1
    if inside:
        bucket.append(position)


def _label_box(page, words: Sequence[str], y_max: float = 300) -> Optional[pymupdf.Rect]:
    boxes = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                if span["text"].strip() in words and span["bbox"][1] < y_max:
                    boxes.append(pymupdf.Rect(span["bbox"]))
    if not boxes:
        return None
    boxes.sort(key=lambda r: r.y0)
    return pymupdf.Rect(
        min(b.x0 for b in boxes), min(b.y0 for b in boxes),
        max(b.x1 for b in boxes), max(b.y1 for b in boxes),
    )


def _cell_right_of(page, label: pymupdf.Rect) -> Optional[pymupdf.Rect]:
    region = pymupdf.Rect(
        label.x0 - 6, max(0, label.y0 - 130),
        min(page.rect.x1, label.x1 + 330), label.y1 + 130,
    )
    vertical, horizontal = _table_lines(page, region)
    center_y = (label.y0 + label.y1) / 2
    right_of = [x for x in vertical if x > label.x1 - 2]
    if len(right_of) < 2:
        return None
    left, right = right_of[0], right_of[1]
    top = max([y for y in horizontal if y <= center_y], default=None)
    bottom = min([y for y in horizontal if y > center_y], default=None)
    if top is None or bottom is None or right - left < 20 or bottom - top < 12:
        return None
    return pymupdf.Rect(left, top, right, bottom)


def _locate(page, words, override_cell, fallback):
    """返回 ``(cell, source)``；算不出时退回兜底格子并标记来源。"""
    if override_cell is not None:
        return pymupdf.Rect(*override_cell), "override"
    label = _label_box(page, words)
    cell = _cell_right_of(page, label) if label else None
    if cell is not None:
        return cell, "label-lines"
    return pymupdf.Rect(fallback), "default"


# --- 绘制 -------------------------------------------------------------------

def _ensure_cjk_font(page) -> None:
    page.insert_font(fontname=CJK_FONT_KEY, fontfile=_cjk_font_path())


def _cjk_font_path() -> str:
    if not os.path.exists(CJK_FONT_PATH):
        raise StampError(f"中文字体不存在：{CJK_FONT_PATH}")
    return CJK_FONT_PATH


def _draw_score(page, cell: pymupdf.Rect, score: int) -> None:
    text = str(score)
    width = pymupdf.get_text_length(text, fontname=_ASCII_FONT, fontsize=INK_SIZE)
    x = (cell.x0 + cell.x1) / 2 - width / 2
    baseline = (cell.y0 + cell.y1) / 2 + INK_SIZE * 0.35
    page.insert_text((x, baseline), text, fontsize=INK_SIZE, fontname=_ASCII_FONT, color=RED)


def _draw_signature(page, cell: pymupdf.Rect, signature_png: str) -> None:
    from PIL import Image

    with Image.open(signature_png) as image:
        aspect = image.width / image.height

    inner = pymupdf.Rect(
        cell.x0 + SIGNATURE_PAD, cell.y0 + SIGNATURE_PAD,
        cell.x1 - SIGNATURE_PAD, cell.y1 - SIGNATURE_PAD,
    )
    box = _fit(inner, aspect, SIGNATURE_SCALE)
    page.insert_image(box, filename=signature_png, keep_proportion=True)
    # 保留可检索的教师姓名，供批次校验读取。
    page.insert_text(
        (cell.x0 + SIGNATURE_PAD, cell.y1 - SIGNATURE_BASELINE_GAP),
        SIGNATURE_NAME, fontsize=9, fontname=CJK_FONT_KEY, render_mode=3,
    )


def _fit(rect: pymupdf.Rect, aspect: float, scale: float = 1.0) -> pymupdf.Rect:
    width, height = rect.width, rect.height
    if width / height > aspect:
        new_w, new_h = height * aspect, height
    else:
        new_w, new_h = width, width / aspect
    new_w, new_h = new_w * scale, new_h * scale
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    return pymupdf.Rect(cx - new_w / 2, cy - new_h / 2, cx + new_w / 2, cy + new_h / 2)


def _draw_comment(page, lines: Sequence[str], score: Optional[int], override_top: Optional[float]):
    """把批改意见放在封面上。放不下就抛，不加页。

    ``docs/grading/lab-reports.md`` 规定批改意见以「最终得分：N」收尾，而
    ``verify_batch.py`` 靠这一行读分。所以由本模块负责补上，不让调用方记得——
    漏了会让整批校验失败。
    """
    body = list(lines)
    if score is not None:
        # 正文回写可能提到「最终得分」，仅把独立的分数行移至末尾。
        for i, line in enumerate(body):
            if SCORE_PATTERN.fullmatch(line.strip()):
                body.append(body.pop(i))
                break
        else:
            body.append(f"最终得分：{score}")
    text = "\n".join([COMMENT_HEADER, *body])
    margin = 96
    width = page.rect.width - 2 * margin

    # 先试签名与学院名之间；放不下再退到学院名下方。两处都不够就抛。
    bands = []
    if override_top is not None:
        bands.append(_comment_band(page, override_top))
    else:
        bands.append(_comment_band(page, None))
        below = _comment_band_below_college(page)
        if below != bands[0]:
            bands.append(below)

    for top, bottom in bands:
        available = bottom - top
        if available <= 0:
            continue
        for size in COMMENT_SIZES:
            needed = _measure(page, text, size, width)
            if needed <= available:
                return _write(page, text, size, top, width, needed), size

    raise StampError(
        "批改意见放不下：签名下方与学院名下方都试过。缩短意见，或改用正文批注。"
    )


def _measure(page, text: str, size: float, width: float) -> float:
    """这段文本在给定宽度下要占多高。

    ``insert_textbox`` 返回剩余空间：给一个足够高的框，「需要的高度 = 框高 − 剩余」。
    不自己算行高，因为中英文混排的折行不好猜。
    """
    probe_height = 5000.0
    shape = page.new_shape()
    remaining = shape.insert_textbox(
        pymupdf.Rect(0, 0, width, probe_height), text,
        fontname=CJK_FONT_KEY, fontfile=_cjk_font_path(), fontsize=size, color=RED,
    )
    shape.finish()          # 未 commit，不会落到页面上
    return probe_height - remaining


def _comment_band(page, override_top: Optional[float]) -> Tuple[float, float]:
    """可放批改意见的纵向范围：签名文字下方到学院名上方。

    优先使用签名与学院名之间的空白，放不下再尝试学院名与页脚之间的空白。
    """
    if override_top is not None:
        return override_top, page.rect.height - 40
    bottom_limit = page.rect.height - 40
    anchors = page.search_for(TEXT_ANCHOR_SIGNATURE)
    floor = (max(r.y1 for r in anchors) if anchors else page.rect.height * 0.62) + 12
    college = [r for r in page.search_for(TEXT_ANCHOR_COLLEGE) if r.y0 > floor]
    if not college:
        return floor, bottom_limit
    ceiling = min(r.y0 for r in college) - 8
    return floor, ceiling


def _comment_band_below_college(page) -> Tuple[float, float]:
    """学院名下方的备用空间。"""
    college = page.search_for(TEXT_ANCHOR_COLLEGE)
    top = (max(r.y1 for r in college) + 8) if college else page.rect.height * 0.72
    return top, page.rect.height - 40


def _write(page, text: str, size: float, top: float, width: float, height: float) -> pymupdf.Rect:
    """落文本并画红框，返回框的矩形。"""
    zone = pymupdf.Rect(96, top, 96 + width, top + height)
    shape = page.new_shape()
    remaining = shape.insert_textbox(
        zone, text, fontname=CJK_FONT_KEY, fontfile=_cjk_font_path(),
        fontsize=size, color=RED,
    )
    if remaining < 0:
        raise StampError("批改意见放不下（textbox 溢出）")
    frame = pymupdf.Rect(zone.x0 - 6, top - 4, zone.x1 + 6, top + height + 4)
    shape.draw_rect(frame)
    shape.finish(color=RED, width=0.7)
    shape.commit()
    return frame
