"""用合成工作簿核对单列回读与批次校验。"""
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

import openpyxl
import pytest

from scripts.audit import INFO, CoverFacts, Submission, audit
from scripts.batchio import read_gradebook
from scripts.gradebook import WriteResult, read_column, write_scores

SID_A = "000000000001"
SID_B = "999999999999"


def make_book(tmp_path, *rows):
    path = tmp_path / "synthetic.xlsx"
    book = openpyxl.Workbook()
    sheet = book.create_sheet("成绩单")
    book.active = sheet
    sheet.append(["标题"])
    sheet.append(["000000000000", None, 75])  # 第 2 行不能被当作数据
    for row in rows:
        sheet.append(row)
    book.save(path)
    book.close()
    return path


def test_readers_use_last_numeric_score_per_experiment_on_active_sheet(tmp_path):
    path = make_book(
        tmp_path,
        [f" {SID_A} ", None, 81, 82, 83, 84, 85, 86],
        [int(SID_B), None, 90.9, "91", None, "=45+45", 0, 89],
        [SID_A, None, 94.7, None, "95"],
        [None, None, 75],
        ["12345678901", None, 75],
        ["1234567890123", None, 75],
        ["00000000000X", None, 75],
    )
    expected = {
        1: {SID_A: 94, SID_B: 90},
        2: {SID_A: 82},
        3: {SID_A: 83},
        4: {SID_A: 84},
        5: {SID_A: 85, SID_B: 0},
        6: {SID_A: 86, SID_B: 89},
    }
    assert read_gradebook(str(path)).by_experiment == expected
    for experiment, scores in expected.items():
        assert read_column(str(path), experiment) == scores


def test_readers_use_cached_formula_value(tmp_path):
    original = make_book(tmp_path, [SID_A, None, "=45+45"])
    path = tmp_path / "cached.xlsx"
    # openpyxl 保存公式时留空缓存，补上表格软件计算后写入的数值。
    with ZipFile(original) as src, ZipFile(path, "w") as dest:
        for name in src.namelist():
            data = src.read(name)
            if name == "xl/worksheets/sheet2.xml":
                sheet = ElementTree.fromstring(data)
                cached = sheet.find(".//{*}c[{*}f]/{*}v")
                assert cached is not None
                cached.text = "90"
                data = ElementTree.tostring(sheet)
            dest.writestr(name, data)

    assert read_column(str(path), 1) == {SID_A: 90}
    assert read_gradebook(str(path)).scores(1) == {SID_A: 90}


def test_selection_keeps_order_skips_missing_columns_and_opens_book_once(tmp_path):
    path = make_book(tmp_path, [SID_A, None, 89, 90])
    with patch.object(openpyxl, "load_workbook", wraps=openpyxl.load_workbook) as load:
        selected = read_gradebook(str(path), (n for n in [6, 2, 6]))
    assert list(selected.by_experiment.items()) == [(6, {}), (2, {SID_A: 90})]
    assert load.call_count == 1
    assert read_column(str(path), 6) == {}
    assert read_gradebook(str(path), []).by_experiment == {}


@pytest.mark.parametrize("invalid", [0, 7])
def test_invalid_experiments_keep_distinct_read_and_write_errors(tmp_path, invalid):
    path = str(make_book(tmp_path, [SID_A, None, 89]))
    with pytest.raises(KeyError):
        read_column(path, invalid)
    with pytest.raises(KeyError):
        read_gradebook(path, [1, invalid])
    with pytest.raises(ValueError):
        write_scores(path, invalid, {SID_A: 90})


def test_write_then_read_and_audit_only_changes_target_scores(tmp_path):
    path = make_book(tmp_path, [SID_A, None, 80, 81, 82], [SID_B, None, 83, 84, 85])
    scores = {SID_A: 90, SID_B: 92, "000000000003": 88, "000000000002": 89}
    expected = WriteResult(
        updated=2, missing=["000000000002", "000000000003"], rows={SID_A: 3, SID_B: 4},
    )
    before = path.read_bytes()
    assert write_scores(str(path), 2, scores, apply=False) == expected
    assert path.read_bytes() == before

    assert write_scores(str(path), 2, scores) == expected
    assert read_column(str(path), 2) == {SID_A: 90, SID_B: 92}
    book = read_gradebook(str(path))
    assert book.scores(1) == {SID_A: 80, SID_B: 83}
    assert book.scores(2) == {SID_A: 90, SID_B: 92}
    assert book.scores(3) == {SID_A: 82, SID_B: 85}
    batch = [
        Submission("a.pdf", SID_A, 2, CoverFacts(True, True, 90, 90)),
        Submission("b.pdf", SID_B, 2, CoverFacts(True, True, 92, 92)),
    ]
    findings = audit(batch, book, experiment=2)
    assert [(f.kind, f.severity) for f in findings] == [("column_mean", INFO)]


def test_duplicate_id_writes_first_match_but_reads_last_numeric_score(tmp_path):
    path = str(make_book(tmp_path, [SID_A, None, 80], [SID_A, None, 85]))
    assert write_scores(path, 1, {SID_A: 90}) == WriteResult(updated=1, rows={SID_A: 3})
    assert read_column(path, 1) == {SID_A: 85}
    assert read_gradebook(path).scores(1) == {SID_A: 85}
