"""autor's backend layer — thin shim over `agent_session`.

We used to ship a full backend implementation here. As of v0.2 it lives
in the standalone `agent_session` package (so other projects can share
it). This module re-exports the public API and adds autor-specific
defaults — namely the `AUTOR_BACKEND` env var.

Existing imports inside autor (`from autor.infra.backend import …`)
keep working unchanged; new code can also import directly from
`agent_session`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from agent_session import (
    ALL_BACKENDS,
    BACKEND_CLAUDE,
    BACKEND_CODEX,
    SANDBOX_DANGER_FULL_ACCESS,
    SANDBOX_READ_ONLY,
    SANDBOX_WORKSPACE_WRITE,
    AgentError,
    AgentResult,
    AgentSession,
)
from agent_session import make_session as _make_session
from agent_session import pick_backend as _pick_backend

__all__ = [
    "ALL_BACKENDS",
    "BACKEND_CLAUDE",
    "BACKEND_CODEX",
    "SANDBOX_DANGER_FULL_ACCESS",
    "SANDBOX_READ_ONLY",
    "SANDBOX_WORKSPACE_WRITE",
    "AgentError",
    "AgentResult",
    "AgentSession",
    "make_session",
    "pick_backend",
]


def pick_backend(*, rng=None) -> str:
    """autor-flavoured backend pick: honors `AUTOR_BACKEND` env var."""
    return _pick_backend(env_var="AUTOR_BACKEND", rng=rng)


def make_session(
    cwd: Path | str,
    *,
    sandbox: str = SANDBOX_WORKSPACE_WRITE,
    model: str | None = None,
    timeout_sec: float = 3600.0,
    extra_args: Sequence[str] | None = None,
    extra_env: dict[str, str] | None = None,
    backend: str | None = None,
    rng=None,
) -> AgentSession:
    """autor-flavoured session factory: honors `AUTOR_BACKEND` env var."""
    return _make_session(
        cwd=cwd,
        sandbox=sandbox,
        model=model,
        timeout_sec=timeout_sec,
        extra_args=extra_args,
        extra_env=extra_env,
        backend=backend,
        env_var="AUTOR_BACKEND",
        rng=rng,
    )
