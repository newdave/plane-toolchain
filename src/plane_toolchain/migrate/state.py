"""Resumable CE-id to Cloud-id mapping, saved atomically under an ignored data dir."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import tempfile
from pathlib import Path


def ensure_data_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    ignore = path / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")
    return path


def _fsync_dir(path: Path) -> None:
    """Make a rename durable. Skipped only where directories cannot be fsynced."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class State:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._ids: dict[str, dict[str, str]] = {}
        self.meta: dict = {}
        if self.path.exists():
            data = json.loads(self.path.read_text())
            self._ids = data.get("ids", {})
            self.meta = data.get("meta", {})

    def get(self, kind: str, ce_id: str) -> str | None:
        return self._ids.get(kind, {}).get(ce_id)

    def put(self, kind: str, ce_id: str, cloud_id: str) -> None:
        with self._locked():
            self._ids.setdefault(kind, {})[ce_id] = cloud_id
            self.save()

    def drop(self, kind: str, ce_id: str) -> None:
        with self._locked():
            if ce_id in self._ids.get(kind, {}):
                del self._ids[kind][ce_id]
                self.save()

    @contextlib.contextmanager
    def _locked(self):
        """Serialise writers across processes: take the lock, reload what other
        processes saved, then let the caller apply one change and save."""
        ensure_data_dir(self.path.parent)
        fd = os.open(f"{self.path}.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if self.path.exists():
                data = json.loads(self.path.read_text())
                self._ids = data.get("ids", {})
                self.meta = data.get("meta", {})
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def items(self, kind: str) -> dict[str, str]:
        return dict(self._ids.get(kind, {}))

    def counts(self) -> dict[str, int]:
        return {kind: len(m) for kind, m in sorted(self._ids.items())}

    def save(self) -> None:
        ensure_data_dir(self.path.parent)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".state-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump({"ids": self._ids, "meta": self.meta}, fh, indent=1, sort_keys=True)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            _fsync_dir(self.path.parent)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
