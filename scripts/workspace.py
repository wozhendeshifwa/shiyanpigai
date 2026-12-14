# -*- coding: utf-8 -*-
"""批次工作区：按同一份清点校验两个模型各自的复核草稿。

工作区用清点记录提交，用逐份草稿记录批改结论。即使在优化模式下也校验字段。

``load_rounds()`` 只接受完整双轮，按 Flash、Plus 顺序返回两个工作区。
两轮同一位置对应同一份报告。历史单轮草稿仍用 ``load_workspace()``。

历史批次的 strict 语义
-----------
默认 ``strict=True``：任何问题都抛 :class:`WorkspaceError`，消息列出全部问题。
使用 ``strict=False`` 检查历史批次时，问题记录在 Workspace.problems。
清点或评分字段不可用时跳过对应条目，反馈有误时保留可评分的结论并剔除无效反馈。
清点整体不可读或草稿目录不可用时，两种模式都抛 WorkspaceError。
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .adapters import from_lab3_draft
from .batchio import COMMENT_HEADER, NAME_PATTERN, SCORE_PATTERN, unique_fields
from .gradebook import SID_PATTERN
from .score import FLASH_MODEL, PLUS_MODEL, Review, ReviewError, raw_score

ROSTER_NAME = "清点.json"
DRAFT_DIR = "复核草稿"
DRAFT_PATTERN = re.compile(r"^(\d{3})\.json$")
Roster = Dict[int, Optional[Dict[str, Any]]]
KNOWN_QUESTIONS = {1: 4, 2: 4, 3: 5}


class WorkspaceError(ValueError):
    """工作区里有一批问题；消息里列出全部。"""


@dataclass(frozen=True)
class Note:
    """正文批注：第几页、锚点矩形（None = 自动找位置）、文字。"""

    page: int
    rect: Optional[Tuple[float, float, float, float]]
    text: str


@dataclass(frozen=True)
class Entry:
    """一名学生的清点信息 + 它的批改呈现内容。"""

    id: int
    sid: str
    cls: int
    filename: str
    pages: int
    comment_lines: Tuple[str, ...]
    notes: Tuple[Note, ...]
    input_digest: Optional[str] = None

    @property
    def label(self) -> str:
        return f"{self.id:03d}（{self.sid}）"


@dataclass(frozen=True)
class Workspace:
    root: Path
    entries: Tuple[Entry, ...]          # 按 id 升序，即发布顺序
    reviews: Tuple[Review, ...]         # 与 entries 一一对应
    problems: Tuple[str, ...]           # 全部问题；strict 下非空即已抛

    def __len__(self) -> int:
        return len(self.entries)


def review_target(root: Path, number: int, question_count: int) -> tuple[int, int, str]:
    """返回供本机核对的实验号、页数和原件名。"""
    problems: List[str] = []
    roster, experiment = _read_roster(root, problems)
    record = roster.get(number)
    if problems or record is None or experiment is None:
        raise WorkspaceError("请检查清点和报告编号")
    if question_count < 1 or question_count != KNOWN_QUESTIONS.get(experiment, question_count):
        raise WorkspaceError("题数与实验不符")
    return experiment, record["pages"], record["filename"]


def load_rounds(root: Path | str) -> tuple[Workspace, Workspace]:
    """读取两轮独立草稿，拒绝缺轮、混入额外草稿或同份报告的两轮题数不符。"""
    root = Path(root)
    problems: List[str] = []
    roster, experiment = _read_roster(root, problems)
    try:
        folders = {p.name for p in (root / DRAFT_DIR).iterdir()
                   if p.is_dir() or p.suffix.lower() == ".json"}
    except OSError:
        raise WorkspaceError(f"无法读取 {DRAFT_DIR} 目录") from None
    if folders != {FLASH_MODEL, PLUS_MODEL}:
        problems.append(f"{DRAFT_DIR} 应仅有 {FLASH_MODEL} 和 {PLUS_MODEL} 两轮目录，不能混入旧草稿")
    if problems:
        raise WorkspaceError("；".join(problems))

    def read_round(model: str) -> Workspace:
        try:
            return _load_drafts(root, roster, experiment, [], strict=True, model=model)
        except WorkspaceError as error:
            raise WorkspaceError(f"{model}：{error}") from None

    flash = read_round(FLASH_MODEL)
    plus = read_round(PLUS_MODEL)
    for first_entry, second_entry in zip(flash.entries, plus.entries, strict=True):
        if first_entry.input_digest != second_entry.input_digest:
            raise WorkspaceError(f"{first_entry.id:03d} 两轮复核材料不一致")
    # 两轮均按同一份清点的编号升序载入，实验四至六尚无固定题数。
    for first, second in zip(flash.reviews, plus.reviews, strict=True):
        if len(first.questions) != len(second.questions):
            raise WorkspaceError(f"{first.report_id} 两轮题数不一致")
    return flash, plus


def load_workspace(root: Path | str, *, strict: bool = True) -> Workspace:
    """读一个历史单轮批次工作区。

    :param root: 含 ``清点.json`` 与 ``复核草稿/`` 的目录。
    :param strict: True 时有问题就抛；False 只收集到 ``problems``。
    :raises WorkspaceError: ``strict`` 且发现任何问题，或工作区本身不可读。
    """
    root = Path(root)
    problems: List[str] = []
    roster, experiment = _read_roster(root, problems)
    return _load_drafts(root, roster, experiment, problems, strict=strict)


def validate_round_draft(
    draft: dict, *, model: str, entry_id: int, pages: int, question_count: int,
) -> None:
    """在单轮草稿落盘前，按本次指定的模型和这份报告的实际信息校验。"""
    if model not in (FLASH_MODEL, PLUS_MODEL):
        raise WorkspaceError("model 不是指定的两轮模型")
    if type(entry_id) is not int or not 0 <= entry_id <= 999:
        raise WorkspaceError("entry_id 应能对应三位草稿编号")
    if type(pages) is not int or pages <= 0:
        raise WorkspaceError("pages 应为正整数")
    if type(question_count) is not int or question_count <= 0:
        raise WorkspaceError("question_count 应为正整数")
    if not isinstance(draft, dict):
        raise WorkspaceError("草稿应为 JSON 对象")
    problems: List[str] = []
    _parse_draft(draft, f"{entry_id:03d}", entry_id, pages, question_count, problems, model=model)
    if problems:
        raise WorkspaceError(f"{model}：" + "；".join(problems))


def _load_drafts(
    root: Path, roster: Roster, experiment: Optional[int], problems: List[str],
    *, strict: bool, model: Optional[str] = None,
) -> Workspace:
    entries: List[Entry] = []
    reviews: List[Review] = []
    expected_count = KNOWN_QUESTIONS.get(experiment) if experiment is not None else None
    drafts, on_disk = _read_drafts(root, problems, model=model)

    for missing in sorted(roster.keys() - on_disk):
        problems.append(f"{missing:03d} 清点里有，但 {DRAFT_DIR} 里没有草稿")
    for extra in sorted(on_disk - roster.keys()):
        problems.append(f"{extra:03d} {DRAFT_DIR} 里有草稿，但清点里没有这个人")

    for number in sorted(roster.keys() & drafts.keys()):
        record = roster[number]
        draft = drafts[number]
        label = f"{number:03d}" if record is None else f"{number:03d}（{record['sid']}）"
        pages = record["pages"] if record is not None else None
        review, lines, notes = _parse_draft(
            draft, label, number, pages, expected_count, problems, model=model,
        )
        if record is None or review is None:
            continue
        entries.append(Entry(
            id=number,
            sid=record["sid"],
            cls=record.get("cls", 0),
            filename=record["filename"],
            pages=record["pages"],
            comment_lines=lines,
            notes=notes,
            input_digest=draft.get("input_sha256") if model else None,
        ))
        reviews.append(review)

    if problems and strict:
        raise WorkspaceError(f"工作区有 {len(problems)} 处问题：" + "；".join(problems))

    return Workspace(
        root=root, entries=tuple(entries), reviews=tuple(reviews), problems=tuple(problems)
    )


# --- 读取 -------------------------------------------------------------------

def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    except OSError:
        raise WorkspaceError(f"无法读取 {path.name}") from None
    except (ValueError, RecursionError):
        raise WorkspaceError(f"{path.name} 不是可读取的 UTF-8 JSON 或存在字段重复") from None


def _read_roster(
    root: Path, problems: List[str],
) -> Tuple[Roster, Optional[int]]:
    data = _read_json(root / ROSTER_NAME)
    if not isinstance(data, list) or not data:
        raise WorkspaceError(f"{ROSTER_NAME} 应是非空数组")
    # 有编号但清点信息无效时，仍检查对应的草稿，避免误报为多余草稿。
    roster: Roster = {}
    seen_sids: Dict[str, int] = {}
    experiments: set[int] = set()
    for index, entry in enumerate(data):
        label = f"{ROSTER_NAME}[{index}]"
        if not isinstance(entry, dict):
            problems.append(f"{label} 应为 JSON 对象")
            continue
        before = len(problems)
        number = entry.get("id")
        sid = entry.get("sid")
        filename = entry.get("filename")
        pages = entry.get("pages")
        if not isinstance(sid, str) or not SID_PATTERN.fullmatch(sid):
            problems.append(f"{label} sid 应为 12 位数字字符串")
        if (not isinstance(filename, str) or PureWindowsPath(filename).name != filename
                or ":" in filename or "\0" in filename or not filename.lower().endswith(".pdf")):
            problems.append(f"{label} filename 应为不含路径的 PDF 文件名")
        else:
            match = NAME_PATTERN.match(filename)
            if not match or match.group(1) != sid:
                problems.append(f"{label} filename 与清点中的 sid 不对应")
            elif filename.lower().endswith("_批改.pdf"):
                problems.append(f"{label} filename 不能用批改副本代替原件")
            elif match.group(3) not in {"1", "2", "3", "4", "5", "6"}:
                problems.append(f"{label} filename 实验号应为 1 至 6")
            else:
                experiments.add(int(match.group(3)))
        if type(pages) is not int or pages <= 0:
            problems.append(f"{label} pages 应为正整数")
        if "cls" in entry and type(entry["cls"]) is not int:
            problems.append(f"{label} cls 应为整数")
        if type(number) is not int or not 0 <= number <= 999:
            problems.append(f"{label} id 应能对应三位草稿编号")
            continue
        if number in roster:
            problems.append(f"{label} id 重复")
        if isinstance(sid, str) and SID_PATTERN.fullmatch(sid):
            if sid in seen_sids:
                problems.append(f"{label} sid 重复")
                roster[seen_sids[sid]] = None
            else:
                seen_sids[sid] = number
        roster[number] = entry if len(problems) == before else None
    if len(experiments) > 1:
        problems.append("清点混合了不同实验，不能在同一批次评分")
        for number in roster:
            roster[number] = None
    return roster, next(iter(experiments)) if len(experiments) == 1 else None


def _read_drafts(
    root: Path, problems: List[str], *, model: Optional[str]
) -> Tuple[Dict[int, Dict[str, Any]], set[int]]:
    directory = root / DRAFT_DIR
    if model is not None:
        directory /= model
    try:
        paths = sorted(directory.iterdir())
    except OSError:
        raise WorkspaceError(f"无法读取 {DRAFT_DIR} 目录") from None
    drafts: Dict[int, Dict[str, Any]] = {}
    on_disk = set()
    for path in paths:
        match = DRAFT_PATTERN.fullmatch(path.name)
        if not match or (model is not None and not path.name.isascii()):
            if model is not None and (path.is_dir() or path.suffix.lower() == ".json"):
                problems.append(f"{path.name} 应为三位编号的 NNN.json 草稿")
            continue
        number = int(match.group(1))
        on_disk.add(number)
        try:
            draft = _read_json(path)
        except WorkspaceError as error:
            problems.append(str(error))
            continue
        if not isinstance(draft, dict):
            problems.append(f"{path.name} 草稿应为 JSON 对象")
            continue
        drafts[number] = draft
    if not on_disk:
        raise WorkspaceError(f"{DRAFT_DIR} 里没有 NNN.json 草稿")
    return drafts, on_disk


# --- 校验 -------------------------------------------------------------------

def _parse_draft(
    draft: Mapping[str, Any], label: str, number: int, pages: Optional[int],
    expected_count: Optional[int], problems: List[str], *, model: Optional[str],
) -> tuple[Optional[Review], Tuple[str, ...], Tuple[Note, ...]]:
    review = _parse_review(draft, label, number, problems)
    if review is not None and expected_count is not None and len(review.questions) != expected_count:
        problems.append(f"{label} 题数应为 {expected_count}，漏答也应逐题记录")
        review = None
    lines = _cover_lines(draft, label, problems)
    notes = _notes(draft.get("notes"), pages, label, problems)
    if model is not None:
        if draft.get("model") != model:
            problems.append(f"{label} model 与指定轮次不符")
        digest = draft.get("input_sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            problems.append(f"{label} 复核材料摘要无效")
        raw = draft.get("raw")
        if type(raw) is not int or not 0 <= raw <= 100:
            problems.append(f"{label} raw 应为 0 至 100 的整数")
        if not any(line and line != COMMENT_HEADER and not SCORE_PATTERN.fullmatch(line)
                   for line in map(str.strip, lines)):
            problems.append(f"{label} cover 应有至少一行批改意见")
    return review, lines, notes


def _parse_review(
    draft: Mapping[str, Any], label: str, entry_id: int, problems: List[str]
) -> Optional[Review]:
    """身份或评分字段无效时，收集模式也不产生可供算分的结论。"""
    before = len(problems)
    if type(draft.get("id")) is not int or draft["id"] != entry_id:
        problems.append(f"{label} 草稿里的 id 与文件名不符")

    if "raw" not in draft:
        problems.append(f"{label} 缺少 raw")
    try:
        review = from_lab3_draft(draft, label=label)
    except ReviewError as error:
        problems.extend(str(error).splitlines())
        return None
    if len(problems) != before:
        return None
    if "raw" in draft and draft["raw"] != raw_score(review):
        problems.append(f"{label} raw 与细则重算的结果不一致")
    return review


def _cover_lines(draft: Mapping[str, Any], label: str, problems: List[str]) -> Tuple[str, ...]:
    if "cover" not in draft:
        problems.append(f"{label} 缺少 cover 行（空数组表示有意不写，缺键表示产出漏了）")
        return ()
    lines = draft["cover"]
    if not isinstance(lines, list):
        problems.append(f"{label} cover 不是数组")
        return ()
    if not all(isinstance(line, str) for line in lines):
        problems.append(f"{label} cover 里有非字符串项")
        return ()
    return tuple(lines)


def _is_coordinate(value: Any) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _notes(
    items: Any, pages: Optional[int], label: str, problems: List[str]
) -> Tuple[Note, ...]:
    if not isinstance(items, list):
        problems.append(f"{label} notes 不是数组")
        return ()
    notes = []
    for index, item in enumerate(items):
        name = f"{label} notes[{index}]"
        if not isinstance(item, list) or len(item) != 3:
            problems.append(f"{name} 不是 [页, 矩形, 文字] 三元组")
            continue
        page, rect, text = item
        before = len(problems)
        if type(page) is not int:
            problems.append(f"{name} 页码不是整数")
        elif page < 1 or (pages is not None and page > pages):
            problems.append(f"{name} 页码 {page} 超出文档页数 {pages}")
        if rect is not None:
            if not isinstance(rect, list) or len(rect) != 4:
                problems.append(f"{name} rect 既不是 null 也不是四元组")
            elif not all(_is_coordinate(v) for v in rect):
                problems.append(f"{name} rect 坐标必须是有限数值")
        if not isinstance(text, str) or not text.strip():
            problems.append(f"{name} 文字为空")
        if len(problems) == before:
            anchor = None
            if rect is not None:
                x0, y0, x1, y1 = rect
                anchor = (float(x0), float(y0), float(x1), float(y1))
            notes.append(Note(page=page, rect=anchor, text=text))
    return tuple(notes)


def draft_path(root: Path | str, entry_id: int) -> Path:
    return Path(root) / DRAFT_DIR / f"{entry_id:03d}.json"
