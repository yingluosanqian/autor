"""Spec phase — turn a natural-language research description into `spec.md`.

Mirrors `aker.phases.spec`. The output `spec.md` is the canonical
research goal: question, context, evaluation metrics (with direction),
scope/non-scope, and a success rubric the iterate phase reads each round.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from autor.infra.backend import (
    SANDBOX_WORKSPACE_WRITE,
    AgentResult,
    make_session,
)

log = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "spec_generator.md"

USER_INPUT_PLACEHOLDER = "<<USER_INPUT>>"


@dataclass
class SpecReport:
    status: str          # "OK" | "FAIL_AGENT" | "FAIL_NO_SPEC_MD"
    spec_path: Path
    result: AgentResult

    @property
    def ok(self) -> bool:
        return self.status == "OK"


def run(
    task_dir: Path | str,
    description: str,
    *,
    model: str | None = None,
    timeout_sec: float = 1800.0,
) -> SpecReport:
    task_dir = Path(task_dir).resolve()
    task_dir.mkdir(parents=True, exist_ok=True)

    template = PROMPT_PATH.read_text()
    if USER_INPUT_PLACEHOLDER not in template:
        raise RuntimeError(
            f"spec_generator.md must contain {USER_INPUT_PLACEHOLDER}"
        )
    prompt = template.replace(USER_INPUT_PLACEHOLDER, description)

    session = make_session(
        task_dir,
        sandbox=SANDBOX_WORKSPACE_WRITE,
        timeout_sec=timeout_sec,
        model=model,
    )
    log.info(
        "spec.run cwd=%s backend=%s prompt_chars=%d",
        task_dir, session.backend, len(prompt),
    )
    result = session.send(prompt)

    spec_path = task_dir / "spec.md"
    if not result.ok:
        status = "FAIL_AGENT"
    elif not spec_path.exists():
        status = "FAIL_NO_SPEC_MD"
    else:
        status = "OK"
    return SpecReport(status=status, spec_path=spec_path, result=result)
