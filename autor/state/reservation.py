"""Reservation log for autor — concurrency-safe.

Allocates the next global `N` for a new node (work *or* paper) and
records open / close events in `_reservations.jsonl`. The integer N is
never reused even if a round fails, so audit history stays clean.

Concurrency: an fcntl advisory lock (`.reservations.lock`) is held
briefly during open / close so two slots cannot allocate the same N.
Reads outside the lock are tolerated — partial-tail JSON lines are
silently skipped (see `read_events`).
"""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from autor.infra.locks import reservations_lock

RESERVATIONS_FILE = "_reservations.jsonl"

CLOSE_COMMITTED = "committed"
CLOSE_AUDIT_FAILED = "audit_failed"
CLOSE_BAILED = "bailed_no_node"
CLOSE_CRASHED = "crashed"


@dataclass
class Reservation:
    reservation_id: str
    reserved_n: int
    start_ts: str
    end_ts: str | None = None
    status: str | None = None
    reason: str | None = None

    @property
    def is_open(self) -> bool:
        return self.status is None


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _path(task_dir: Path | str) -> Path:
    return Path(task_dir) / RESERVATIONS_FILE


def read_events(task_dir: Path | str) -> list[dict]:
    path = _path(task_dir)
    if not path.is_file():
        return []
    events: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def reconstruct(events: Iterable[dict]) -> dict[str, Reservation]:
    by_id: dict[str, Reservation] = {}
    for e in events:
        rid = e.get("reservation_id")
        if not rid:
            continue
        etype = e.get("event")
        if etype == "open":
            by_id[rid] = Reservation(
                reservation_id=rid,
                reserved_n=int(e["reserved_n"]),
                start_ts=str(e.get("start_ts", "")),
            )
        elif etype == "close":
            rec = by_id.get(rid)
            if rec is None:
                rec = Reservation(
                    reservation_id=rid,
                    reserved_n=int(e.get("reserved_n", -1)),
                    start_ts="",
                )
                by_id[rid] = rec
            rec.status = str(e.get("status", CLOSE_CRASHED))
            rec.reason = e.get("reason")
            rec.end_ts = str(e.get("end_ts", _iso_now()))
    return by_id


def all_reserved_ns(task_dir: Path | str) -> set[int]:
    return {
        int(e["reserved_n"])
        for e in read_events(task_dir)
        if e.get("event") == "open" and "reserved_n" in e
    }


_NODE_PREFIX_RE = re.compile(r"^[wp](\d+)_")


def max_committed_n_on_disk(task_dir: Path | str) -> int:
    nodes_dir = Path(task_dir) / "nodes"
    if not nodes_dir.is_dir():
        return -1
    best = -1
    for child in nodes_dir.iterdir():
        if not child.is_dir() or child.name.startswith("."):
            continue
        m = _NODE_PREFIX_RE.match(child.name)
        if m:
            best = max(best, int(m.group(1)))
    return best


def _append_event(task_dir: Path, event: dict) -> None:
    path = _path(task_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")


def open_reservation(task_dir: Path | str) -> Reservation:
    """Allocate a fresh N and append `event: open`.

    Held under the reservations lock so two slots cannot land on the
    same N. The lock is released before this function returns; the
    caller does NOT hold any lock during the round itself.
    """
    task_dir = Path(task_dir).resolve()
    rid = f"r-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8]}"
    with reservations_lock(task_dir):
        used = all_reserved_ns(task_dir)
        on_disk = max_committed_n_on_disk(task_dir)
        next_n = max([on_disk] + list(used), default=-1) + 1
        event = {
            "event": "open",
            "reservation_id": rid,
            "reserved_n": next_n,
            "pid": os.getpid(),
            "start_ts": _iso_now(),
        }
        _append_event(task_dir, event)
    return Reservation(
        reservation_id=rid,
        reserved_n=next_n,
        start_ts=event["start_ts"],
    )


def close_reservation(
    task_dir: Path | str,
    reservation_id: str,
    *,
    status: str,
    reason: str | None = None,
) -> None:
    """Append `event: close` for the given reservation_id.

    Idempotent at the file-format level (appending twice is harmless;
    `reconstruct` keeps the last close). Held under the reservations
    lock so concurrent close events do not interleave inside a single
    JSON line.
    """
    event: dict = {
        "event": "close",
        "reservation_id": reservation_id,
        "status": status,
        "end_ts": _iso_now(),
    }
    if reason:
        event["reason"] = reason
    with reservations_lock(task_dir):
        _append_event(Path(task_dir), event)


def count_close_events(task_dir: Path | str) -> int:
    return sum(1 for e in read_events(task_dir) if e.get("event") == "close")
