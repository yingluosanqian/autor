"""Backend abstraction for autor — picks an agent-CLI backend per session.

Same shape as Aker's `aker.infra.backend`: every backend implements
`AgentSession` with `send(prompt) -> AgentResult`, persists its session
between turns, and is selectable via the `AUTOR_BACKEND` env var (or a
random pick across registered backends if multiple are wired).

For v1 we ship the `claude` backend only. The abstraction is kept so
adding `codex` (or any other CLI agent) later is a matter of dropping a
new module under `autor/infra/`.
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, Sequence

SANDBOX_READ_ONLY = "read-only"
SANDBOX_WORKSPACE_WRITE = "workspace-write"
SANDBOX_DANGER_FULL_ACCESS = "danger-full-access"

BACKEND_CLAUDE = "claude"

ALL_BACKENDS: tuple[str, ...] = (BACKEND_CLAUDE,)


class AgentError(RuntimeError):
    """Raised when an agent binary cannot be located or misconfigured."""


@dataclass
class AgentResult:
    ok: bool
    exit_code: int
    stdout: str
    stderr: str
    final_message: str
    duration_sec: float
    files_created: list[Path] = field(default_factory=list)
    files_modified: list[Path] = field(default_factory=list)
    cmd: list[str] = field(default_factory=list)
    backend: str = ""
    session_id: str | None = None
    raw: dict = field(default_factory=dict)


class AgentSession(Protocol):
    cwd: Path
    session_id: str | None
    turn_count: int
    backend: str

    def send(
        self,
        prompt: str,
        timeout_sec: float | None = None,
    ) -> AgentResult: ...


def pick_backend(*, rng: random.Random | None = None) -> str:
    forced = os.environ.get("AUTOR_BACKEND", "").strip().lower()
    if forced:
        if forced not in ALL_BACKENDS:
            raise AgentError(f"AUTOR_BACKEND={forced!r} not in {ALL_BACKENDS}")
        return forced
    r = rng if rng is not None else random
    return r.choice(ALL_BACKENDS)


def make_session(
    cwd: Path | str,
    *,
    sandbox: str = SANDBOX_WORKSPACE_WRITE,
    model: str | None = None,
    timeout_sec: float = 3600.0,
    extra_args: Sequence[str] | None = None,
    extra_env: dict[str, str] | None = None,
    backend: str | None = None,
    rng: random.Random | None = None,
) -> AgentSession:
    chosen = backend or pick_backend(rng=rng)
    if chosen == BACKEND_CLAUDE:
        from autor.infra.claude import ClaudeSession  # noqa: PLC0415

        return ClaudeSession(
            cwd=cwd,
            sandbox=sandbox,
            model=model,
            timeout_sec=timeout_sec,
            extra_args=extra_args,
            extra_env=extra_env,
        )
    raise AgentError(f"unknown backend {chosen!r}")
