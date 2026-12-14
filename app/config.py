"""Settings and time helpers.

All appointment times are stored as naive local clinic time (Nigeria is UTC+1, no daylight
saving), formatted as "YYYY-MM-DD HH:MM". That keeps string comparison in SQL correct.
"""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

LAGOS = timezone(timedelta(hours=1))
FMT = "%Y-%m-%d %H:%M"


def now_local() -> datetime:
    return datetime.now(LAGOS).replace(tzinfo=None, second=0, microsecond=0)


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def flag(name: str, default: str = "0") -> bool:
    return env(name, default).strip().lower() in ("1", "true", "yes", "on")


def load_env(path: str = ".env") -> None:
    """Tiny .env loader so you don't need an extra dependency. Real env vars win."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
