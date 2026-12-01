"""Duplicate-piece check (0.16, design base 13.2): a planted duplicate fails it."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.req("X-13")

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_one_of_each", ROOT / "scripts" / "check_one_of_each.py"
    )
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_one_of_each"] = mod
    spec.loader.exec_module(mod)
    return mod


check = _load()


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    pkg = tmp_path / "src" / "agentgovern"
    pkg.mkdir(parents=True)
    for name, body in files.items():
        target = pkg / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return tmp_path


CLEAN = {
    "action.py": "class Action:\n    pass\n",
    "clock.py": "import time\n\n\ndef now() -> float:\n    return time.time()\n",
    "canonical.py": "import json\n\n\ndef enc(o: object) -> str:\n    return json.dumps(o, sort_keys=True)\n",
    "cli.py": "import sys\n\n\ndef run() -> None:\n    sys.exit(2)\n",
    "other.py": "def f() -> int:\n    return 1\n",
}


def test_clean_tree_passes(tmp_path: Path) -> None:
    assert check.scan(_tree(tmp_path, CLEAN)) == []


def test_missing_home_modules_do_not_fail(tmp_path: Path) -> None:
    assert check.scan(_tree(tmp_path, {"other.py": "x = 1\n"})) == []


def test_missing_package_dir_does_not_fail(tmp_path: Path) -> None:
    assert check.scan(tmp_path) == []


def test_second_class_action_fails(tmp_path: Path) -> None:
    out = check.scan(_tree(tmp_path, {**CLEAN, "other.py": "class Action:\n    pass\n"}))
    assert len(out) == 1
    assert "other.py:1" in out[0]
    assert "Action" in out[0]


def test_tomllib_import_outside_config_fails(tmp_path: Path) -> None:
    for body in ("import tomllib\n", "from tomllib import loads\n"):
        out = check.scan(_tree(tmp_path / str(hash(body)), {**CLEAN, "other.py": body}))
        assert any("tomllib" in line for line in out)


def test_tomllib_in_config_is_allowed(tmp_path: Path) -> None:
    assert check.scan(_tree(tmp_path, {**CLEAN, "config.py": "import tomllib\n"})) == []


def test_time_time_outside_clock_fails(tmp_path: Path) -> None:
    body = "import time\n\n\ndef f() -> float:\n    return time.time()\n"
    out = check.scan(_tree(tmp_path, {**CLEAN, "other.py": body}))
    assert len(out) == 1
    assert "time.time" in out[0]


def test_datetime_now_outside_clock_fails(tmp_path: Path) -> None:
    body = "import datetime\n\nx = datetime.datetime.now()\ny = datetime.utcnow()\n"
    out = check.scan(_tree(tmp_path, {**CLEAN, "other.py": body}))
    assert len(out) == 2


def test_sort_keys_outside_canonical_fails(tmp_path: Path) -> None:
    body = "import json\n\nx = json.dumps({}, sort_keys=True)\n"
    out = check.scan(_tree(tmp_path, {**CLEAN, "other.py": body}))
    assert len(out) == 1
    assert "sort_keys" in out[0]


def test_json_dumps_without_sort_keys_is_fine(tmp_path: Path) -> None:
    body = "import json\n\nx = json.dumps({})\n"
    assert check.scan(_tree(tmp_path, {**CLEAN, "other.py": body})) == []


def test_sys_exit_literal_outside_cli_fails(tmp_path: Path) -> None:
    body = "import sys\n\nsys.exit(3)\n"
    out = check.scan(_tree(tmp_path, {**CLEAN, "other.py": body}))
    assert len(out) == 1
    assert "sys.exit" in out[0]


def test_sys_exit_non_literal_is_fine(tmp_path: Path) -> None:
    body = "import sys\n\nsys.exit(main())\n"
    assert check.scan(_tree(tmp_path, {**CLEAN, "other.py": body})) == []


def test_allow_listed_sort_keys_files_pass(tmp_path: Path) -> None:
    body = "import json\n\nx = json.dumps({}, sort_keys=True)\n"
    files = {**CLEAN, "cli.py": body, "service/socket.py": body}
    assert check.scan(_tree(tmp_path, files)) == []


def test_main_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check.main([str(_tree(tmp_path / "ok", CLEAN))]) == 0
    bad = _tree(tmp_path / "bad", {**CLEAN, "other.py": "class Decision:\n    pass\n"})
    assert check.main([str(bad)]) == 1
    assert "Decision" in capsys.readouterr().out


@pytest.mark.xfail(
    strict=True,
    reason="src/agentgovern/schemas.py:27 uses json.dumps(sort_keys=...) outside canonical.py; "
    "owner of schemas.py to move it to canonical.py or the allow-list",
)
def test_real_tree_is_clean() -> None:
    assert check.scan(ROOT) == []
