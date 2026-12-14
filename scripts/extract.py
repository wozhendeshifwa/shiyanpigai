# -*- coding: utf-8 -*-
"""从 PDF 提取页文本和截图的页码、面积，供度量与共用文本分析。"""
from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import pymupdf

# 文件名：学号_姓名_实验N报告.pdf，分隔符有 _ 和 - 两种
NAME_PATTERN = re.compile(r"^(\d{12})[_-](.+?)[_-]实验\s*(\d+)")

# 截图判定：太小的是图标/印章，页首一小块是模板 logo
MIN_SHOT_AREA = 4000
HEADER_LOGO_BAND = 60
HEADER_LOGO_AREA = 20000


@dataclass(frozen=True)
class Shot:
    page: int      # 1 起
    area: float


@dataclass(frozen=True)
class Report:
    filename: str
    sid: Optional[str]
    student: Optional[str]
    experiment_no: Optional[int]
    pages: Tuple[str, ...]
    shots: Tuple[Shot, ...]

    @property
    def text(self) -> str:
        return "\n".join(self.pages)


def read_reports(directories: Sequence[str]) -> List[Report]:
    """读若干提交目录里的全部 PDF，按学号、文件名排序。"""
    reports: List[Report] = []
    for directory in directories:
        for path in sorted(glob.glob(os.path.join(directory, "*.pdf"))):
            reports.append(read_report(path))
    reports.sort(key=lambda r: (r.sid or "9999", r.filename))
    return reports


def read_report(path: str) -> Report:
    filename = os.path.basename(path)
    match = NAME_PATTERN.match(filename)
    pages: List[str] = []
    shots: List[Shot] = []
    with pymupdf.open(path) as document:
        for index in range(document.page_count):
            page = document[index]
            text = page.get_text("text")
            if not isinstance(text, str):
                raise TypeError("PDF 页文本格式异常")
            pages.append(text)
            for info in page.get_image_info():
                x0, y0, x1, y1 = info["bbox"]
                area = (x1 - x0) * (y1 - y0)
                if area < MIN_SHOT_AREA:
                    continue
                if y0 < HEADER_LOGO_BAND and area < HEADER_LOGO_AREA:
                    continue
                shots.append(Shot(page=index + 1, area=area))
    return Report(
        filename=filename,
        sid=match.group(1) if match else None,
        student=match.group(2) if match else None,
        experiment_no=int(match.group(3)) if match else None,
        pages=tuple(pages),
        shots=tuple(shots),
    )
