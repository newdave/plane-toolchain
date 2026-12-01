"""Migration settings, loaded from the environment only."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

CLOUD_DEFAULT_URL = "https://api.plane.so"
DEFAULT_DATA_DIR = "migration-data"


class ConfigError(ValueError):
    """Invalid or missing migration settings. Messages name variables, never values."""


def _https(name: str, value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname:
        raise ConfigError(f"{name} must be an https:// URL")
    return value.rstrip("/")


@dataclass(frozen=True)
class MigrateConfig:
    ce_url: str = ""
    ce_workspace: str = ""
    cloud_url: str = CLOUD_DEFAULT_URL
    cloud_workspace: str = ""
    data_dir: Path = Path(DEFAULT_DATA_DIR)
    ce_key: str = field(default="", repr=False)
    cloud_keys: tuple[str, ...] = field(default=(), repr=False)

    def redacted(self) -> str:
        return (
            f"MigrateConfig(ce_url={self.ce_url!r}, ce_workspace={self.ce_workspace!r}, "
            f"cloud_url={self.cloud_url!r}, cloud_workspace={self.cloud_workspace!r}, "
            f"data_dir={str(self.data_dir)!r}, ce_key={'set' if self.ce_key else 'unset'}, "
            f"cloud_keys={len(self.cloud_keys)})"
        )

    __str__ = redacted


def load_config(
    env: Mapping[str, str] | None = None, *, need_ce: bool = True, need_cloud: bool = True
) -> MigrateConfig:
    """Load and validate settings. Only the sides a command needs are required."""
    env = os.environ if env is None else env

    def get(name: str) -> str:
        return (env.get(name) or "").strip()

    def need(name: str) -> str:
        value = get(name)
        if not value:
            raise ConfigError(f"{name} is required")
        return value

    ce_url = ce_ws = ce_key = ""
    cloud_url, cloud_ws, cloud_keys = CLOUD_DEFAULT_URL, "", ()
    if need_ce:
        ce_url = _https("PLANE_CE_URL", need("PLANE_CE_URL"))
        ce_ws = need("PLANE_CE_WORKSPACE")
        ce_key = need("PLANE_API_KEY")
    if need_cloud:
        cloud_url = _https("PLANE_CLOUD_URL", get("PLANE_CLOUD_URL") or CLOUD_DEFAULT_URL)
        cloud_ws = need("PLANE_CLOUD_WORKSPACE")
        cloud_keys = tuple(
            k for k in (need("PLANE_CLOUD_API_KEY"), get("PLANE_CLOUD_API_KEY_2")) if k
        )
    return MigrateConfig(
        ce_url=ce_url,
        ce_workspace=ce_ws,
        cloud_url=cloud_url,
        cloud_workspace=cloud_ws,
        data_dir=Path(get("PLANE_MIGRATE_DATA_DIR") or DEFAULT_DATA_DIR),
        ce_key=ce_key,
        cloud_keys=cloud_keys,
    )
