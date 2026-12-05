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


def test_missing_package_dir_fails(tmp_path: Path) -> None:
    """A mis-set root must not pass silently (M1-CR-EVT-23)."""
    out = check.scan(tmp_path)
    assert len(out) == 1, out
    assert "src/agentgovern" in out[0]
    assert check.main([str(tmp_path)]) == 1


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


def test_sort_keys_outside_canonical_fails_everywhere(tmp_path: Path) -> None:
    body = "import json\n\nx = json.dumps({}, sort_keys=True)\n"
    files = {**CLEAN, "cli.py": body, "service/socket.py": body}
    assert len(check.scan(_tree(tmp_path, files))) == 2


def test_main_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check.main([str(_tree(tmp_path / "ok", CLEAN))]) == 0
    bad = _tree(tmp_path / "bad", {**CLEAN, "other.py": "class Decision:\n    pass\n"})
    assert check.main([str(bad)]) == 1
    assert "Decision" in capsys.readouterr().out


def test_real_tree_is_clean() -> None:
    assert check.scan(ROOT) == []


def _bad(tmp_path: Path, body: str, *, name: str = "other.py") -> list[str]:
    out: list[str] = check.scan(_tree(tmp_path, {**CLEAN, name: body}))
    return out


@pytest.mark.parametrize(
    "body",
    [
        "import time\nx = time.time_ns()\n",
        "import time\nx = time.perf_counter()\n",
        "import time\nx = time.perf_counter_ns()\n",
        "import datetime\nx = datetime.date.today()\n",
        "from datetime import date\nx = date.today()\n",
        "from datetime import datetime\nx = datetime.today()\n",
        "import time as t\nx = t.time()\n",
        "import time as t\nx = t.monotonic_ns()\n",
        "from datetime import datetime as dt\nx = dt.now()\n",
        "from time import time\nx = time()\n",
        "from time import time as now\nx = now()\n",
        "from time import perf_counter\nx = perf_counter()\n",
        "import datetime as d\nx = d.datetime.utcnow()\n",
    ],
)
def test_clock_reads_in_every_spelling_fail(tmp_path: Path, body: str) -> None:
    out = _bad(tmp_path, body)
    assert len(out) == 1, out
    assert "clock.py" in out[0]


def test_clock_names_that_are_not_clock_reads_pass(tmp_path: Path) -> None:
    assert _bad(tmp_path, "import time\ntime.sleep(1)\nx = dt.now()\n") == []


def test_clock_reads_are_fine_in_clock_py(tmp_path: Path) -> None:
    body = "import time\nfrom datetime import date\nx = time.perf_counter_ns()\ny = date.today()\n"
    assert _bad(tmp_path, body, name="clock.py") == []


def test_raise_system_exit_literal_outside_cli_fails(tmp_path: Path) -> None:
    out = _bad(tmp_path, "def f() -> None:\n    raise SystemExit(2)\n")
    assert len(out) == 1
    assert "SystemExit" in out[0]


def test_raise_system_exit_non_literal_or_in_cli_is_fine(tmp_path: Path) -> None:
    assert _bad(tmp_path / "a", "def f(c: int) -> None:\n    raise SystemExit(c)\n") == []
    assert _bad(tmp_path / "b", "def f() -> None:\n    raise SystemExit\n") == []
    assert _bad(tmp_path / "c", "def f() -> None:\n    raise SystemExit(2)\n", name="cli.py") == []


def test_second_criticality_fails(tmp_path: Path) -> None:
    out = _bad(tmp_path, "class Criticality:\n    pass\n", name="config.py")
    assert len(out) == 1
    assert "Criticality" in out[0]
    assert _bad(tmp_path / "home", "class Criticality:\n    pass\n", name="decision.py") == []


@pytest.mark.parametrize(
    "body",
    [
        'import re\nX = re.compile(r"^[a-zA-Z0-9_-]+$")\n',
        'import re\nX = re.compile(r"[A-Za-z0-9_-]+", re.ASCII)\n',
        'import re\nok = re.fullmatch("[a-zA-Z0-9_-]+", "x")\n',
    ],
)
def test_identifier_regex_outside_layout_fails(tmp_path: Path, body: str) -> None:
    out = _bad(tmp_path, body)
    assert len(out) == 1, out
    assert "layout.py" in out[0]


def test_identifier_regex_home_and_other_regexes_pass(tmp_path: Path) -> None:
    home = 'import re\nX = re.compile(r"[a-zA-Z0-9_-]+")\n'
    assert _bad(tmp_path, home, name="layout.py") == []
    assert _bad(tmp_path / "b", 'import re\nX = re.compile(r"[a-z]+")\n') == []
    assert _bad(tmp_path / "c", 'DOC = "ids match [a-zA-Z0-9_-]+"\n') == []


@pytest.mark.parametrize(
    "body",
    [
        "import os\nos.mkdir('p', 0o700)\n",
        "import os\nos.makedirs('p', mode=0o700)\n",
        "from pathlib import Path\nPath('p').mkdir(mode=0o700, parents=True)\n",
        "import os\nfrom agentgovern.layout import DIR_MODE\nos.mkdir('p', DIR_MODE)\n",
    ],
)
def test_private_directory_creator_outside_layout_fails(tmp_path: Path, body: str) -> None:
    out = _bad(tmp_path, body)
    assert len(out) == 1, out
    assert "layout.py" in out[0]


def test_private_directory_creator_home_and_plain_mkdir_pass(tmp_path: Path) -> None:
    assert _bad(tmp_path, "import os\nos.mkdir('p', 0o700)\n", name="layout.py") == []
    assert _bad(tmp_path / "b", "from pathlib import Path\nPath('p').mkdir(parents=True)\n") == []


def test_longer_pattern_embedding_the_class_is_not_a_copy(tmp_path: Path) -> None:
    body = 'import re\nX = re.compile(r"^\\s*([a-zA-Z0-9_-]+)\\s*=")\n'
    assert _bad(tmp_path, body) == []


# --- 1.12: signing rules (design ledger §2.2) --------------------------------------------------


def test_ed25519_outside_record_sign_fails(tmp_path: Path) -> None:
    body = "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey\n"
    out = _bad(tmp_path, body, name="other.py")
    assert len(out) == 1
    assert "ed25519 imported outside record/sign/" in out[0]
    assert len(_bad(tmp_path / "b", "import nacl.ed25519\n", name="record/ledger/writer.py")) == 1
    assert len(_bad(tmp_path / "c", "from cryptography.hazmat.primitives.asymmetric import ed25519\n")) == 1


def test_ed25519_under_record_sign_is_fine(tmp_path: Path) -> None:
    body = "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey\n"
    assert _bad(tmp_path, body, name="record/sign/signer.py") == []
    assert _bad(tmp_path / "b", body, name="record/sign/keys.py") == []


# --- 1.1: sha256 and json.dumps rules (design ledger §2.2) ----------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "import hashlib\nh = hashlib.sha256(b'x')\n",
        "from hashlib import sha256\n",
        "import hashlib as hl\nh = hl.sha256(b'x')\n",
    ],
)
def test_sha256_outside_its_homes_fails(tmp_path: Path, body: str) -> None:
    out = _bad(tmp_path, body)
    assert out, out
    assert all("hashlib.sha256" in line for line in out)


def test_sha256_homes_and_tolerated_files_pass(tmp_path: Path) -> None:
    body = "import hashlib\nh = hashlib.sha256(b'x')\n"
    assert _bad(tmp_path, body, name="canonical.py") == []
    assert _bad(tmp_path / "b", body, name="record/sign/keys.py") == []
    assert _bad(tmp_path / "c", body, name="registry.py") == []
    assert _bad(tmp_path / "d", "import hashlib\nh = hashlib.sha512(b'x')\n") == []


def test_json_dumps_inside_ledger_fails_outside_passes(tmp_path: Path) -> None:
    body = "import json\nx = json.dumps({})\n"
    out = _bad(tmp_path, body, name="record/ledger/writer.py")
    assert len(out) == 1, out
    assert "record/ledger/" in out[0]
    assert _bad(tmp_path / "b", body, name="other.py") == []


@pytest.mark.parametrize(
    "body",
    [
        "import json\njson.dump({}, open('x', 'w'))\n",
        "from json import dump\ndump({}, open('x', 'w'))\n",
        "import json\ns = json.JSONEncoder().encode({})\n",
        "from json import JSONEncoder\ns = JSONEncoder(sort_keys=True).encode({})\n",
        "import json as j\ns = j.encoder.JSONEncoder().encode({})\n",
    ],
)
def test_other_json_encoders_inside_ledger_fail(tmp_path: Path, body: str) -> None:
    out = _bad(tmp_path, body, name="record/ledger/writer.py")
    assert len(out) == 1, out
    assert "record/ledger/" in out[0]
    assert _bad(tmp_path / "b", body, name="other.py") == []


@pytest.mark.parametrize(
    "body",
    [
        "import hashlib\nh = hashlib.new('sha256')\n",
        "import hashlib\nh = hashlib.new('SHA256', b'x')\n",
        "import hashlib\nh = hashlib.new(name='sha256')\n",
        "import hashlib as hl\nh = hl.new('sha256')\n",
        "from hashlib import new\nh = new('sha256')\n",
    ],
)
def test_hashlib_new_sha256_outside_its_homes_fails(tmp_path: Path, body: str) -> None:
    out = _bad(tmp_path, body)
    assert len(out) == 1, out
    assert "hashlib.sha256" in out[0]
    assert _bad(tmp_path / "b", body, name="canonical.py") == []


def test_hashlib_new_other_algorithm_passes(tmp_path: Path) -> None:
    assert _bad(tmp_path, "import hashlib\nh = hashlib.new('sha512')\n") == []


# --- 0.1.0-M3: the Cedar binding has one home (design/decide.md §5.5, hazard 5) ------------------


@pytest.mark.parametrize(
    "body",
    [
        "import cedarpy\n",
        "import cedarpy.pst\n",
        "from cedarpy import is_authorized\n",
        "def f() -> None:\n    import cedarpy\n",
    ],
)
def test_cedarpy_import_outside_decide_cedar_fails(tmp_path: Path, body: str) -> None:
    out = _bad(tmp_path, body, name="decide/engine.py")
    assert len(out) == 1, out
    assert "cedarpy imported outside decide/cedar.py" in out[0]


def test_cedarpy_import_in_decide_cedar_is_fine(tmp_path: Path) -> None:
    assert _bad(tmp_path, "def f() -> None:\n    import cedarpy\n", name="decide/cedar.py") == []
