"""0.1 Scaffold & identity (X-5, X-13)."""

from __future__ import annotations

import runpy
import subprocess
import sys
from importlib import resources

import pytest

import agentgovern
from agentgovern import _version
from agentgovern.cli import main, run

pytestmark = pytest.mark.req("X-5", "X-13")


def test_version_is_exposed() -> None:
    assert agentgovern.__version__ == _version.__version__
    assert _version.__version__.startswith("0.1.0")


def test_semconv_is_pinned() -> None:
    assert _version.OTEL_GENAI_SEMCONV == "1.45.0"


def test_cli_version_prints_version_and_semconv(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out.strip()
    assert out == f"agentgovern {_version.__version__} (otel-genai-semconv {_version.OTEL_GENAI_SEMCONV})"


def test_python_dash_m_runs() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "agentgovern", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert proc.stdout.startswith("agentgovern ")


def test_console_script_entry_exits_with_main_code(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["agentgovern"])
    with pytest.raises(SystemExit) as exc:
        run()
    assert exc.value.code == 0


def test_dunder_main_module_runs_in_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["agentgovern", "--version"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("agentgovern", run_name="__main__")
    assert exc.value.code == 0


def test_no_args_prints_help_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "usage: agentgovern" in capsys.readouterr().out


def test_py_typed_is_shipped() -> None:
    assert resources.files("agentgovern").joinpath("py.typed").is_file()
