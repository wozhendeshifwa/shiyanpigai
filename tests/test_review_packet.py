"""交互复核只用合成材料和模拟回包。"""
import base64
import io
import json
import subprocess
import sys

import pytest
from PIL import Image, PngImagePlugin

from scripts.review_packet import accept, prepare
from scripts.score import FLASH_MODEL, PLUS_MODEL
from scripts.workspace import WorkspaceError, load_rounds


@pytest.fixture
def packet(tmp_path):
    source = tmp_path / "000000001001_样本_实验4报告.pdf"
    source.write_bytes(b"synthetic private source")
    roster = [{"id": 1, "filename": source.name, "sid": "000000001001", "pages": 2}]
    (tmp_path / "清点.json").write_text(json.dumps(roster), encoding="utf8")
    (tmp_path / "评分说明.md").write_text("两题均需有依据。", encoding="utf8")
    folder = tmp_path / "脱敏材料" / "001"
    folder.mkdir(parents=True)
    pixels = Image.new("RGBA", (2, 1), (12, 34, 56, 0))
    pixels.putpixel((1, 0), (12, 34, 56, 255))
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Author", "synthetic private metadata")
    pixels.save(folder / "002.png", pnginfo=meta)
    return tmp_path, source


def response(model=FLASH_MODEL, **fields):
    answer = dict(questions=[0, -4], record=0, layout=5, detail=0,
                  cover=["记录完整。", "第二题错误。"], notes=[])
    answer.update(fields)
    return {"model": model, "choices": [
        {"finish_reason": "stop", "message": {"content": json.dumps(answer)}},
    ]}


def test_only_anonymized_pixels_and_instructions_in_both_requests(packet):
    root, source = packet
    first, digest, pages = prepare(root, 1, 2, FLASH_MODEL, source)
    second, other, _ = prepare(root, 1, 2, PLUS_MODEL, source)
    assert first["messages"] == second["messages"]
    assert digest == other and pages == 2
    assert first["model"] == FLASH_MODEL and second["model"] == PLUS_MODEL
    payload = json.dumps(first, ensure_ascii=False)
    for private in ("000000001001", source.name, str(root), digest, "synthetic private source"):
        assert private not in payload
    url = first["messages"][1]["content"][-1]["image_url"]["url"]
    raw = base64.b64decode(url.split(",")[1])
    assert b"synthetic private metadata" not in raw
    with Image.open(io.BytesIO(raw)) as image:
        assert image.getpixel((0, 0)) == (255, 255, 255)
        assert image.getpixel((1, 0)) == (12, 34, 56)


def test_refuse_cover_and_unmatched_source(packet):
    root, source = packet
    with pytest.raises(ValueError):
        prepare(root, 1, 2, FLASH_MODEL, root / "wrong.pdf")
    (root / "脱敏材料" / "001" / "001.png").write_bytes(b"cover")
    with pytest.raises(ValueError):
        prepare(root, 1, 2, PLUS_MODEL, source)


@pytest.mark.parametrize("bad", [
    response(PLUS_MODEL), response(raw=90), response(questions=[0]),
    response(notes=[[1, None, "不应批注封面"]]), response(cover=[]),
    {"model": FLASH_MODEL, "choices": [{"finish_reason": "length"}]},
    {"model": FLASH_MODEL, "choices": [{"finish_reason": "stop",
                                        "message": {"content": '{"record":0,"record":-2}'}}]},
])
def test_invalid_completion_does_not_become_a_draft(bad):
    with pytest.raises((ValueError, WorkspaceError)):
        accept(bad, model=FLASH_MODEL, number=1, questions=2, pages=2, digest="a" * 64)


def test_local_round_trip_rejects_changed_input_and_repeated_saves(packet):
    root, source = packet
    for model in (FLASH_MODEL, PLUS_MODEL):
        args = [sys.executable, "-X", "utf8", "-m", "scripts.review_packet"]
        opts = ["--workspace", str(root), "--source", str(source),
                "--id", "1", "--questions", "2", "--model", model]
        digest = json.loads(subprocess.check_output(args + ["prepare"] + opts))["digest"]

        def save(key):
            return subprocess.run(args + ["save", "--digest", key] + opts,
                                  input=json.dumps(response(model)).encode(), capture_output=True)

        assert save("0" * 64).returncode != 0
        assert save(digest).returncode == 0
        assert save(digest).returncode != 0
        draft = json.loads((root / "复核草稿" / model / "001.json").read_text(encoding="utf8"))
        assert draft["raw"] == 86 and draft["model"] == model
    flash, plus = load_rounds(root)
    assert flash.entries == plus.entries
