# -*- coding: utf-8 -*-
"""`scripts.workspace` 的测试。

工作区用小型的临时目录现造，不依赖真实批次；真实批次的回归在文件末尾，
缺少配置时默认报错。
"""
from __future__ import annotations

import json

import pytest

from scripts.score import FLASH_MODEL, PLUS_MODEL, raw_score
from scripts.workspace import WorkspaceError, load_rounds, load_workspace, validate_round_draft


def draft(entry_id=1, questions=(-2, 0, 0, 0, 0), record=0, layout=5, detail=10,
          cover=("实验记录完整。",), notes=None, raw=None):
    body = {
        "id": entry_id,
        "questions": list(questions),
        "record": record,
        "layout": layout,
        "detail": detail,
        "cover": list(cover) if cover is not None else None,
        "notes": notes if notes is not None else [],
    }
    if cover is None:
        body.pop("cover")
    computed = 85 + record + sum(questions) + layout + detail
    body["raw"] = computed if raw is None else raw
    return body


def make_workspace(tmp_path, roster, drafts):
    (tmp_path / "清点.json").write_text(json.dumps(roster), encoding="utf-8")
    folder = tmp_path / "复核草稿"
    folder.mkdir()
    for number, body in drafts.items():
        (folder / f"{number:03d}.json").write_text(json.dumps(body), encoding="utf-8")
    return tmp_path


def roster_entry(entry_id=1, sid="000000001002", pages=11):
    return {
        "id": entry_id, "cls": 5, "sid": sid,
        "filename": f"{sid}_样本_实验3报告.pdf", "pages": pages, "images": 27, "flags": [],
    }


# --- 正常路径 ---------------------------------------------------------------

def test_loads_a_clean_workspace(tmp_path):
    root = make_workspace(tmp_path, [roster_entry()], {1: draft()})
    workspace = load_workspace(root)
    assert len(workspace) == 1
    assert workspace.problems == ()
    assert workspace.reviews[0].record_level == "full"
    assert workspace.reviews[0].questions == ("minor", "ok", "ok", "ok", "ok")
    assert workspace.entries[0].comment_lines == ("实验记录完整。",)


def test_entries_are_ordered_by_id(tmp_path):
    roster = [roster_entry(i, sid=f"0000000010{i:02d}") for i in (3, 1, 2)]
    drafts = {i: draft(i) for i in (1, 2, 3)}
    workspace = load_workspace(make_workspace(tmp_path, roster, drafts))
    assert [e.id for e in workspace.entries] == [1, 2, 3]


def test_reviews_align_with_entries(tmp_path):
    roster = [roster_entry(i, sid=f"0000000010{i:02d}") for i in (1, 2)]
    drafts = {1: draft(1, record=0), 2: draft(2, record=-10)}
    workspace = load_workspace(make_workspace(tmp_path, roster, drafts))
    assert workspace.reviews[0].record_level == "full"
    assert workspace.reviews[1].record_level == "empty"
    assert workspace.entries[0].sid == "000000001001"


# --- 校验：每条规则一个用例 ------------------------------------------------

def test_missing_draft_is_reported(tmp_path):
    root = make_workspace(tmp_path, [roster_entry(1), roster_entry(2, sid="000000001003")], {1: draft(1)})
    with pytest.raises(WorkspaceError, match="002"):
        load_workspace(root)


def test_extra_draft_is_reported(tmp_path):
    root = make_workspace(tmp_path, [roster_entry(1)], {1: draft(1), 2: draft(2)})
    with pytest.raises(WorkspaceError, match="002"):
        load_workspace(root)


def test_id_mismatch_is_reported(tmp_path):
    root = make_workspace(tmp_path, [roster_entry(1)], {1: draft(entry_id=9)})
    with pytest.raises(WorkspaceError, match="id"):
        load_workspace(root)


def test_missing_record_is_an_error_not_a_zero(tmp_path):
    """缺 record 曾与 record=0 无法区分，静默算出分数。现在必须报。"""
    body = draft()
    del body["record"]
    root = make_workspace(tmp_path, [roster_entry()], {1: body})
    with pytest.raises(WorkspaceError, match="record"):
        load_workspace(root)


def test_missing_cover_key_is_an_error(tmp_path):
    root = make_workspace(tmp_path, [roster_entry()], {1: draft(cover=None)})
    with pytest.raises(WorkspaceError, match="cover"):
        load_workspace(root)


def test_empty_cover_list_is_allowed(tmp_path):
    """空数组是「有意不写」；缺键是「产出漏了」。两者不能混。"""
    root = make_workspace(tmp_path, [roster_entry()], {1: draft(cover=())})
    workspace = load_workspace(root)
    assert workspace.entries[0].comment_lines == ()
    assert workspace.problems == ()


def test_unknown_question_points_reported(tmp_path):
    root = make_workspace(tmp_path, [roster_entry()], {1: draft(questions=(0, -3, 0, 0, 0), raw=95)})
    with pytest.raises(WorkspaceError, match=r"questions\[1\]"):
        load_workspace(root)


def test_unknown_record_level_reported(tmp_path):
    root = make_workspace(tmp_path, [roster_entry()], {1: draft(record=-4)})
    with pytest.raises(WorkspaceError, match="record"):
        load_workspace(root)


def test_bad_layout_reported(tmp_path):
    root = make_workspace(tmp_path, [roster_entry()], {1: draft(layout=3)})
    with pytest.raises(WorkspaceError, match="layout"):
        load_workspace(root)


def test_note_page_out_of_range_reported(tmp_path):
    root = make_workspace(
        tmp_path, [roster_entry(pages=5)],
        {1: draft(notes=[[9, None, "批注"]])},
    )
    with pytest.raises(WorkspaceError, match="页码"):
        load_workspace(root)


def test_note_rect_must_be_null_or_four_tuple(tmp_path):
    root = make_workspace(
        tmp_path, [roster_entry()],
        {1: draft(notes=[[2, [1, 2, 3], "批注"]])},
    )
    with pytest.raises(WorkspaceError, match="rect"):
        load_workspace(root)


def test_note_with_null_rect_is_fine(tmp_path):
    root = make_workspace(
        tmp_path, [roster_entry()],
        {1: draft(notes=[[2, None, "批注"]])},
    )
    assert load_workspace(root).entries[0].notes[0].page == 2


def test_raw_inconsistent_with_rubric_is_reported(tmp_path):
    """批改人写的 raw 与细则重算不符：扣分和总分对不上。"""
    root = make_workspace(tmp_path, [roster_entry()], {1: draft(raw=99)})
    with pytest.raises(WorkspaceError, match="raw"):
        load_workspace(root)


def test_all_problems_reported_at_once(tmp_path):
    body = draft()
    body["layout"] = 3
    del body["record"]
    root = make_workspace(tmp_path, [roster_entry()], {1: body})
    with pytest.raises(WorkspaceError) as caught:
        load_workspace(root)
    message = str(caught.value)
    assert "layout" in message and "record" in message


# --- strict=False -----------------------------------------------------------

def test_permissive_mode_collects_instead_of_raising(tmp_path):
    body = draft()
    del body["cover"]
    root = make_workspace(tmp_path, [roster_entry()], {1: body})
    workspace = load_workspace(root, strict=False)
    assert len(workspace) == 1
    assert len(workspace.problems) == 1
    assert "cover" in workspace.problems[0]


@pytest.mark.parametrize(("field", "value"), [
    ("cover", None),
    ("cover", "一行文字"),
    ("cover", [None]),
    ("notes", None),
    ("notes", [[1]]),
    ("notes", [None]),
    ("notes", [[True, None, "批注"]]),
    ("notes", [["页码", None, "批注"]]),
    ("notes", [[1, [1, 2], "批注"]]),
    ("notes", [[1, [0, 1, "x", 3], "批注"]]),
    ("notes", [[1, [0, 1, float("inf"), 3], "批注"]]),
    ("notes", [[1, [0, 1, 10**400, 3], "批注"]]),
    ("notes", [[1, None, " "]]),
])
def test_bad_feedback_is_reported_without_constructing_invalid_values(tmp_path, field, value):
    body = draft()
    body[field] = value
    root = make_workspace(tmp_path, [roster_entry()], {1: body})

    with pytest.raises(WorkspaceError, match=field):
        load_workspace(root)
    workspace = load_workspace(root, strict=False)
    assert any(field in issue for issue in workspace.problems)
    assert len(workspace.reviews) == len(workspace.entries) == 1
    assert workspace.entries[0].notes == ()
    if field == "cover":
        assert workspace.entries[0].comment_lines == ()


def assert_invalid_entry_skipped(root, field):
    with pytest.raises(WorkspaceError, match=field):
        load_workspace(root)
    workspace = load_workspace(root, strict=False)
    assert any(field in issue for issue in workspace.problems)
    assert [entry.id for entry in workspace.entries] == [2]
    assert [review.report_id for review in workspace.reviews] == [workspace.entries[0].label]


@pytest.mark.parametrize(("field", "value"), [
    ("id", True),
    ("id", 2),
    ("record", {}),
    ("record", False),
    ("layout", []),
    ("layout", 5.0),
    ("detail", {}),
    ("questions", []),
    ("questions", [0, []]),
    ("questions", [-2, False]),
    ("questions", None),
])
def test_malformed_scoring_fields_do_not_fabricate_a_review(tmp_path, field, value):
    body = draft()
    body[field] = value
    roster = [roster_entry(), roster_entry(2, sid="000000001003")]
    root = make_workspace(tmp_path, roster, {1: body, 2: draft(2)})
    assert_invalid_entry_skipped(root, field)


@pytest.mark.parametrize("body", [None, [], "不是对象"])
def test_draft_must_be_an_object(tmp_path, body):
    roster = [roster_entry(), roster_entry(2, sid="000000001003")]
    root = make_workspace(tmp_path, roster, {1: body, 2: draft(2)})
    assert_invalid_entry_skipped(root, "草稿")


@pytest.mark.parametrize(("field", "value"), [
    ("id", []),
    ("id", True),
    ("id", "1"),
    ("sid", None),
    ("sid", "abc"),
    ("cls", {}),
    ("cls", "一班"),
    ("filename", []),
    ("filename", " "),
    ("pages", True),
    ("pages", 0),
    ("pages", None),
])
def test_bad_roster_fields_are_not_coerced(tmp_path, field, value):
    bad = roster_entry()
    bad[field] = value
    roster = [bad, roster_entry(2, sid="000000001003")]
    root = make_workspace(tmp_path, roster, {1: draft(), 2: draft(2)})
    assert_invalid_entry_skipped(root, field)


@pytest.mark.parametrize("filename", [
    "000000001009_样本_实验3报告.pdf",
    "../000000001002_样本_实验3报告.pdf",
    "subdir\\000000001002_样本_实验3报告.pdf",
    "000000001002_样本_实验3报告.txt",
    "000000001002_样本_实验3报告_批改.pdf",
])
def test_roster_binds_a_plain_pdf_filename_to_its_sid(tmp_path, filename):
    entry = roster_entry()
    entry["filename"] = filename
    root = make_workspace(tmp_path, [entry], {1: draft()})
    with pytest.raises(WorkspaceError, match="filename"):
        load_workspace(root)
    assert not load_workspace(root, strict=False).entries


@pytest.mark.parametrize("same_name", [False, True])
def test_duplicate_identity_drops_both_ambiguous_rows(tmp_path, same_name):
    first, second = roster_entry(1), roster_entry(2)
    if not same_name:
        second["filename"] = second["filename"].replace("样本", "副本")
    root = make_workspace(tmp_path, [first, second], {1: draft(), 2: draft(2)})
    with pytest.raises(WorkspaceError, match="sid"):
        load_workspace(root)
    collected = load_workspace(root, strict=False)
    assert not collected.entries and not collected.reviews


def test_mixed_experiments_cannot_be_calibrated_together(tmp_path):
    a, b = roster_entry(), roster_entry(2, sid="000000001003")
    b["filename"] = b["filename"].replace("实验3", "实验2")
    root = make_workspace(tmp_path, [a, b], {1: draft(), 2: draft(2, questions=(0,) * 4)})
    with pytest.raises(WorkspaceError, match="混合"):
        load_workspace(root)
    assert not load_workspace(root, strict=False).entries


@pytest.mark.parametrize("experiment", [1, 2, 3])
def test_known_question_count_prevents_missing_deductions(tmp_path, experiment):
    entry = roster_entry()
    entry["filename"] = entry["filename"].replace("实验3", f"实验{experiment}")
    root = make_workspace(tmp_path, [entry], {1: draft(questions=(0,))})
    with pytest.raises(WorkspaceError, match="题数"):
        load_workspace(root)
    assert not load_workspace(root, strict=False).reviews


def test_new_experiment_can_have_a_different_question_count(tmp_path):
    entry = roster_entry()
    entry["filename"] = entry["filename"].replace("实验3", "实验4")
    root = make_workspace(tmp_path, [entry], {1: draft(questions=(0, 0))})
    assert len(load_workspace(root).reviews) == 1


def test_roster_collects_missing_fields_non_objects_and_ambiguous_ids(tmp_path):
    roster = [
        None, {"id": 3}, roster_entry(1), roster_entry(1, sid="000000001004"),
        roster_entry(2, sid="000000001003"),
    ]
    root = make_workspace(tmp_path, roster, {1: draft(), 2: draft(2), 3: draft(3)})
    with pytest.raises(WorkspaceError) as caught:
        load_workspace(root)
    workspace = load_workspace(root, strict=False)
    for field in ("对象", "sid", "filename", "pages", "重复"):
        assert field in str(caught.value)
        assert any(field in issue for issue in workspace.problems)
    assert [entry.id for entry in workspace.entries] == [2]
    assert len(workspace.reviews) == 1


@pytest.mark.parametrize("content", [b"\xff", b"{"])
def test_corrupt_draft_does_not_hide_other_problems(tmp_path, content):
    roster = [roster_entry(), roster_entry(2, sid="000000001003")]
    root = make_workspace(tmp_path, roster, {1: draft(), 2: draft(2, cover=None)})
    (root / "复核草稿" / "001.json").write_bytes(content)
    with pytest.raises(WorkspaceError) as caught:
        load_workspace(root)
    workspace = load_workspace(root, strict=False)
    for field in ("001.json", "cover"):
        assert field in str(caught.value)
        assert any(field in issue for issue in workspace.problems)
    assert [entry.id for entry in workspace.entries] == [2]
    assert len(workspace.reviews) == 1


@pytest.mark.parametrize("strict", [True, False])
def test_unreadable_roster_is_always_a_workspace_error(tmp_path, strict):
    (tmp_path / "清点.json").write_bytes(b"\xff")
    with pytest.raises(WorkspaceError, match="清点"):
        load_workspace(tmp_path, strict=strict)


def test_unreadable_workspace_always_raises(tmp_path):
    with pytest.raises(WorkspaceError):
        load_workspace(tmp_path)          # 没有 清点.json
    (tmp_path / "清点.json").write_text("[]", encoding="utf-8")
    with pytest.raises(WorkspaceError):
        load_workspace(tmp_path)          # 空数组
    (tmp_path / "清点.json").write_text("not json", encoding="utf-8")
    with pytest.raises(WorkspaceError):
        load_workspace(tmp_path)


# --- 双轮复核 ---------------------------------------------------------------

def make_rounds(root, *, experiment=3):
    roster = [roster_entry(i, sid=f"0000000010{i:02d}") for i in (2, 1)]
    for entry in roster:
        entry["filename"] = entry["filename"].replace("实验3", f"实验{experiment}")
    make_workspace(root, roster, {})
    for model, record in ((FLASH_MODEL, -2), (PLUS_MODEL, 0)):
        folder = root / "复核草稿" / model
        folder.mkdir()
        for number in (1, 2):
            body = dict(draft(number, record=record), model=model, input_sha256="a" * 64)
            (folder / f"{number:03d}.json").write_text(json.dumps(body), encoding="utf-8")
    return root / "复核草稿"


def test_rounds_ordered_and_paired_by_roster(tmp_path):
    make_rounds(tmp_path)
    flash, plus = load_rounds(tmp_path)
    assert [e.id for e in flash.entries] == [e.id for e in plus.entries] == [1, 2]
    assert [e.sid for e in flash.entries] == [e.sid for e in plus.entries]
    assert [raw_score(w.reviews[0]) for w in (flash, plus)] == [96, 98]


@pytest.mark.parametrize("model", [FLASH_MODEL, PLUS_MODEL])
def test_rounds_require_both_folders_and_every_entry(tmp_path, model):
    drafts = make_rounds(tmp_path)
    folder = drafts / model
    (folder / "001.json").unlink()
    with pytest.raises(WorkspaceError, match=f"{model}.*001"):
        load_rounds(tmp_path)
    folder.rename(tmp_path / "缺失轮次")
    with pytest.raises(WorkspaceError, match=model):
        load_rounds(tmp_path)


@pytest.mark.parametrize(("field", "value"), [
    ("model", FLASH_MODEL), ("model", None), ("id", 2),
    ("raw", 98.0), ("raw", True), ("raw", 99), ("raw", -1), ("raw", 101),
    ("cover", []), ("cover", ["", "  "]), ("cover", ["最终得分：98"]), ("questions", [0]),
    ("notes", [[12, None, "超出报告页数"]]), ("input_sha256", None), ("input_sha256", "wrong"),
])
def test_rounds_validate_each_model_draft(tmp_path, field, value):
    folder = make_rounds(tmp_path) / PLUS_MODEL
    body = dict(draft(), model=PLUS_MODEL, input_sha256="a" * 64)
    body[field] = value
    (folder / "001.json").write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(WorkspaceError, match=f"{PLUS_MODEL}.*001"):
        load_rounds(tmp_path)
    with pytest.raises(WorkspaceError, match=f"{PLUS_MODEL}.*001"):
        validate_round_draft(body, model=PLUS_MODEL, entry_id=1, pages=11, question_count=5)


def test_validate_single_round_before_saving():
    body = dict(draft(), model=FLASH_MODEL, input_sha256="a" * 64)
    validate_round_draft(body, model=FLASH_MODEL, entry_id=1, pages=11, question_count=5)


@pytest.mark.parametrize("changes", [
    {"model": "other"}, {"model": None}, {"entry_id": True}, {"entry_id": 2},
    {"pages": None}, {"pages": 0}, {"question_count": 4}, {"question_count": 5.0},
    {"draft": []},
])
def test_single_round_needs_trusted_matching_context(changes):
    args = dict(model=FLASH_MODEL, entry_id=1, pages=11, question_count=5)
    args.update(changes)
    body = args.pop("draft", dict(draft(), model=args["model"], input_sha256="a" * 64))
    with pytest.raises(WorkspaceError):
        validate_round_draft(body, **args)


def test_rounds_match_question_counts_for_new_experiment(tmp_path):
    folder = make_rounds(tmp_path, experiment=4) / FLASH_MODEL
    body = dict(draft(questions=(0, 0)), model=FLASH_MODEL, input_sha256="a" * 64)
    (folder / "001.json").write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(WorkspaceError, match="001.*题数"):
        load_rounds(tmp_path)


def test_rounds_must_match_on_materials(tmp_path):
    path = make_rounds(tmp_path) / PLUS_MODEL / "001.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    body["input_sha256"] = "b" * 64
    path.write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(WorkspaceError, match="两轮复核材料不一致"):
        load_rounds(tmp_path)


@pytest.mark.parametrize("extra", [
    "001.json", "第三轮/001.json", f"{FLASH_MODEL}/001 (2).json",
    f"{PLUS_MODEL}/００１.json", f"{FLASH_MODEL}/003.json",
])
def test_rounds_reject_extra_or_ambiguous_drafts(tmp_path, extra):
    path = make_rounds(tmp_path) / extra
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(dict(draft(), model=FLASH_MODEL)), encoding="utf-8")
    with pytest.raises(WorkspaceError):
        load_rounds(tmp_path)


def test_duplicate_model_field_cannot_hide_a_wrong_round(tmp_path):
    path = make_rounds(tmp_path) / PLUS_MODEL / "001.json"
    content = path.read_text(encoding="utf-8")
    path.write_text('{"model": "other", ' + content[1:], encoding="utf-8")
    with pytest.raises(WorkspaceError, match="001.json.*重复"):
        load_rounds(tmp_path)


# --- 真实批次回归 -----------------------------------------------------------

@pytest.mark.real_data
def test_real_lab3_workspace_is_clean(grading_data):
    workspace = load_workspace(grading_data["lab3"], strict=False)
    assert len(workspace) == 97
    assert len(workspace.problems) == 0


@pytest.mark.real_data
def test_real_lab3_raw_matches_the_rubric(grading_data):
    workspace = load_workspace(grading_data["lab3"])
    assert len(workspace.reviews) == len(workspace.entries) > 0
    assert all(0 < raw_score(review) <= 115 for review in workspace.reviews)
