"""Bootstrap phase — seed the graph with paper nodes + one baseline work node.

After `spec.md` is written, the bootstrap worker:

1. Searches the web (WebSearch / WebFetch) for at least three papers /
   blog posts / technical reports relevant to the research goal and
   creates `nodes/p<N>_<tag>/` for each (`abstract.md` + `key_idea.md`
   + `meta.json` + `notes.md`).
2. Writes a single baseline work node `nodes/w<M>_baseline/` whose
   `code/` actually runs and produces `report_metrics.json`. The
   worker runs the code in its own sandbox and pastes the resulting
   metrics into `report.md`.

A reviewer in a read-only sandbox checks the contract; the loop
retries on RETRY up to `max_retries`.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from autor.infra.backend import SANDBOX_DANGER_FULL_ACCESS, SANDBOX_READ_ONLY
from autor.phases.review_loop import (
    ReviewLoopResult,
    ReviewPrompts,
    run_review_loop,
)
from autor.state import dashboard
from autor.state.graph import (
    NODE_TYPE_PAPER,
    NODE_TYPE_WORK,
    parse_node_id,
    scan_nodes,
)

log = logging.getLogger(__name__)

PROMPT_DIR = Path(__file__).parent.parent / "prompts"


@dataclass
class BootstrapReport:
    status: str   # "OK" | "FAIL_REVIEW" | "FAIL_AUDIT"
    review: ReviewLoopResult
    audit_errors: list[str] = field(default_factory=list)
    seeded_papers: list[str] = field(default_factory=list)
    seeded_work: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "OK"


def audit(task_dir: Path | str) -> tuple[list[str], list[str]]:
    """Return (missing_files, errors) describing whether bootstrap is complete."""
    task_dir = Path(task_dir).resolve()
    missing: list[str] = []
    errors: list[str] = []

    if not (task_dir / "spec.md").is_file():
        missing.append("spec.md")
        return missing, errors

    records = scan_nodes(task_dir)
    papers = [r for r in records if r.node_type == NODE_TYPE_PAPER]
    work = [r for r in records if r.node_type == NODE_TYPE_WORK]

    if len(papers) < 3:
        errors.append(
            f"need ≥3 paper nodes (bootstrap_worker.md contract), found {len(papers)}"
        )
    # "≥1" is correct as a long-term check: subsequent iterate phases will
    # add more work nodes. The bootstrap_worker prompt asks for exactly 1
    # baseline; that is enforced by the prompt + reviewer, not here.
    if len(work) < 1:
        errors.append(f"need ≥1 work node (baseline), found {len(work)}")

    metric_names = dashboard.read_metric_names(task_dir)

    for r in papers:
        nd = task_dir / "nodes" / r.node_id
        for f in ("abstract.md", "key_idea.md", "meta.json"):
            if not (nd / f).is_file():
                errors.append(f"{r.node_id}: missing {f}")

    for r in work:
        nd = task_dir / "nodes" / r.node_id
        for f in ("report.md", "meta.json", "report_metrics.json"):
            if not (nd / f).is_file():
                errors.append(f"{r.node_id}: missing {f}")
        if not (nd / "code").is_dir():
            errors.append(f"{r.node_id}: missing code/ directory")
        mpath = nd / "report_metrics.json"
        if mpath.is_file():
            try:
                m = json.loads(mpath.read_text())
            except json.JSONDecodeError as e:
                errors.append(f"{r.node_id}: report_metrics.json invalid JSON: {e}")
                continue
            if not isinstance(m, dict) or not m:
                errors.append(
                    f"{r.node_id}: report_metrics.json must be a non-empty object"
                )
                continue
            if metric_names:
                declared = set(metric_names)
                actual = set(m.keys())
                if declared - actual:
                    errors.append(
                        f"{r.node_id}: report_metrics.json missing keys "
                        f"declared in spec.md: {sorted(declared - actual)}"
                    )
                if actual - declared:
                    errors.append(
                        f"{r.node_id}: report_metrics.json has extra keys "
                        f"not declared in spec.md: {sorted(actual - declared)}"
                    )
                for k in declared & actual:
                    v = m.get(k)
                    if not isinstance(v, (int, float)) or isinstance(v, bool):
                        errors.append(
                            f"{r.node_id}: report_metrics.json[{k!r}] = {v!r} "
                            f"is not a number"
                        )

    return missing, errors


def run(
    task_dir: Path | str,
    *,
    max_retries: int = 3,
    log_path: Path | str | None = None,
    model: str | None = None,
    worker_timeout_sec: float = 3600.0,
    reviewer_timeout_sec: float = 1800.0,
) -> BootstrapReport:
    task_dir = Path(task_dir).resolve()

    spec_text = (task_dir / "spec.md").read_text()
    worker_initial = (PROMPT_DIR / "bootstrap_worker.md").read_text().replace(
        "<<SPEC_MD>>", spec_text
    )
    reviewer_initial = (PROMPT_DIR / "bootstrap_reviewer.md").read_text().replace(
        "<<SPEC_MD>>", spec_text
    )
    worker_fix = (PROMPT_DIR / "bootstrap_worker_fix.md").read_text()
    reviewer_recheck = (PROMPT_DIR / "bootstrap_reviewer_recheck.md").read_text()

    prompts = ReviewPrompts(
        worker_initial=worker_initial,
        reviewer_initial=reviewer_initial,
        worker_fix_template=worker_fix,
        reviewer_recheck_template=reviewer_recheck,
    )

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
    )

    if review.status != "OK":
        return BootstrapReport(status="FAIL_REVIEW", review=review)

    missing, errors = audit(task_dir)
    if missing or errors:
        return BootstrapReport(
            status="FAIL_AUDIT",
            review=review,
            audit_errors=missing + errors,
        )

    metric_names = dashboard.read_metric_names(task_dir)
    dashboard.regenerate(task_dir, metric_names=metric_names)

    seeded_papers: list[str] = []
    seeded_work: list[str] = []
    for r in scan_nodes(task_dir):
        if r.node_type == NODE_TYPE_PAPER:
            seeded_papers.append(r.node_id)
        else:
            seeded_work.append(r.node_id)

    return BootstrapReport(
        status="OK",
        review=review,
        seeded_papers=seeded_papers,
        seeded_work=seeded_work,
    )
