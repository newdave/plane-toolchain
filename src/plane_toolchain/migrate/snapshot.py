"""Local CE snapshot: private JSON files under the data dir, written atomically."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from plane_toolchain.migrate.state import _fsync_dir, ensure_data_dir

WORKSPACE = "workspace"


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def write_private_text(path: Path, text: str) -> None:
    """Write text atomically: temp file (0600), fsync, rename; directories 0700."""
    ensure_data_dir(path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".snap-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_private_json(path: Path, data) -> None:
    write_private_text(path, json.dumps(data, indent=1, sort_keys=True))


class Snapshot:
    """Layout: snapshot/<project_identifier>/<kind>.json, snapshot/workspace/<kind>.json,
    snapshot/manifest.json. An unavailable kind holds {"unavailable": "<reason>"}."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.root = self.data_dir / "snapshot"
        self.manifest_path = self.root / "manifest.json"
        self.manifest: dict = {"started_at": None, "finished_at": None, "projects": {}, "kinds": {}}
        if self.manifest_path.exists():
            self.manifest.update(json.loads(self.manifest_path.read_text()))

    def path(self, scope: str, kind: str) -> Path:
        if "/" in scope or scope in ("", ".", "..") or "/" in kind or kind in ("", ".", ".."):
            raise ValueError("invalid snapshot scope or kind")
        return self.root / scope / f"{kind}.json"

    def save_manifest(self) -> None:
        ensure_data_dir(self.data_dir)
        write_private_json(self.manifest_path, self.manifest)

    def is_complete(self, scope: str, kind: str) -> bool:
        return bool(self.manifest["kinds"].get(f"{scope}/{kind}", {}).get("complete"))

    def write(
        self,
        scope: str,
        kind: str,
        data,
        *,
        count: int,
        unavailable: str | None = None,
        extra: dict | None = None,
    ):
        """Store a kind and mark it complete in the manifest (file first, then manifest)."""
        ensure_data_dir(self.data_dir)
        write_private_json(self.path(scope, kind), data)
        entry: dict = {"complete": True, "count": count}
        if unavailable:
            entry["unavailable"] = unavailable
        entry.update(extra or {})
        self.manifest["kinds"][f"{scope}/{kind}"] = entry
        self.save_manifest()

    def read(self, scope: str, kind: str):
        p = self.path(scope, kind)
        return json.loads(p.read_text()) if p.exists() else None

    def unavailable(self) -> dict[str, str]:
        return {
            k: v["unavailable"]
            for k, v in sorted(self.manifest["kinds"].items())
            if "unavailable" in v
        }

    def partial_unavailable(self) -> dict[str, list[str]]:
        return {
            k: v["partial_unavailable"]
            for k, v in sorted(self.manifest["kinds"].items())
            if v.get("partial_unavailable")
        }

    def _partial_path(self, scope: str, kind: str) -> Path:
        return self.path(scope, kind).with_suffix(".partial.json")

    def read_partial(self, scope: str, kind: str) -> dict:
        p = self._partial_path(scope, kind)
        return json.loads(p.read_text()) if p.exists() else {}

    def write_partial(self, scope: str, kind: str, data: dict) -> None:
        write_private_json(self._partial_path(scope, kind), data)

    def drop_partial(self, scope: str, kind: str) -> None:
        self._partial_path(scope, kind).unlink(missing_ok=True)
