"""Iterate phase — grow the research graph one node per round.

Each round (single-threaded in v1):

1. Open a reservation, allocate the next global integer N.
2. Build a graph summary from `scan_nodes(task_dir)` and inject it
   into the worker prompt along with `spec.md` and `N`.
3. Worker proposes ONE node, picking exactly one action:
     - `add_paper`     → `nodes/p<N>_<tag>/`
     - `propose_work`  → `nodes/w<N>_<tag>/` (new line of work, may
                         cite paper(s) and/or extend earlier work)
     - `merge_works`   → `nodes/w<N>_<tag>/` (combines ideas from ≥2
                         existing work nodes)
   The worker writes the node directly under `nodes/` (no staging tmp
   dir, since v1 is single-threaded). For work nodes, the worker MUST
   actually run `code/` and emit `report_metrics.json`.
4. Reviewer (read-only) audits and emits VERDICT: PASS / RETRY.
5. On PASS, autor audits the on-disk shape and closes the reservation.
6. `dashboard.md` is regenerated.
"""

from __future__ import annotations

import json
import logging
import shutil
import multiprocessing as mp
import os
import random
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from autor.infra.backend import (
    SANDBOX_DANGER_FULL_ACCESS,
    SANDBOX_READ_ONLY,
    AgentSession,
    make_session,
)
from autor.phases.review_loop import (
    ReviewLoopResult,
    ReviewPrompts,
    run_review_loop,
)
from autor.state import dashboard, guidance as guidance_mod
from autor.state.graph import (
    NODE_TYPE_PAPER,
    NODE_TYPE_WORK,
    format_graph_summary,
    parse_node_id,
    scan_nodes,
)
from autor.state.reservation import (
    CLOSE_AUDIT_FAILED,
    CLOSE_BAILED,
    CLOSE_COMMITTED,
    CLOSE_CRASHED,
    close_reservation,
    open_reservation,
)

log = logging.getLogger(__name__)

PROMPT_DIR = Path(__file__).parent.parent / "prompts"

GRAPH_INDEX_PLACEHOLDER = "<<GRAPH_INDEX>>"
ASSIGNED_N_PLACEHOLDER = "<<ASSIGNED_N>>"
SPEC_MD_PLACEHOLDER = "<<SPEC_MD>>"
HUMAN_GUIDANCE_PLACEHOLDER = "<<HUMAN_GUIDANCE>>"
ROUND_MODE_PLACEHOLDER = "<<ROUND_MODE>>"

FORCED_ADD_PAPER_PERIOD = 4   # every Nth round in this run forces add_paper

# Worker session lifespan (port from Aker). Each new worker session is born
# with a random target lifespan in [min, max] rounds. Smaller values lose
# accumulated reasoning; larger values risk getting stuck in a local mental
# model. Reviewer sessions are always fresh per round.
WORKER_SESSION_MIN_ROUNDS = 1
WORKER_SESSION_MAX_ROUNDS = 5


@dataclass
class _WorkerSessionState:
    """Per-slot worker-session lifecycle. Lives in the main process for
    serial mode, and in each subprocess (keyed by pid) for parallel mode."""

    session: AgentSession | None = None
    rounds_remaining: int = 0
    rng: random.Random | None = None

    def get_or_make(
        self,
        *,
        cwd: Path,
        sandbox: str,
        model: str | None,
        timeout_sec: float,
        min_rounds: int,
        max_rounds: int,
    ) -> AgentSession:
        """Return the live session if any, otherwise birth a new one."""
        if self.session is None or self.rounds_remaining <= 0:
            if self.rng is None:
                self.rng = random.Random()
            self.session = make_session(
                cwd=cwd,
                sandbox=sandbox,
                model=model,
                timeout_sec=timeout_sec,
            )
            if max_rounds <= 0 or min_rounds <= 0:
                # Disabled mode: every round gets a fresh session.
                self.rounds_remaining = 1
            else:
                self.rounds_remaining = self.rng.randint(
                    min_rounds, max(min_rounds, max_rounds)
                )
            log.info(
                "worker session born: backend=%s lifespan=%d round(s)",
                self.session.backend, self.rounds_remaining,
            )
        return self.session

    def consume_round(self) -> None:
        self.rounds_remaining = max(0, self.rounds_remaining - 1)

    def retire(self) -> None:
        """Force-retire the current session (e.g. on crash)."""
        self.session = None
        self.rounds_remaining = 0


# Module-level cache for parallel mode. Each subprocess (pid) keeps its own
# WorkerSessionState. With ProcessPoolExecutor + spawn, each subprocess has
# its own copy of this dict — pids do not collide across processes, but the
# dict itself is per-process state and not shared.
_PROC_WORKER_STATE: dict[int, _WorkerSessionState] = {}


def _proc_worker_state() -> _WorkerSessionState:
    pid = os.getpid()
    if pid not in _PROC_WORKER_STATE:
        _PROC_WORKER_STATE[pid] = _WorkerSessionState()
    return _PROC_WORKER_STATE[pid]


@dataclass
class RoundReport:
    round_index: int
    reservation_id: str
    reserved_n: int
    status: str          # "OK" | "FAIL_REVIEW" | "FAIL_AUDIT" | "FAIL_BAILED" | "FAIL_CRASH"
    new_node_id: str | None = None
    new_node_type: str | None = None
    audit_errors: list[str] = field(default_factory=list)
    review_status: str | None = None
    review_attempts: int | None = None
    worker_backend: str = ""
    reviewer_backend: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "OK"


@dataclass
class IterateReport:
    rounds: list[RoundReport] = field(default_factory=list)

    @property
    def successful_nodes(self) -> list[str]:
        return [r.new_node_id for r in self.rounds if r.ok and r.new_node_id]

    @property
    def num_ok(self) -> int:
        return sum(1 for r in self.rounds if r.ok)


def run(
    task_dir: Path | str,
    *,
    rounds: int = 1,
    parallel: int = 1,
    max_retries: int = 5,
    model: str | None = None,
    worker_timeout_sec: float = 3600.0,
    reviewer_timeout_sec: float = 3600.0,
    log_dir: Path | str | None = None,
    on_round_done: Callable[[RoundReport], None] | None = None,
    forced_add_paper_period: int = FORCED_ADD_PAPER_PERIOD,
    worker_session_min_rounds: int = WORKER_SESSION_MIN_ROUNDS,
    worker_session_max_rounds: int = WORKER_SESSION_MAX_ROUNDS,
    enable_reviewer_self_critique: bool = True,
) -> IterateReport:
    """Run `rounds` total iterate cycles, with `parallel` slots concurrently.

    `rounds` is the **total** node-creation budget across all slots, not
    per-slot. With `parallel=1` (default) the loop is serial and behaves
    identically to v1. With `parallel>1`, slot processes share the
    `_reservations.jsonl` ledger via fcntl; LLM calls and code execution
    overlap. The dashboard is regenerated by the main process after each
    completed round (under `dashboard_lock`).
    """
    task_dir = Path(task_dir).resolve()
    if not (task_dir / "spec.md").is_file():
        raise RuntimeError(f"{task_dir}/spec.md not found — run `autor new` first")
    if parallel < 1:
        raise ValueError(f"parallel must be >= 1, got {parallel}")

    if log_dir is None:
        log_dir = task_dir / "_iterate_logs"
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    spec_text = (task_dir / "spec.md").read_text()

    worker_initial_tpl = (PROMPT_DIR / "iterate_worker.md").read_text()
    reviewer_initial_tpl = (PROMPT_DIR / "iterate_reviewer.md").read_text()
    worker_fix_tpl = (PROMPT_DIR / "iterate_worker_fix.md").read_text()
    reviewer_recheck_tpl = (PROMPT_DIR / "iterate_reviewer_recheck.md").read_text()

    metric_names = dashboard.read_metric_names(task_dir)
    metric_directions = dashboard.read_metric_directions(task_dir)
    report = IterateReport()

    common_kwargs = dict(
        spec_text=spec_text,
        worker_initial_tpl=worker_initial_tpl,
        reviewer_initial_tpl=reviewer_initial_tpl,
        worker_fix_tpl=worker_fix_tpl,
        reviewer_recheck_tpl=reviewer_recheck_tpl,
        metric_names=metric_names,
        metric_directions=metric_directions,
        log_dir=log_dir,
        max_retries=max_retries,
        model=model,
        worker_timeout_sec=worker_timeout_sec,
        reviewer_timeout_sec=reviewer_timeout_sec,
        forced_add_paper_period=forced_add_paper_period,
        worker_session_min_rounds=worker_session_min_rounds,
        worker_session_max_rounds=worker_session_max_rounds,
        enable_reviewer_self_critique=enable_reviewer_self_critique,
    )

    if parallel == 1:
        # Serial path: a single WorkerSessionState carries across rounds.
        serial_state = _WorkerSessionState()
        for i in range(rounds):
            rr = _one_round(
                task_dir, round_index=i,
                worker_state=serial_state,
                **common_kwargs,
            )
            report.rounds.append(rr)
            dashboard.regenerate(task_dir, metric_names=metric_names)
            if on_round_done is not None:
                on_round_done(rr)
        return report

    # Parallel branch.
    log.info("iterate: running with %d parallel slots, %d total rounds", parallel, rounds)
    ctx = mp.get_context("spawn")
    with ProcessPoolExecutor(max_workers=parallel, mp_context=ctx) as ex:
        futures = [
            ex.submit(_run_one_round_subprocess, str(task_dir), i, common_kwargs)
            for i in range(rounds)
        ]
        for f in as_completed(futures):
            try:
                rr = f.result()
            except Exception:
                log.exception("slot raised an unexpected exception")
                # Synthesize a CRASH report so the round is counted.
                rr = RoundReport(
                    round_index=-1,
                    reservation_id="?",
                    reserved_n=-1,
                    status="FAIL_CRASH",
                )
            report.rounds.append(rr)
            from autor.infra.locks import dashboard_lock
            with dashboard_lock(task_dir):
                dashboard.regenerate(task_dir, metric_names=metric_names)
            if on_round_done is not None:
                on_round_done(rr)

    # Re-sort rounds by round_index for predictable reporting.
    report.rounds.sort(key=lambda r: r.round_index)
    return report


def _run_one_round_subprocess(
    task_dir_str: str, round_index: int, common_kwargs: dict
) -> RoundReport:
    """Top-level entry point for ProcessPoolExecutor — must be picklable.

    Each subprocess maintains its own `_WorkerSessionState` keyed by pid in
    the module-level `_PROC_WORKER_STATE` dict, so the worker session is
    preserved across the rounds that this particular subprocess handles.
    """
    return _one_round(
        Path(task_dir_str),
        round_index=round_index,
        worker_state=_proc_worker_state(),
        **common_kwargs,
    )


def _one_round(
    task_dir: Path,
    *,
    round_index: int,
    spec_text: str,
    worker_initial_tpl: str,
    reviewer_initial_tpl: str,
    worker_fix_tpl: str,
    reviewer_recheck_tpl: str,
    metric_names: list[str],
    log_dir: Path,
    max_retries: int,
    model: str | None,
    worker_timeout_sec: float,
    reviewer_timeout_sec: float,
    require_metric_keys: bool = True,
    forced_add_paper_period: int = FORCED_ADD_PAPER_PERIOD,
    worker_state: _WorkerSessionState | None = None,
    worker_session_min_rounds: int = WORKER_SESSION_MIN_ROUNDS,
    worker_session_max_rounds: int = WORKER_SESSION_MAX_ROUNDS,
    metric_directions: dict[str, str] | None = None,
    enable_reviewer_self_critique: bool = True,
) -> RoundReport:
    res = open_reservation(task_dir)
    log.info("iterate round %d: reserved N=%d (%s)", round_index, res.reserved_n, res.reservation_id)

    records = scan_nodes(task_dir)
    summary = format_graph_summary(
        records, metric_names=metric_names,
        metric_directions=metric_directions or {},
    )
    guidance_block = guidance_mod.render_for_prompt(task_dir)
    round_mode_block, forced_add_paper = _round_mode_block(
        round_index, period=forced_add_paper_period
    )

    pre_node_ids = {r.node_id for r in records}
    pre_snapshots = {r.node_id: _snapshot_node_dir(task_dir / "nodes" / r.node_id)
                     for r in records}

    worker_initial = (
        worker_initial_tpl
        .replace(SPEC_MD_PLACEHOLDER, spec_text)
        .replace(GRAPH_INDEX_PLACEHOLDER, summary)
        .replace(HUMAN_GUIDANCE_PLACEHOLDER, guidance_block)
        .replace(ROUND_MODE_PLACEHOLDER, round_mode_block)
        .replace(ASSIGNED_N_PLACEHOLDER, str(res.reserved_n))
    )
    reviewer_initial = (
        reviewer_initial_tpl
        .replace(SPEC_MD_PLACEHOLDER, spec_text)
        .replace(GRAPH_INDEX_PLACEHOLDER, summary)
        .replace(HUMAN_GUIDANCE_PLACEHOLDER, guidance_block)
        .replace(ROUND_MODE_PLACEHOLDER, round_mode_block)
        .replace(ASSIGNED_N_PLACEHOLDER, str(res.reserved_n))
    )

    prompts = ReviewPrompts(
        worker_initial=worker_initial,
        reviewer_initial=reviewer_initial,
        worker_fix_template=worker_fix_tpl,
        reviewer_recheck_template=reviewer_recheck_tpl,
    )

    ts = datetime.now().strftime("%Y%m%dT%H%M%S")
    log_path = log_dir / f"round_{round_index:03d}_{ts}.md"

    # Worker session carry: reuse across rounds within this slot's
    # randomly-drawn lifespan. Reviewer is always fresh.
    if worker_state is None:
        worker_state = _WorkerSessionState()
    try:
        worker = worker_state.get_or_make(
            cwd=task_dir,
            sandbox=SANDBOX_DANGER_FULL_ACCESS,
            model=model,
            timeout_sec=worker_timeout_sec,
            min_rounds=worker_session_min_rounds,
            max_rounds=worker_session_max_rounds,
        )
    except Exception:
        log.exception("worker session creation failed")
        close_reservation(
            task_dir, res.reservation_id, status=CLOSE_CRASHED,
            reason="worker_session_create_failed",
        )
        return RoundReport(
            round_index=round_index,
            reservation_id=res.reservation_id,
            reserved_n=res.reserved_n,
            status="FAIL_CRASH",
        )

    try:
        review = run_review_loop(
            task_dir,
            prompts,
            max_retries=max_retries,
            worker_sandbox=SANDBOX_DANGER_FULL_ACCESS,
            reviewer_sandbox=SANDBOX_READ_ONLY,
            worker_timeout_sec=worker_timeout_sec,
            reviewer_timeout_sec=reviewer_timeout_sec,
            log_path=log_path,
            model=model,
            worker=worker,        # carry-across-rounds session
            reviewer=None,        # always fresh
            enable_reviewer_self_critique=enable_reviewer_self_critique,
        )
        worker_state.consume_round()
        # Retire on worker crash so the next round opens a fresh session.
        if review.status == "FAIL_WORKER_CRASH":
            worker_state.retire()
    except Exception:
        log.exception("iterate round %d crashed", round_index)
        worker_state.retire()
        close_reservation(
            task_dir, res.reservation_id, status=CLOSE_CRASHED, reason="exception"
        )
        return RoundReport(
            round_index=round_index,
            reservation_id=res.reservation_id,
            reserved_n=res.reserved_n,
            status="FAIL_CRASH",
        )

    new_node, extra_new_nodes = _find_new_nodes(
        task_dir, pre_node_ids, res.reserved_n
    )

    if review.status != "OK":
        # If the worker still wrote a partial node dir, treat as audit fail.
        if new_node is None:
            close_reservation(
                task_dir, res.reservation_id, status=CLOSE_BAILED, reason=review.status
            )
            return RoundReport(
                round_index=round_index,
                reservation_id=res.reservation_id,
                reserved_n=res.reserved_n,
                status="FAIL_BAILED",
                review_status=review.status,
                review_attempts=review.attempts,
            )
        close_reservation(
            task_dir, res.reservation_id, status=CLOSE_AUDIT_FAILED, reason=review.status
        )
        return RoundReport(
            round_index=round_index,
            reservation_id=res.reservation_id,
            reserved_n=res.reserved_n,
            status="FAIL_REVIEW",
            new_node_id=new_node,
            new_node_type=_type_for(new_node),
            review_status=review.status,
            review_attempts=review.attempts,
            worker_backend=review.worker_backend,
            reviewer_backend=review.reviewer_backend,
        )

    if new_node is None:
        close_reservation(
            task_dir,
            res.reservation_id,
            status=CLOSE_BAILED,
            reason="reviewer_PASS_but_no_node_on_disk",
        )
        return RoundReport(
            round_index=round_index,
            reservation_id=res.reservation_id,
            reserved_n=res.reserved_n,
            status="FAIL_BAILED",
            review_status=review.status,
            review_attempts=review.attempts,
            worker_backend=review.worker_backend,
            reviewer_backend=review.reviewer_backend,
        )

    audit_errors = _audit_new_node(
        task_dir, new_node, res.reserved_n,
        metric_names=metric_names if require_metric_keys else None,
    )
    audit_errors += _audit_existing_nodes_unchanged(task_dir, pre_snapshots)
    if extra_new_nodes:
        audit_errors.append(
            f"worker created multiple new nodes at version index "
            f"{res.reserved_n}: {[new_node, *extra_new_nodes]}; "
            f"only one node is allowed per round"
        )
    if forced_add_paper and _type_for(new_node) != NODE_TYPE_PAPER:
        audit_errors.append(
            f"round_index {round_index} required action='add_paper' "
            f"(every {FORCED_ADD_PAPER_PERIOD} rounds), but worker produced "
            f"a {_type_for(new_node)} node {new_node!r}"
        )
    if audit_errors:
        # CRITICAL cleanup on audit failure — keeps the on-disk graph state
        # consistent so future rounds do not see partial / mutated nodes.
        # Without this, audit_failed nodes pollute the INDEX seen by later
        # workers, who "helpfully" try to fix missing files, cascading into
        # more audit failures.
        #
        # 1) Nuke the failing new-node directory entirely.
        # 2) Best-effort revert of modifications to existing nodes:
        #    - additions (the dominant case where a worker patched a parent
        #      node's missing report.md / notes.zh.md / etc.) → delete the
        #      added files so the parent node returns to its pre-round shape.
        #    - true changes / deletions are harder to restore (we only kept
        #      mtime+size snapshots, not content) — flag those in the log.
        # The reservation N stays retired regardless.
        nd = task_dir / "nodes" / new_node
        if nd.is_dir():
            try:
                shutil.rmtree(nd)
                log.info(
                    "iterate audit failed for %s — removed node directory "
                    "to keep graph state clean", new_node,
                )
            except OSError as e:
                log.warning("failed to clean up audit-failed node dir %s: %s", nd, e)
        for node_id, before in pre_snapshots.items():
            existing_dir = task_dir / "nodes" / node_id
            if not existing_dir.is_dir():
                log.warning(
                    "iterate audit: existing node %s was deleted by worker "
                    "and cannot be restored from snapshot", node_id,
                )
                continue
            after = _snapshot_node_dir(existing_dir)
            added_paths = sorted(set(after) - set(before))
            for rel in added_paths:
                try:
                    (existing_dir / rel).unlink()
                except OSError as e:
                    log.warning("could not revert added file %s/%s: %s", node_id, rel, e)
            if added_paths:
                log.info(
                    "iterate audit: reverted %d added file(s) on existing "
                    "node %s (worker tried to patch it)",
                    len(added_paths), node_id,
                )
            # Cleanup empty dirs left behind by the unlink loop (e.g. if a
            # whole new sub-directory was added under code/).
            for sub in sorted(
                (p for p in existing_dir.rglob("*") if p.is_dir()),
                key=lambda p: -len(str(p)),
            ):
                try:
                    sub.rmdir()
                except OSError:
                    pass  # not empty — leave alone
            changed_paths = sorted(
                f for f in set(before) & set(after) if before[f] != after[f]
            )
            removed_paths = sorted(set(before) - set(after))
            if changed_paths or removed_paths:
                log.warning(
                    "iterate audit: existing node %s has unrestored mutations "
                    "(changed=%s removed=%s); manual inspection may be needed",
                    node_id, changed_paths, removed_paths,
                )
        close_reservation(
            task_dir,
            res.reservation_id,
            status=CLOSE_AUDIT_FAILED,
            reason="; ".join(audit_errors)[:300],
        )
        return RoundReport(
            round_index=round_index,
            reservation_id=res.reservation_id,
            reserved_n=res.reserved_n,
            status="FAIL_AUDIT",
            new_node_id=new_node,
            new_node_type=_type_for(new_node),
            audit_errors=audit_errors,
            review_status=review.status,
            review_attempts=review.attempts,
            worker_backend=review.worker_backend,
            reviewer_backend=review.reviewer_backend,
        )

    close_reservation(task_dir, res.reservation_id, status=CLOSE_COMMITTED)
    return RoundReport(
        round_index=round_index,
        reservation_id=res.reservation_id,
        reserved_n=res.reserved_n,
        status="OK",
        new_node_id=new_node,
        new_node_type=_type_for(new_node),
        review_status=review.status,
        review_attempts=review.attempts,
    )


def _round_mode_block(
    round_index: int,
    *,
    period: int = FORCED_ADD_PAPER_PERIOD,
) -> tuple[str, bool]:
    """Return (markdown_block, forced_add_paper) for this round.

    Every `period`-th round in this run (round_index 0, period, 2*period, …)
    the worker is required to pick `add_paper`. Pass `period=0` to disable
    the forcing entirely (useful for tests or short manual runs).
    """
    forced = period > 0 and (round_index % period) == 0
    if forced:
        block = (
            "**MANDATORY action this round: `add_paper`.**\n"
            "\n"
            f"This is round {round_index} in the current run, and the\n"
            f"framework forces an `add_paper` action every "
            f"{period} rounds to keep the paper pool\n"
            "growing in step with the work-node DAG. You MUST pick\n"
            "`add_paper` and write a paper node at\n"
            "`nodes/p<<ASSIGNED_N>>_<tag>/`. Do NOT pick `propose_work`\n"
            "or `merge_works` this round — the audit will fail it.\n"
            "\n"
            "Bias toward broad coverage: if the existing pool clusters\n"
            "on one angle (e.g. only post-training quantization), look\n"
            "for an orthogonal angle — vector / product quantization,\n"
            "predictive coding, learned codebooks, transform coding,\n"
            "double-quantized scales, structured sparsity, lossless\n"
            "compression theory, etc. The point of the periodic forcing\n"
            "is to import knowledge the work-node search has not\n"
            "discovered organically.\n"
        )
    else:
        block = (
            "**Free choice this round** — pick whichever of `add_paper` /\n"
            "`propose_work` / `merge_works` best advances the graph. Bear\n"
            "in mind the diversity preference described below: a fresh\n"
            "axis beats yet another stack of the same techniques.\n"
        )
    return block, forced


def _find_new_nodes(
    task_dir: Path, pre_node_ids: set[str], reserved_n: int
) -> tuple[str | None, list[str]]:
    """Find every node directory created this round at the reserved N.

    Returns `(primary, extras)`. `primary` is one chosen candidate (or
    None if nothing showed up). `extras` is any additional new node
    directories at the same reserved_n — these indicate a worker that
    created more than one node this round, which is a contract
    violation the audit should flag.
    """
    nodes_dir = task_dir / "nodes"
    if not nodes_dir.is_dir():
        return None, []
    candidates: list[str] = []
    for child in sorted(nodes_dir.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if child.name in pre_node_ids:
            continue
        parsed = parse_node_id(child.name)
        if parsed is None:
            continue
        _, idx = parsed
        if idx == reserved_n:
            candidates.append(child.name)
    if not candidates:
        return None, []
    if len(candidates) > 1:
        log.warning("multiple candidate new nodes for N=%d: %s", reserved_n, candidates)
    return candidates[0], candidates[1:]


def _type_for(node_id: str | None) -> str | None:
    if not node_id:
        return None
    parsed = parse_node_id(node_id)
    return parsed[0] if parsed else None


def _audit_new_node(
    task_dir: Path,
    node_id: str,
    reserved_n: int,
    *,
    metric_names: list[str] | None = None,
) -> list[str]:
    parsed = parse_node_id(node_id)
    if parsed is None:
        return [f"node id {node_id!r} does not match `[wp]<N>_<tag>`"]
    node_type, idx = parsed
    if idx != reserved_n:
        return [f"node id {node_id!r} has version_index {idx}, reserved {reserved_n}"]

    nd = task_dir / "nodes" / node_id
    errors: list[str] = []

    meta_path = nd / "meta.json"
    if not meta_path.is_file():
        errors.append("missing meta.json")
        return errors
    try:
        meta = json.loads(meta_path.read_text())
    except json.JSONDecodeError as e:
        return [f"meta.json invalid JSON: {e}"]

    if meta.get("node_id") != node_id:
        errors.append(
            f"meta.node_id={meta.get('node_id')!r} != directory name {node_id!r}"
        )
    if meta.get("node_type") != node_type:
        errors.append(
            f"meta.node_type={meta.get('node_type')!r} != expected {node_type!r}"
        )
    parents = meta.get("parents") or []
    if not isinstance(parents, list):
        errors.append("meta.parents must be a list")
    action = meta.get("action")
    valid_actions = {"add_paper", "propose_work", "merge_works"}
    if action not in valid_actions:
        errors.append(f"meta.action={action!r} not in {valid_actions}")

    # Per-type contract.
    if node_type == NODE_TYPE_PAPER:
        for f in ("abstract.md", "key_idea.md"):
            if not (nd / f).is_file():
                errors.append(f"missing {f}")
        if action != "add_paper":
            errors.append(f"paper node action must be 'add_paper', got {action!r}")
    else:  # work
        for f in (
            "report.md", "report.zh.md", "report_metrics.json",
            "notes.md", "notes.zh.md",
        ):
            if not (nd / f).is_file():
                errors.append(f"missing {f}")
        if not (nd / "code").is_dir():
            errors.append("missing code/ directory")
        if action not in ("propose_work", "merge_works"):
            errors.append(f"work node action must be propose_work or merge_works, got {action!r}")
        mpath = nd / "report_metrics.json"
        metrics_obj = None
        if mpath.is_file():
            try:
                metrics_obj = json.loads(mpath.read_text())
                if not isinstance(metrics_obj, dict) or not metrics_obj:
                    errors.append("report_metrics.json must be a non-empty object")
            except json.JSONDecodeError as e:
                errors.append(f"report_metrics.json invalid JSON: {e}")
        if metric_names and isinstance(metrics_obj, dict):
            declared = set(metric_names)
            actual = set(metrics_obj.keys())
            missing_keys = declared - actual
            extra_keys = actual - declared
            if missing_keys:
                errors.append(
                    f"report_metrics.json missing metric keys declared in "
                    f"spec.md: {sorted(missing_keys)}"
                )
            if extra_keys:
                errors.append(
                    f"report_metrics.json has extra keys not declared in "
                    f"spec.md: {sorted(extra_keys)}"
                )
            for k in declared & actual:
                v = metrics_obj.get(k)
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    errors.append(
                        f"report_metrics.json[{k!r}] = {v!r} is not a number"
                    )
        # merge_works needs ≥2 work parents
        if action == "merge_works":
            work_parents = [
                p for p in _normalized_parents(parents)
                if (parse_node_id(p) or (None, None))[0] == NODE_TYPE_WORK
            ]
            if len(work_parents) < 2:
                errors.append(f"merge_works needs ≥2 work parents, got {work_parents}")

        # Validate parents exist on disk
        for pid in _normalized_parents(parents):
            if not (task_dir / "nodes" / pid).is_dir():
                errors.append(f"parent {pid!r} not found on disk")

    return errors


def _normalized_parents(parents) -> list[str]:
    out: list[str] = []
    for p in parents:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict) and "node_id" in p:
            out.append(str(p["node_id"]))
    return out


_AUDIT_IGNORE_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
_AUDIT_IGNORE_SUFFIXES = (".pyc", ".pyo")


def _snapshot_node_dir(node_dir: Path) -> dict[str, tuple[float, int]]:
    """Take a (relative_path → (mtime, size)) snapshot of one committed node.

    Used by `_audit_existing_nodes_unchanged` to detect whether the worker
    accidentally rewrote or deleted files inside a node it was not meant
    to touch.

    Skips Python bytecode artefacts (`__pycache__/`, `*.pyc`, `*.pyo`) and
    common tool caches: a worker that imports a parent node's `code/run.py`
    will cause CPython to write `.pyc` files into that node's
    `code/__pycache__/`, which would otherwise trip the mutation audit
    despite the source files being untouched.
    """
    if not node_dir.is_dir():
        return {}
    snap: dict[str, tuple[float, int]] = {}
    for p in node_dir.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix in _AUDIT_IGNORE_SUFFIXES:
            continue
        if any(part in _AUDIT_IGNORE_DIRS for part in p.parts):
            continue
        try:
            st = p.stat()
        except FileNotFoundError:
            continue
        snap[str(p.relative_to(node_dir))] = (st.st_mtime, st.st_size)
    return snap


def _audit_existing_nodes_unchanged(
    task_dir: Path,
    pre_snapshots: dict[str, dict[str, tuple[float, int]]],
) -> list[str]:
    """Compare current state of every previously-committed node against the
    pre-round snapshot. Any addition / deletion / mtime+size change inside
    those directories is an audit violation: the worker is only allowed to
    write under its own newly-created node directory.
    """
    errors: list[str] = []
    for node_id, before in pre_snapshots.items():
        node_dir = task_dir / "nodes" / node_id
        if not node_dir.is_dir():
            errors.append(f"existing node {node_id!r} was deleted during round")
            continue
        after = _snapshot_node_dir(node_dir)
        added = sorted(set(after) - set(before))
        removed = sorted(set(before) - set(after))
        changed = sorted(
            f for f in set(before) & set(after) if before[f] != after[f]
        )
        if added or removed or changed:
            parts = []
            if added:
                parts.append(f"added={added[:5]}")
            if removed:
                parts.append(f"removed={removed[:5]}")
            if changed:
                parts.append(f"changed={changed[:5]}")
            errors.append(
                f"existing node {node_id!r} was modified during round: " + "; ".join(parts)
            )
    return errors
