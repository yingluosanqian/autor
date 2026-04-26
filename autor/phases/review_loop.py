"""Worker + reviewer dialog driver, reusable across phases.

Direct port of `aker.phases.review_loop` — same VERDICT-line contract,
same `ReviewPrompts` shape, same retry semantics. Kept as its own
module so the bootstrap and iterate phases stay thin and the
prompt-template wiring is the only thing they have to vary.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from autor.infra.backend import (
    SANDBOX_DANGER_FULL_ACCESS,
    SANDBOX_READ_ONLY,
    AgentResult,
    AgentSession,
    make_session,
)

log = logging.getLogger(__name__)

_VERDICT_RE = re.compile(r"VERDICT:\s*(PASS|RETRY)\b", re.IGNORECASE)

VERDICT_REVIEWER_PLACEHOLDER = "<<REVIEWER_VERDICT>>"
WORKER_FINAL_PLACEHOLDER = "<<WORKER_FINAL_MESSAGE>>"

_PROMPT_DIR = Path(__file__).parent.parent / "prompts"
_SELF_CRITIQUE_TEMPLATE_PATH = _PROMPT_DIR / "reviewer_self_critique.md"


def _load_self_critique_prompt() -> str:
    return _SELF_CRITIQUE_TEMPLATE_PATH.read_text()


def parse_verdict(msg: str) -> str | None:
    if not msg:
        return None
    for line in reversed(msg.splitlines()):
        match = _VERDICT_RE.search(line)
        if match:
            return match.group(1).upper()
    return None


@dataclass(frozen=True)
class ReviewPrompts:
    worker_initial: str
    reviewer_initial: str
    worker_fix_template: str
    reviewer_recheck_template: str

    def validate(self) -> None:
        if VERDICT_REVIEWER_PLACEHOLDER not in self.worker_fix_template:
            raise ValueError(
                f"worker_fix_template must contain {VERDICT_REVIEWER_PLACEHOLDER}"
            )
        if WORKER_FINAL_PLACEHOLDER not in self.reviewer_recheck_template:
            raise ValueError(
                f"reviewer_recheck_template must contain {WORKER_FINAL_PLACEHOLDER}"
            )


@dataclass
class ReviewTurn:
    actor: str
    attempt: int
    result: AgentResult


@dataclass
class ReviewLoopResult:
    status: str
    attempts: int
    transcript: list[ReviewTurn] = field(default_factory=list)
    worker_session_id: str | None = None
    reviewer_session_id: str | None = None
    worker_backend: str = ""
    reviewer_backend: str = ""


def run_review_loop(
    task_dir: Path | str,
    prompts: ReviewPrompts,
    *,
    max_retries: int = 3,
    worker_sandbox: str = SANDBOX_DANGER_FULL_ACCESS,
    reviewer_sandbox: str = SANDBOX_READ_ONLY,
    worker_timeout_sec: float = 3600.0,
    reviewer_timeout_sec: float = 1800.0,
    log_path: Path | str | None = None,
    model: str | None = None,
    worker: AgentSession | None = None,
    reviewer: AgentSession | None = None,
    enable_reviewer_self_critique: bool = True,
) -> ReviewLoopResult:
    task_dir = Path(task_dir).resolve()
    task_dir.mkdir(parents=True, exist_ok=True)
    prompts.validate()

    if worker is None:
        worker = make_session(
            cwd=task_dir,
            sandbox=worker_sandbox,
            timeout_sec=worker_timeout_sec,
            model=model,
        )
    if reviewer is None:
        reviewer = make_session(
            cwd=task_dir,
            sandbox=reviewer_sandbox,
            timeout_sec=reviewer_timeout_sec,
            model=model,
        )

    transcript: list[ReviewTurn] = []

    log.info("review_loop: worker turn 1")
    w_result = worker.send(prompts.worker_initial)
    transcript.append(ReviewTurn("worker", 1, w_result))
    if not w_result.ok:
        return _finalize(
            "FAIL_WORKER_CRASH", 1, transcript, worker, reviewer, log_path
        )

    status = "FAIL_REVIEWER_EXHAUSTED"
    attempt = 1
    for attempt in range(1, max_retries + 1):
        if attempt == 1:
            r_prompt = prompts.reviewer_initial
        else:
            r_prompt = prompts.reviewer_recheck_template.replace(
                WORKER_FINAL_PLACEHOLDER, w_result.final_message
            )
        log.info("review_loop: reviewer turn %d", attempt)
        r_result = reviewer.send(r_prompt)
        transcript.append(ReviewTurn("reviewer", attempt, r_result))

        verdict = parse_verdict(r_result.final_message)
        if verdict is None:
            log.warning(
                "review_loop: reviewer reply on attempt %d had no VERDICT line",
                attempt,
            )
            status = "FAIL_VERDICT_UNPARSED"
            break
        if verdict == "PASS":
            if enable_reviewer_self_critique:
                log.info(
                    "review_loop: initial PASS on attempt %d — running "
                    "self-critique pass before accepting", attempt,
                )
                critique_prompt = _load_self_critique_prompt()
                c_result = reviewer.send(critique_prompt)
                transcript.append(
                    ReviewTurn("reviewer_self_critique", attempt, c_result)
                )
                second_verdict = parse_verdict(c_result.final_message)
                if second_verdict == "RETRY":
                    log.info(
                        "review_loop: self-critique flipped PASS → RETRY "
                        "on attempt %d", attempt,
                    )
                    # Treat the critique reply as the reviewer's effective
                    # verdict for the worker-fix path.
                    r_result = c_result
                    if attempt == max_retries:
                        log.warning(
                            "review_loop: self-critique RETRY exhausted retries"
                        )
                        status = "FAIL_REVIEWER_EXHAUSTED"
                        break
                    log.info(
                        "review_loop: worker turn %d (fix from self-critique)",
                        attempt + 1,
                    )
                    fix_prompt = prompts.worker_fix_template.replace(
                        VERDICT_REVIEWER_PLACEHOLDER, c_result.final_message
                    )
                    w_result = worker.send(fix_prompt)
                    transcript.append(ReviewTurn("worker", attempt + 1, w_result))
                    if not w_result.ok:
                        status = "FAIL_WORKER_CRASH"
                        break
                    continue  # next reviewer attempt
                if second_verdict is None:
                    log.warning(
                        "review_loop: self-critique reply had no VERDICT line; "
                        "treating as PASS-confirmed"
                    )
                # second_verdict == "PASS" or unparsed → keep PASS
            log.info("review_loop: PASS on attempt %d", attempt)
            status = "OK"
            break
        if attempt == max_retries:
            log.warning(
                "review_loop: reviewer still RETRY after %d attempt(s); giving up",
                attempt,
            )
            status = "FAIL_REVIEWER_EXHAUSTED"
            break

        log.info("review_loop: worker turn %d (fix)", attempt + 1)
        fix_prompt = prompts.worker_fix_template.replace(
            VERDICT_REVIEWER_PLACEHOLDER, r_result.final_message
        )
        w_result = worker.send(fix_prompt)
        transcript.append(ReviewTurn("worker", attempt + 1, w_result))
        if not w_result.ok:
            status = "FAIL_WORKER_CRASH"
            break

    return _finalize(status, attempt, transcript, worker, reviewer, log_path)


def _finalize(
    status: str,
    attempts: int,
    transcript: list[ReviewTurn],
    worker: AgentSession,
    reviewer: AgentSession,
    log_path: Path | str | None,
) -> ReviewLoopResult:
    if log_path is not None:
        _write_log(
            Path(log_path),
            transcript=transcript,
            status=status,
            worker_session=worker.session_id,
            reviewer_session=reviewer.session_id,
            worker_backend=worker.backend,
            reviewer_backend=reviewer.backend,
        )
    return ReviewLoopResult(
        status=status,
        attempts=attempts,
        transcript=transcript,
        worker_session_id=worker.session_id,
        reviewer_session_id=reviewer.session_id,
        worker_backend=worker.backend,
        reviewer_backend=reviewer.backend,
    )


def _write_log(
    log_path: Path,
    *,
    transcript: list[ReviewTurn],
    status: str,
    worker_session: str | None,
    reviewer_session: str | None,
    worker_backend: str = "?",
    reviewer_backend: str = "?",
) -> None:
    lines: list[str] = []
    lines.append("# Review loop log")
    lines.append("")
    lines.append(
        f"- completed_at: `{datetime.now(timezone.utc).isoformat(timespec='seconds')}`"
    )
    lines.append(f"- status: `{status}`")
    lines.append(f"- worker:   backend=`{worker_backend}`, session=`{worker_session or 'n/a'}`")
    lines.append(f"- reviewer: backend=`{reviewer_backend}`, session=`{reviewer_session or 'n/a'}`")
    lines.append(f"- turns: {len(transcript)}")
    lines.append("")
    for turn in transcript:
        lines.append("---")
        lines.append("")
        lines.append(
            f"## {turn.actor} — attempt {turn.attempt} "
            f"(backend={turn.result.backend or '?'}, "
            f"dur={turn.result.duration_sec:.1f}s, exit={turn.result.exit_code})"
        )
        lines.append("")
        if turn.result.files_created:
            head = ", ".join(f"`{p}`" for p in turn.result.files_created[:20])
            tail = " …" if len(turn.result.files_created) > 20 else ""
            lines.append(
                f"**files_created** ({len(turn.result.files_created)}): {head}{tail}"
            )
            lines.append("")
        if turn.result.files_modified:
            head = ", ".join(f"`{p}`" for p in turn.result.files_modified[:20])
            tail = " …" if len(turn.result.files_modified) > 20 else ""
            lines.append(
                f"**files_modified** ({len(turn.result.files_modified)}): {head}{tail}"
            )
            lines.append("")
        lines.append("```")
        lines.append((turn.result.final_message or "").rstrip())
        lines.append("```")
        lines.append("")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("\n".join(lines))
