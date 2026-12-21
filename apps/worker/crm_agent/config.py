"""Runtime settings, read from environment variables with safe defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return float(raw) if raw else default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    max_seats: int = 2  # concurrent Chromium contexts; each needs ~300-400 MB RAM
    idle_timeout_s: float = 120.0
    max_session_s: float = 600.0
    frame_interval_s: float = 1.0
    headless: bool = True
    data_dir: Path = Path("data/sessions")

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            max_seats=_env_int("MAX_SEATS", 2),
            idle_timeout_s=_env_float("IDLE_TIMEOUT_S", 120.0),
            max_session_s=_env_float("MAX_SESSION_S", 600.0),
            frame_interval_s=_env_float("FRAME_INTERVAL_S", 1.0),
            headless=_env_bool("HEADLESS", True),
            data_dir=Path(os.environ.get("DATA_DIR", "data/sessions")),
        )
