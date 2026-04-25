"""POSIX advisory fcntl locks used to coordinate concurrent slots.

autor's parallel mode spawns N slot processes that each open / close
reservations against `_reservations.jsonl`. The reservations lock is
the single point of serialisation: held briefly while reading the
"max N seen so far" and appending a new `event: open` line. Once the
lock is released, the slot proceeds with the actual round (LLM calls,
running code, audit) without holding any global lock.

Single-machine only — autor parallel is multi-process on one host, not
distributed.
"""

from __future__ import annotations

import fcntl
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

RESERVATIONS_LOCK = ".reservations.lock"
DASHBOARD_LOCK = ".dashboard.lock"


@contextmanager
def file_lock(lock_path: Path | str) -> Iterator[None]:
    """Exclusive blocking fcntl lock on `lock_path`."""
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = open(lock_path, "a+")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            fd.close()


@contextmanager
def reservations_lock(task_dir: Path | str) -> Iterator[None]:
    with file_lock(Path(task_dir) / RESERVATIONS_LOCK):
        yield


@contextmanager
def dashboard_lock(task_dir: Path | str) -> Iterator[None]:
    with file_lock(Path(task_dir) / DASHBOARD_LOCK):
        yield
