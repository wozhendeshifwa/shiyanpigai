"""真实回归只读本机资料。缺席须明确声明，失败报告不展开输入。"""
import json
import os
from pathlib import Path

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "real_data: 只在本机读取私有批次")


@pytest.fixture(scope="session")
def grading_data():
    root = Path(os.environ.get("GRADING_DATA_ROOT", Path.home() / "Documents" / "计网实验批改"))
    config = root / "回归路径.json"
    if not config.is_file():
        pytest.fail("缺少本机回归路径配置", pytrace=False)
    paths = json.loads(config.read_text(encoding="utf-8-sig"))
    return {
        "root": root,
        "lab2": root / paths["lab2"],
        "lab3": root / paths["lab3"],
        "submitted": {
            key: [root / path for path in directories]
            for key, directories in paths["submitted"].items()
        },
    }


def pytest_runtest_setup(item):
    if item.get_closest_marker("real_data") and os.environ.get("GRADING_DATA_ABSENT") == "1":
        pytest.skip("已声明本机没有真实批次")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    result = yield
    if not item.get_closest_marker("real_data"):
        return
    report = result.get_result()
    report.sections.clear()
    if report.skipped and os.environ.get("GRADING_DATA_ABSENT") != "1":
        report.outcome = "failed"
        report.longrepr = f"{item.nodeid} 真实回归意外跳过"
    elif report.failed:
        kind = call.excinfo.typename if call.excinfo else "失败"
        report.longrepr = (
            f"{item.nodeid} 本机回归{report.when}阶段出错（{kind}）。"
            "请在本机核实回归路径.json 和批次资料。详细内容已隐藏。"
        )
