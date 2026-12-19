"""The shared atomic writer: modes, interrupted runs and unsafe temporary files."""

import os
import re
import stat
from pathlib import Path

import pytest

from plane_toolchain.atomic import write_atomic

ROOT = Path(__file__).resolve().parents[1]


def test_a_failure_before_the_replacement_keeps_the_original(tmp_path, monkeypatch):
    path = tmp_path / "receipt.json"
    path.write_text("old")

    def fail(*_):
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(OSError, match="disk full"):
        write_atomic(path, b"new")
    assert path.read_text() == "old"
    assert list(tmp_path.iterdir()) == [path]


def test_an_explicit_mode_ignores_the_umask_and_the_default_honours_it(tmp_path):
    before = os.umask(0o077)
    try:
        write_atomic(tmp_path / "exact", b"", 0o755)
        write_atomic(tmp_path / "default", b"")
    finally:
        os.umask(before)
    assert stat.S_IMODE((tmp_path / "exact").stat().st_mode) == 0o755
    assert stat.S_IMODE((tmp_path / "default").stat().st_mode) == 0o600


def test_a_temporary_file_left_by_an_interrupted_run_is_replaced(tmp_path):
    (tmp_path / ".receipt.json.tmp").write_text("partial")
    write_atomic(tmp_path / "receipt.json", b"whole")
    assert [p.name for p in tmp_path.iterdir()] == ["receipt.json"]


def test_a_symlinked_temporary_file_is_refused_and_not_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.write_text("mine")
    (tmp_path / ".file.tmp").symlink_to(outside)
    with pytest.raises(ValueError, match="symlinked"):
        write_atomic(tmp_path / "file", b"data")
    assert outside.read_text() == "mine"
    assert not (tmp_path / "file").exists()


def test_no_other_module_writes_a_temporary_file_of_its_own():
    files = [*(ROOT / "scripts").rglob("*.py"), *(ROOT / "src").rglob("*.py")]
    own = {
        p.name for p in files if re.search(r"mkstemp|NamedTemporaryFile|os\.fsync", p.read_text())
    }
    assert own == {"atomic.py"}
