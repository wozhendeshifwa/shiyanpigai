# -*- coding: utf-8 -*-
"""端到端：将两轮合成草稿写成批改副本和结果清单，再用 verify_batch 严格对账。

其他测试各自验证一个模块；这里验证**它们拼起来对不对**。上一轮就是在这个位置
漏掉了两处真实缺陷（`stamp()` 不写「最终得分」、`run_batch()` 丢掉正文批注），
因为"每个模块各有测试"不等于"整条链路对"。

全部在临时目录里造数据，不碰任何已发布产物、不写入学生信息。
"""
from __future__ import annotations

import json
import os

import pytest

import pymupdf
from PIL import Image

from scripts.batchio import SIGNATURE_NAME, read_cover
from scripts.cover import CJK_FONT_PATH as FONT

needs_font = pytest.mark.skipif(not os.path.exists(FONT), reason="没有中文字体")

SID = "000000001001"
SID2 = "000000001002"
FLASH = "qwen3.6-flash"
PLUS = "qwen3.7-plus"


def make_cover_pdf(path, *, layout="A", pages=3, with_signature_anchor=True, crowded=False):
    """造一份带完整封面的报告。"""
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_font(fontname="cjk", fontfile=FONT)

    # 分数 / 教师签名 表格：用矩形画（真实封面的常态）
    page.draw_rect(pymupdf.Rect(430, 60, 566, 160), color=(0, 0, 0), width=0.7)
    page.draw_line(pymupdf.Point(430, 110), pymupdf.Point(566, 110), color=(0, 0, 0))
    page.draw_line(pymupdf.Point(472, 60), pymupdf.Point(472, 160), color=(0, 0, 0))
    page.insert_text((436, 92), "分数", fontsize=10.5, fontname="cjk")
    page.insert_text((436, 140), "教师签名", fontsize=9, fontname="cjk")
    if with_signature_anchor:
        page.insert_text((100, 560), "手写签名", fontsize=12, fontname="cjk")
    page.insert_text((100, 700), "郑州大学计算机与人工智能学院", fontsize=12, fontname="cjk")

    header = "【实验记录】" if layout == "A" else "【实验步骤与结果记录】"
    for number in range(2, pages + 1):
        body = document.new_page(width=595, height=842)
        body.insert_font(fontname="cjk", fontfile=FONT)
        body.insert_text((80, 90), f"第{number}页 正文内容" * 6, fontsize=11, fontname="cjk")
        if number == 2:
            if crowded:
                body.draw_rect((60, 30, 535, 815), fill=(0.9, 0.9, 0.9))
            body.insert_text((80, 200), header, fontsize=12, fontname="cjk")
            body.insert_text((80, 240), "本人写的过程：执行 ip netns list，得到三个命名空间。",
                             fontsize=11, fontname="cjk")
        if number == 3:
            body.insert_text((80, 200), "【问题与分析】", fontsize=12, fontname="cjk")
            body.insert_text((80, 240), "1、第一题答案写在下面。" * 4, fontsize=11,
                             fontname="cjk")
    document.save(path)
    document.close()
    return path


def make_signature(path):
    Image.new("RGBA", (200, 80), (0, 0, 0, 0)).save(path)
    return str(path)


def make_workspace(root, *, layout="A", cover_key=True, crowded_notes=None, second_plus=100):
    """两份报告。第一份差五分且均值为半分，第二份可选满分或 Plus 明显偏低。"""
    from scripts.review_packet import input_digest

    root.mkdir(parents=True, exist_ok=True)
    (root / "评分说明.md").write_text("请按五道合成题的要求核实实验记录。", encoding="utf-8")
    originals = root / "原件"
    originals.mkdir()
    drafts = root / "复核草稿"
    for model in (FLASH, PLUS):
        (drafts / model).mkdir(parents=True)

    roster = []
    for index, sid in enumerate((SID, SID2), start=1):
        filename = f"{sid}_样本{index}_实验3报告.pdf"
        source = make_cover_pdf(originals / filename, layout=layout, crowded=crowded_notes is not None)
        packet = root / "脱敏材料" / f"{index:03d}"
        packet.mkdir(parents=True)
        for page in (2, 3):
            Image.new("RGB", (32, 48), (index, page, 255)).save(packet / f"{page:03d}.png")
        digest = input_digest(root, index, 5, source, 3)
        roster.append({
            "id": index, "cls": 5, "sid": sid, "filename": filename,
            "pages": 3, "images": 0, "flags": [],
        })
        scores = {FLASH: 88, PLUS: 93} if index == 1 else {FLASH: 100, PLUS: second_plus}
        for model, raw in scores.items():
            q1, tidy, detail = {88: (-2, 5, 0), 93: (-2, 0, 10), 100: (0, 5, 10)}[raw]
            body = {
                "id": index, "model": model, "raw": raw,
                "input_sha256": digest,
                "questions": [q1, 0, 0, 0, 0],
                "record": 0, "layout": tidy, "detail": detail,
                "notes": [[2, None, "第一轮批注。"]],
                "cover": ["第一轮意见。"],
            }
            if model == PLUS:
                body["notes"] = (crowded_notes if crowded_notes is not None else
                                 [[2, None, "第2页：请补上接口名和 IP 地址。"]])
                if cover_key:
                    body["cover"] = ["实验记录完整，过程可核实。"]
                else:
                    del body["cover"]
            (drafts / model / f"{index:03d}.json").write_text(json.dumps(body), encoding="utf-8")

    (root / "清点.json").write_text(json.dumps(roster), encoding="utf-8")
    return root, originals


def run(workspace, originals, out, signature, *, apply=True):
    from scripts.run_batch import main

    argv = ["--workspace", str(workspace), "--source", str(originals),
            "--out", str(out), "--signature", str(signature)]
    if apply:
        argv.append("--apply")
    return main(argv)


# --- 整条链路 ---------------------------------------------------------------

@needs_font
@pytest.mark.parametrize("second_plus", [100, 88])
def test_full_pipeline_produces_auditable_output(tmp_path, second_plus):
    """逐份合分，既不追均值也不压低满分。大分差时即便 Plus 更低也采用它。"""
    from scripts.verify_batch import main as verify

    workspace_root, originals = make_workspace(tmp_path / "batch", second_plus=second_plus)
    out = tmp_path / "产物"
    signature = make_signature(tmp_path / "sig.png")

    assert run(workspace_root, originals, out, signature) == 0
    assert len(list(out.glob("*_批改.pdf"))) == 2

    assert not (out / "校准结果.json").exists()
    manifest = out / "双轮结果.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload == [
        {"sid": SID, FLASH: 88, PLUS: 93, "score": 91},
        {"sid": SID2, FLASH: 100, PLUS: second_plus, "score": second_plus},
    ]
    assert all(type(row["score"]) is int for row in payload)
    scores = [(SID, 91), (SID2, second_plus)]
    for sid, expected in scores:
        cover = read_cover(str(next(out.glob(f"{sid}_*_批改.pdf"))))
        assert cover.final_score == cover.printed_score == expected

    book = _make_book(tmp_path / "book.xlsx", scores)
    args = ["--submitted", str(originals), "--graded", str(out),
            "--xlsx", str(book), "--experiment", "3", "--strict"]
    assert verify(args) == 0

    # 保持 PDF、成绩单和清单最终分一致，单独改动第一轮，验证校验器确实复算两轮。
    payload[0][FLASH] = 85
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    assert verify(args) == 1


@needs_font
def test_strict_verification_rejects_a_mismatched_gradebook(tmp_path):
    from scripts.verify_batch import main as verify

    workspace_root, originals = make_workspace(tmp_path / "batch")
    out = tmp_path / "产物"
    signature = make_signature(tmp_path / "sig.png")
    assert run(workspace_root, originals, out, signature) == 0

    book = _make_book(tmp_path / "book.xlsx", [(SID, 90), (SID2, 100)])
    assert verify(["--submitted", str(originals), "--graded", str(out),
                   "--xlsx", str(book), "--experiment", "3", "--strict"]) == 1


@needs_font
def test_body_notes_reach_the_pdf(tmp_path):
    """上一轮的回归：run_batch 曾把正文批注整段丢掉，而 verify_batch 查不出来。"""
    workspace_root, originals = make_workspace(tmp_path / "batch")
    out = tmp_path / "产物"
    signature = make_signature(tmp_path / "sig.png")
    assert run(workspace_root, originals, out, signature) == 0

    pdf = next(out.glob(f"{SID}_*_批改.pdf"))
    document = pymupdf.open(pdf)
    try:
        page = document[1]
        text = page.get_text()
        assert isinstance(text, str)
        feedback = text.replace("\n", "") + "".join(a.info.get("content") or "" for a in page.annots())
        assert "请补上接口名" in feedback
        assert "第一轮批注" not in feedback
    finally:
        document.close()


@needs_font
def test_crowded_page_copies_only_unplaced_feedback_to_the_cover(tmp_path):
    known = "截图漏了接口名，请补上接口名。"
    unknown = "只显示最终得分：70，请补过程截图。"
    normal = "请核对协议顺序。"
    notes = [
        [2, [80, 300, 500, 340], known],
        [3, None, normal],
        [2, None, unknown],
    ]
    root, originals = make_workspace(tmp_path / "batch", crowded_notes=notes)
    out = tmp_path / "产物"
    assert run(root, originals, out, make_signature(tmp_path / "sig.png")) == 0

    with pymupdf.open(next(out.glob(f"{SID}_*_批改.pdf"))) as document:
        assert document.page_count == 3
        page = document[1]
        assert [a.info["content"] for a in page.annots()] == [known, unknown]
        cover = document[0].get_text()
        assert isinstance(cover, str)
        cover = cover.replace("\n", "")
        assert f"第2页截图位置（80,300,500,340）：{known}" in cover
        assert f"第2页截图位置未提供：{unknown}" in cover
        assert normal not in cover and document[2].search_for(normal)
        assert cover.index(unknown) < cover.index("最终得分：91")
    facts = read_cover(str(next(out.glob(f"{SID}_*_批改.pdf"))))
    assert facts.final_score == facts.printed_score == 91


@needs_font
def test_crowded_feedback_too_long_for_cover_fails_without_adding_pages(tmp_path, capsys):
    notes = [[2, None, "截图模糊，请重新截取。" * 100]]
    root, originals = make_workspace(tmp_path / "batch", crowded_notes=notes)
    out = tmp_path / "产物"
    assert run(root, originals, out, make_signature(tmp_path / "sig.png")) == 1
    assert "批改意见放不下" in capsys.readouterr().out
    assert not list(out.glob("*_批改.pdf"))
    assert not (out / "双轮结果.json").exists()
    for source in originals.glob("*.pdf"):
        with pymupdf.open(source) as document:
            assert document.page_count == 3
            assert not list(document[1].annots())


@needs_font
def test_cover_comment_carries_the_score(tmp_path):
    """批改意见必须以「最终得分：N」收尾，verify_batch 靠它读分。"""
    workspace_root, originals = make_workspace(tmp_path / "batch")
    out = tmp_path / "产物"
    signature = make_signature(tmp_path / "sig.png")
    assert run(workspace_root, originals, out, signature) == 0

    pdf = next(out.glob(f"{SID}_*_批改.pdf"))
    document = pymupdf.open(pdf)
    try:
        cover = document[0].get_text().replace("\n", "")
        assert "批改意见" in cover
        assert "实验记录完整" in cover and "第一轮意见" not in cover
        assert "88分和93分" in cover
        assert "最终得分：91" in cover
        assert SIGNATURE_NAME in cover
    finally:
        document.close()


@needs_font
def test_layout_b_batch_runs_end_to_end(tmp_path):
    """版式 B 的报告也要能跑通——旧 metrics 只认版式 A。"""
    workspace_root, originals = make_workspace(tmp_path / "batch", layout="B")
    out = tmp_path / "产物"
    signature = make_signature(tmp_path / "sig.png")
    assert run(workspace_root, originals, out, signature) == 0
    assert len(list(out.glob("*_批改.pdf"))) == 2


@needs_font
def test_page_count_preserved_through_pipeline(tmp_path):
    workspace_root, originals = make_workspace(tmp_path / "batch")
    out = tmp_path / "产物"
    signature = make_signature(tmp_path / "sig.png")
    assert run(workspace_root, originals, out, signature) == 0
    for path in out.glob("*_批改.pdf"):
        document = pymupdf.open(path)
        assert document.page_count == 3
        document.close()


@needs_font
def test_dry_run_writes_nothing(tmp_path):
    workspace_root, originals = make_workspace(tmp_path / "batch")
    out = tmp_path / "产物"
    signature = make_signature(tmp_path / "sig.png")
    assert run(workspace_root, originals, out, signature, apply=False) == 0
    assert not out.exists() or not any(out.iterdir())


@needs_font
@pytest.mark.parametrize("changed", ["instructions", "image", "source"])
def test_input_change_after_both_reviews_blocks_publication(tmp_path, changed):
    """第二份同名同页数原件或复核材料变化，第一份也不得提前写出。"""
    root, originals = make_workspace(tmp_path / "batch")
    if changed == "instructions":
        (root / "评分说明.md").write_text("更新要求，逐题核对协议字段。", encoding="utf-8")
    elif changed == "image":
        Image.new("RGB", (32, 48), "red").save(root / "脱敏材料" / "002" / "003.png")
    else:
        make_cover_pdf(next(originals.glob(f"{SID2}_*.pdf")), layout="B")

    out = tmp_path / "output"
    signature = make_signature(tmp_path / "sig.png")
    assert run(root, originals, out, signature, apply=False) != 0
    assert run(root, originals, out, signature) != 0
    assert not out.exists() or not any(out.iterdir())


@needs_font
@pytest.mark.parametrize("missing", [FLASH, PLUS])
def test_missing_round_draft_blocks_dry_run_and_apply(tmp_path, missing):
    root, originals = make_workspace(tmp_path / "batch")
    (root / "复核草稿" / missing / "002.json").unlink()
    out = tmp_path / "output"
    signature = make_signature(tmp_path / "sig.png")
    assert run(root, originals, out, signature, apply=False) == 2
    assert run(root, originals, out, signature) == 2
    assert not out.exists()


@needs_font
def test_ambiguous_source_stops_before_publishing_any_copy(tmp_path):
    from scripts.run_batch import main

    root, originals = make_workspace(tmp_path / "batch")
    duplicate = tmp_path / "second"
    duplicate.mkdir()
    source = next(originals.glob(f"{SID2}_*.pdf"))
    (duplicate / source.name).write_bytes(source.read_bytes())
    out = tmp_path / "output"
    code = main(["--workspace", str(root), "--source", str(originals), str(duplicate),
                 "--out", str(out), "--apply"])
    assert code != 0
    assert not out.exists() or not list(out.iterdir())


@needs_font
def test_missing_cover_key_stops_the_run(tmp_path):
    """缺 cover 会被静默替换成模板文案——所以默认必须拒绝（退出码 2）。"""
    workspace_root, originals = make_workspace(tmp_path / "batch", cover_key=False)
    out = tmp_path / "产物"
    signature = make_signature(tmp_path / "sig.png")
    assert run(workspace_root, originals, out, signature, apply=False) == 2
    assert run(workspace_root, originals, out, signature) == 2
    assert not out.exists() or not any(out.iterdir())


def _make_book(path, rows):
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet["A2"], sheet["B2"] = "学号", "姓名"
    sheet["E2"] = "实验三"
    for index, (sid, score) in enumerate(rows, start=3):
        sheet.cell(row=index, column=1, value=sid)
        sheet.cell(row=index, column=2, value="样本")
        sheet.cell(row=index, column=5, value=score)
    workbook.save(path)
    workbook.close()
    return path


# --- run_batch 的输出保护 ---------------------------------------------------

def test_run_batch_refuses_to_overwrite_a_populated_dir(tmp_path):
    from scripts.run_batch import _guard_output

    target = tmp_path / "某个输出"
    target.mkdir()
    (target / "already_批改.pdf").write_bytes(b"%PDF-1.4")
    with pytest.raises(SystemExit):
        _guard_output(target)


def test_run_batch_refuses_a_published_directory_name(tmp_path):
    """实验N批改 是已发布产物的名字，即使空着也不让写。

    verify_batch.py 只查文字和分数，查不出盖章位置变化——所以这道闸必须在
    写盘前就拦住，不能靠事后校验。
    """
    from scripts.run_batch import _guard_output

    for name in ("实验3批改", "实验1批改", "实验6批改"):
        target = tmp_path / name
        target.mkdir()
        with pytest.raises(SystemExit):
            _guard_output(target)


def test_run_batch_allows_a_differently_named_dir(tmp_path):
    from scripts.run_batch import _guard_output

    target = tmp_path / "实验3批改-重建"
    target.mkdir()
    _guard_output(target)          # 名字不是已发布目录，空目录可以写


def test_run_batch_allows_a_fresh_dir(tmp_path):
    from scripts.run_batch import _guard_output

    target = tmp_path / "new"
    target.mkdir()
    _guard_output(target)          # 空目录可以
    _guard_output(tmp_path / "absent")   # 不存在也可以
