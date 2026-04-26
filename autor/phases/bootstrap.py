"""Bootstrap phase — multi-step orchestration.

After `spec.md` is written, the bootstrap pipeline runs four
sub-phases sequentially:

1. **data_prep**: AI-decided protocol for dumping real LLM KV cache.
   Produces `tasks/<task>/data/{prepare.py, kv_truth.pt, manifest.json}`
   used by every subsequent node as the canonical evaluation input.

2. **papers**: ≥ 3 paper nodes scoped to KV-cache compression
   methods + a couple of background references. Each paper marked
   `purpose: "baseline_candidate" | "background"`.

3. **simple_baseline**: one trivial identity-codec work node
   (`provenance: "simple_baseline"`) that validates the eval
   pipeline reads `data/kv_truth.pt` correctly and the metric
   formulas produce non-zero numbers in the FP32 domain.

4. **sota_baselines**: one or more `propose_work` work nodes
   implementing published SOTA methods (`provenance:
   "published_baseline_port"`). The orchestrator keeps requesting
   one node per turn while the bootstrap budget has remaining time
   and at least one baseline_candidate paper has not yet been
   ported. Minimum 1 baseline.

Each sub-phase is a separate `run_review_loop` call with its own
prompt template + audit step. `bootstrap.audit()` is the gate that
decides whether each sub-phase succeeded before moving to the next.
"""

from __future__ import annotations

import json
import logging
import time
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
from autor.state.reservation import (
    CLOSE_AUDIT_FAILED,
    CLOSE_COMMITTED,
    close_reservation,
    open_reservation,
)

log = logging.getLogger(__name__)

PROMPT_DIR = Path(__file__).parent.parent / "prompts"

PROVENANCE_SIMPLE_BASELINE = "simple_baseline"
PROVENANCE_PUBLISHED_PORT = "published_baseline_port"


@dataclass
class SubPhaseReport:
    name: str
    status: str          # "OK" | "FAIL_REVIEW" | "FAIL_AUDIT" | "FAIL_BUDGET" | "FAIL_BAILED"
    review: ReviewLoopResult | None = None
    audit_errors: list[str] = field(default_factory=list)
    nodes_committed: list[str] = field(default_factory=list)
    deviations: list[dict] = field(default_factory=list)
    """Recorded `deviations` entries from any artefacts produced this
    sub-phase (manifest.json for data_prep; meta.json for work nodes).
    Surfaced to the user but not gating — the audit treats them as
    accepted by the reviewer."""


@dataclass
class BootstrapReport:
    status: str   # "OK" | "FAIL_<sub-phase>"
    phases: list[SubPhaseReport] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "OK"

    @property
    def review(self) -> ReviewLoopResult | None:
        """Backwards-compat: surface the most recently failed (or last) review."""
        for p in reversed(self.phases):
            if p.review is not None:
                return p.review
        return None

    @property
    def audit_errors(self) -> list[str]:
        out: list[str] = []
        for p in self.phases:
            out.extend(p.audit_errors)
        return out

    @property
    def seeded_papers(self) -> list[str]:
        return [
            n for p in self.phases for n in p.nodes_committed if n.startswith("p")
        ]

    @property
    def seeded_work(self) -> list[str]:
        return [
            n for p in self.phases for n in p.nodes_committed if n.startswith("w")
        ]

    @property
    def all_deviations(self) -> list[tuple[str, dict]]:
        """Flat list of (sub_phase_name, deviation_dict) across all phases."""
        out: list[tuple[str, dict]] = []
        for p in self.phases:
            for d in p.deviations:
                out.append((p.name, d))
        return out


# ---------------------------- audits ----------------------------------


def _audit_data_prep(task_dir: Path) -> list[str]:
    """Framework-level audit of data prep: only generic structural checks.

    Task-specific contract validation (which files must exist, what
    dtype / shape / value-domain constraints apply) lives in the
    reviewer prompt + spec.md sec 8a, not here.

    Generic invariants this audit enforces:
      - `data/` directory exists
      - `data/manifest.json` exists and is valid JSON
      - `manifest.json` has a non-empty `rationale` field
    Anything else is the reviewer's job.
    """
    errors: list[str] = []
    data_dir = task_dir / "data"
    if not data_dir.is_dir():
        errors.append("data/ directory not created")
        return errors
    manifest_path = data_dir / "manifest.json"
    if not manifest_path.is_file():
        errors.append("data/manifest.json missing")
        return errors
    try:
        manifest = json.loads(manifest_path.read_text())
    except json.JSONDecodeError as e:
        errors.append(f"data/manifest.json invalid JSON: {e}")
        return errors
    if not isinstance(manifest, dict):
        errors.append("data/manifest.json must be a JSON object")
        return errors
    rationale = manifest.get("rationale")
    if not isinstance(rationale, str) or len(rationale.strip()) < 10:
        errors.append(
            "data/manifest.json must include a non-trivial 'rationale' field "
            "(≥ 10 chars) describing the protocol decisions"
        )

    # Hard-check required_data_fields from spec.md frontmatter.
    # For each declared (key, expected) pair, the manifest must either
    # contain that exact value OR record a deviation whose clause is
    # 'required_data_fields/<key>'. Silent mismatch is rejected.
    required = dashboard.read_required_data_fields(task_dir)
    if required:
        deviation_clauses = {
            str(d.get("clause", ""))
            for d in (manifest.get("deviations") or [])
            if isinstance(d, dict)
        }
        for field, expected in required.items():
            clause_key = f"required_data_fields/{field}"
            actual = manifest.get(field)
            actual_str = str(actual) if actual is not None else None
            if actual_str == expected:
                continue
            if clause_key in deviation_clauses:
                continue
            errors.append(
                f"spec.md required_data_fields/{field}={expected!r} but "
                f"manifest has {actual!r}. If this substitution is intentional, "
                f"record a deviation with clause='{clause_key}' and rerun; "
                f"otherwise fix prepare.py."
            )
    return errors


def _audit_paper_subphase_min(task_dir: Path, min_papers: int = 3) -> list[str]:
    errors: list[str] = []
    records = scan_nodes(task_dir)
    papers = [r for r in records if r.node_type == NODE_TYPE_PAPER]
    if len(papers) < min_papers:
        errors.append(f"need ≥{min_papers} paper nodes, found {len(papers)}")
    purposes = []
    for r in papers:
        nd = task_dir / "nodes" / r.node_id
        for f in ("abstract.md", "key_idea.md", "meta.json"):
            if not (nd / f).is_file():
                errors.append(f"{r.node_id}: missing {f}")
        purposes.append(r.meta.get("purpose"))
    if not any(p == "baseline_candidate" for p in purposes):
        errors.append(
            "no paper has purpose='baseline_candidate' — sub-phase 4 will have "
            "no candidates to port"
        )
    return errors


def _audit_simple_baseline(task_dir: Path) -> list[str]:
    """Framework-level audit of the simple-baseline work node.

    Generic invariants only:
      - exactly 1 work node with provenance="simple_baseline"
      - has code/ dir, report.md, report_metrics.json, meta.json
      - report_metrics.json keys match spec frontmatter, values numeric

    Task-specific sanity (e.g. "metric X must be > 0 because of Y")
    lives in the reviewer prompt + spec.md sec 8c, not here.
    """
    errors: list[str] = []
    records = scan_nodes(task_dir)
    simple = [
        r for r in records
        if r.node_type == NODE_TYPE_WORK
        and r.meta.get("provenance") == PROVENANCE_SIMPLE_BASELINE
    ]
    if len(simple) != 1:
        errors.append(
            f"expected exactly 1 simple_baseline work node, found {len(simple)}"
        )
        return errors
    nd = task_dir / "nodes" / simple[0].node_id
    for f in ("report.md", "report_metrics.json", "meta.json"):
        if not (nd / f).is_file():
            errors.append(f"{simple[0].node_id}: missing {f}")
    if not (nd / "code").is_dir():
        errors.append(f"{simple[0].node_id}: missing code/ directory")
    metric_names = dashboard.read_metric_names(task_dir)
    mpath = nd / "report_metrics.json"
    if mpath.is_file():
        try:
            m = json.loads(mpath.read_text())
        except json.JSONDecodeError as e:
            errors.append(f"{simple[0].node_id}: report_metrics.json invalid JSON: {e}")
            return errors
        for k in metric_names:
            if k not in m:
                errors.append(
                    f"{simple[0].node_id}: report_metrics.json missing key {k!r}"
                )
            elif not isinstance(m[k], (int, float)) or isinstance(m[k], bool):
                errors.append(
                    f"{simple[0].node_id}: report_metrics.json[{k!r}] not numeric"
                )
    return errors


def _audit_sota_baselines(task_dir: Path, min_count: int = 1) -> list[str]:
    errors: list[str] = []
    records = scan_nodes(task_dir)
    ports = [
        r for r in records
        if r.node_type == NODE_TYPE_WORK
        and r.meta.get("provenance") == PROVENANCE_PUBLISHED_PORT
    ]
    if len(ports) < min_count:
        errors.append(
            f"need ≥{min_count} published_baseline_port work nodes, found {len(ports)}"
        )
    return errors


def audit(task_dir: Path | str) -> tuple[list[str], list[str]]:
    """Top-level audit: is bootstrap done? Returns (missing, errors).

    Compatible with cli.py's idempotency check. "Done" means: spec.md +
    data prep + ≥3 papers + 1 simple baseline + ≥1 SOTA baseline.
    """
    task_dir = Path(task_dir).resolve()
    missing: list[str] = []
    errors: list[str] = []

    if not (task_dir / "spec.md").is_file():
        missing.append("spec.md")
        return missing, errors

    errors.extend(_audit_data_prep(task_dir))
    errors.extend(_audit_paper_subphase_min(task_dir))
    errors.extend(_audit_simple_baseline(task_dir))
    errors.extend(_audit_sota_baselines(task_dir, min_count=1))

    return missing, errors


# ---------------------------- runners ---------------------------------


def _spec_text(task_dir: Path) -> str:
    return (task_dir / "spec.md").read_text()


def _read_data_deviations(task_dir: Path) -> list[dict]:
    """Read deviations from data/manifest.json. Returns [] if file missing,
    JSON-broken, or no deviations field."""
    mf = task_dir / "data" / "manifest.json"
    if not mf.is_file():
        return []
    try:
        m = json.loads(mf.read_text())
    except json.JSONDecodeError:
        return []
    devs = m.get("deviations") or []
    return devs if isinstance(devs, list) else []


def _read_work_node_deviations(task_dir: Path, node_id: str) -> list[dict]:
    """Read deviations from a work node's meta.json."""
    mf = task_dir / "nodes" / node_id / "meta.json"
    if not mf.is_file():
        return []
    try:
        m = json.loads(mf.read_text())
    except json.JSONDecodeError:
        return []
    devs = m.get("deviations") or []
    return devs if isinstance(devs, list) else []


def _build_prompts(prefix: str, **substitutions) -> ReviewPrompts:
    """Load `bootstrap_<prefix>_{worker,reviewer,worker_fix,reviewer_recheck}.md`,
    apply substitutions, return ReviewPrompts."""
    def _load(name: str) -> str:
        text = (PROMPT_DIR / f"bootstrap_{prefix}_{name}.md").read_text()
        for k, v in substitutions.items():
            text = text.replace(f"<<{k}>>", v)
        return text
    return ReviewPrompts(
        worker_initial=_load("worker"),
        reviewer_initial=_load("reviewer"),
        worker_fix_template=_load("worker_fix"),
        reviewer_recheck_template=_load("reviewer_recheck"),
    )


def _run_subphase(
    task_dir: Path,
    *,
    name: str,
    prompts: ReviewPrompts,
    audit_fn,
    max_retries: int,
    log_path: Path,
    model: str | None,
    worker_timeout_sec: float,
    reviewer_timeout_sec: float,
    enable_reviewer_self_critique: bool = True,
) -> SubPhaseReport:
    """Drive one worker+reviewer dialog, then audit. Returns SubPhaseReport."""
    log.info("bootstrap sub-phase '%s' starting", name)
    pre_node_ids = {r.node_id for r in scan_nodes(task_dir)}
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
        enable_reviewer_self_critique=enable_reviewer_self_critique,
    )
    if review.status != "OK":
        return SubPhaseReport(
            name=name, status="FAIL_REVIEW", review=review,
        )
    errs = audit_fn(task_dir)
    if errs:
        return SubPhaseReport(
            name=name, status="FAIL_AUDIT", review=review, audit_errors=errs,
        )
    new_node_ids = [
        r.node_id for r in scan_nodes(task_dir) if r.node_id not in pre_node_ids
    ]
    return SubPhaseReport(
        name=name, status="OK", review=review, nodes_committed=new_node_ids,
    )


def _next_assigned_n(task_dir: Path) -> int:
    """Next free version_index, accounting for any reservations / nodes."""
    res = open_reservation(task_dir)
    return res.reserved_n, res.reservation_id


def _close_phase_reservations(
    task_dir: Path, reservations: list[tuple[str, str]]
) -> None:
    """Close every reservation opened during a multi-node sub-phase."""
    for rid, status in reservations:
        try:
            close_reservation(task_dir, rid, status=status)
        except Exception:
            log.exception("failed to close reservation %s", rid)


def _format_paper_pool(task_dir: Path) -> str:
    """Render a compact list of paper nodes for substitution into prompts."""
    records = scan_nodes(task_dir)
    papers = [r for r in records if r.node_type == NODE_TYPE_PAPER]
    if not papers:
        return "_(none)_"
    lines: list[str] = []
    for r in papers:
        purpose = r.meta.get("purpose", "?")
        title = r.meta.get("title", "?")
        techs = ",".join(r.meta.get("techniques", [])[:5])
        lines.append(
            f"- `{r.node_id}` [{purpose}] — {title} ({techs})"
        )
    return "\n".join(lines)


def _format_existing_baseline_ports(task_dir: Path) -> str:
    records = scan_nodes(task_dir)
    ports = [
        r for r in records
        if r.node_type == NODE_TYPE_WORK
        and r.meta.get("provenance") == PROVENANCE_PUBLISHED_PORT
    ]
    if not ports:
        return "_(none yet — you are the first baseline port)_"
    lines: list[str] = []
    for r in ports:
        parents = [
            p["node_id"] for p in (r.meta.get("parents") or [])
            if isinstance(p, dict) and "node_id" in p
        ]
        lines.append(
            f"- `{r.node_id}` (parents: {parents}, direction: "
            f"{r.meta.get('direction', '?')[:80]})"
        )
    return "\n".join(lines)


# ---------------------------- public entry ----------------------------


def run(
    task_dir: Path | str,
    *,
    max_retries: int = 3,
    log_path: Path | str | None = None,   # legacy shim — we use a directory
    model: str | None = None,
    worker_timeout_sec: float = 5400.0,
    reviewer_timeout_sec: float = 1800.0,
    total_budget_sec: float = 14400.0,    # 4 hours total bootstrap budget
    sota_min: int = 1,
    enable_reviewer_self_critique: bool = True,
) -> BootstrapReport:
    """Run all four bootstrap sub-phases. Stop on first FAIL.

    `total_budget_sec`: the orchestrator stops launching new SOTA-port
    rounds when this many seconds have elapsed since `run()` started.
    Sub-phase 1 (data prep), sub-phase 2 (papers), and sub-phase 3
    (simple baseline) always run (no time-boxing on them — if they're
    too slow, the user has bigger problems).
    """
    task_dir = Path(task_dir).resolve()
    spec_text = _spec_text(task_dir)
    log_dir = task_dir / "_bootstrap_logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    report = BootstrapReport(status="OK")
    t_start = time.monotonic()

    # Sub-phase 1: data prep
    if not _audit_data_prep(task_dir):
        log.info("bootstrap: data already prepared, skipping sub-phase 1")
    else:
        prompts = _build_prompts("data_prep", SPEC_MD=spec_text)
        sp = _run_subphase(
            task_dir,
            name="data_prep",
            prompts=prompts,
            audit_fn=_audit_data_prep,
            max_retries=max_retries,
            log_path=log_dir / "01_data_prep.md",
            model=model,
            worker_timeout_sec=worker_timeout_sec,
            reviewer_timeout_sec=reviewer_timeout_sec,
            enable_reviewer_self_critique=enable_reviewer_self_critique,
        )
        if sp.status == "OK":
            sp.deviations = _read_data_deviations(task_dir)
        report.phases.append(sp)
        if sp.status != "OK":
            report.status = "FAIL_DATA_PREP"
            return report

    # Sub-phase 2: papers
    if not _audit_paper_subphase_min(task_dir):
        log.info("bootstrap: paper pool already seeded, skipping sub-phase 2")
    else:
        prompts = _build_prompts("papers", SPEC_MD=spec_text)
        sp = _run_subphase(
            task_dir,
            name="papers",
            prompts=prompts,
            audit_fn=_audit_paper_subphase_min,
            max_retries=max_retries,
            log_path=log_dir / "02_papers.md",
            model=model,
            worker_timeout_sec=worker_timeout_sec,
            reviewer_timeout_sec=reviewer_timeout_sec,
            enable_reviewer_self_critique=enable_reviewer_self_critique,
        )
        report.phases.append(sp)
        if sp.status != "OK":
            report.status = "FAIL_PAPERS"
            return report

    # Sub-phase 3: simple baseline
    if not _audit_simple_baseline(task_dir):
        log.info("bootstrap: simple baseline already present, skipping sub-phase 3")
    else:
        n, rid = _next_assigned_n(task_dir)
        try:
            prompts = _build_prompts(
                "simple_baseline", SPEC_MD=spec_text, ASSIGNED_N=str(n),
            )
            sp = _run_subphase(
                task_dir,
                name="simple_baseline",
                prompts=prompts,
                audit_fn=_audit_simple_baseline,
                max_retries=max_retries,
                log_path=log_dir / "03_simple_baseline.md",
                model=model,
                worker_timeout_sec=worker_timeout_sec,
                reviewer_timeout_sec=reviewer_timeout_sec,
            enable_reviewer_self_critique=enable_reviewer_self_critique,
            )
            close_reservation(
                task_dir, rid,
                status=CLOSE_COMMITTED if sp.status == "OK" else CLOSE_AUDIT_FAILED,
            )
        except Exception:
            close_reservation(task_dir, rid, status=CLOSE_AUDIT_FAILED, reason="exception")
            raise
        if sp.status == "OK":
            for committed in sp.nodes_committed:
                sp.deviations.extend(_read_work_node_deviations(task_dir, committed))
        report.phases.append(sp)
        if sp.status != "OK":
            report.status = "FAIL_SIMPLE_BASELINE"
            return report

    # Regenerate dashboard so subsequent SOTA workers see the simple baseline.
    metric_names = dashboard.read_metric_names(task_dir)
    dashboard.regenerate(task_dir, metric_names=metric_names)

    # Sub-phase 4: SOTA baseline ports (loop in budget)
    sota_attempts = 0
    while True:
        elapsed = time.monotonic() - t_start
        remaining = total_budget_sec - elapsed
        # Guarantee at least one attempt even if budget is short.
        if sota_attempts >= 1 and remaining <= 0:
            log.info("bootstrap: SOTA budget exhausted (elapsed=%.0fs)", elapsed)
            break
        # Stop if we already have enough ports — but always run at least sota_min.
        existing_ports = _existing_port_count(task_dir)
        if existing_ports >= sota_min and remaining <= 0:
            break
        # Soft cap: don't spawn another port if remaining is < worker_timeout_sec
        # AND we already have ≥ sota_min — assume it can't finish.
        if existing_ports >= sota_min and remaining < worker_timeout_sec:
            log.info(
                "bootstrap: stopping SOTA loop, remaining=%.0fs < worker_timeout=%.0fs "
                "and have %d ≥ %d ports",
                remaining, worker_timeout_sec, existing_ports, sota_min,
            )
            break

        n, rid = _next_assigned_n(task_dir)
        log.info(
            "bootstrap SOTA port attempt #%d at N=%d (elapsed=%.0fs, "
            "remaining=%.0fs)", sota_attempts + 1, n, elapsed, remaining,
        )
        try:
            prompts = _build_prompts(
                "baseline_port",
                SPEC_MD=spec_text,
                ASSIGNED_N=str(n),
                PAPER_POOL=_format_paper_pool(task_dir),
                EXISTING_BASELINE_PORTS=_format_existing_baseline_ports(task_dir),
                REMAINING_BUDGET_SECONDS=str(int(max(remaining, 0))),
            )
            sp = _run_subphase(
                task_dir,
                name=f"baseline_port_{sota_attempts + 1}",
                prompts=prompts,
                audit_fn=lambda td: _audit_sota_baselines(
                    td, min_count=existing_ports + 1
                ),
                max_retries=max_retries,
                log_path=log_dir / f"04_baseline_port_{sota_attempts + 1:02d}.md",
                model=model,
                worker_timeout_sec=worker_timeout_sec,
                reviewer_timeout_sec=reviewer_timeout_sec,
            enable_reviewer_self_critique=enable_reviewer_self_critique,
            )
            close_reservation(
                task_dir, rid,
                status=CLOSE_COMMITTED if sp.status == "OK" else CLOSE_AUDIT_FAILED,
            )
        except Exception:
            close_reservation(task_dir, rid, status=CLOSE_AUDIT_FAILED, reason="exception")
            log.exception("bootstrap SOTA port crashed")
            sp = SubPhaseReport(name=f"baseline_port_{sota_attempts + 1}", status="FAIL_REVIEW")
        if sp.status == "OK":
            for committed in sp.nodes_committed:
                sp.deviations.extend(_read_work_node_deviations(task_dir, committed))
        report.phases.append(sp)
        sota_attempts += 1
        # Regenerate dashboard each round so the next worker sees prior ports.
        dashboard.regenerate(task_dir, metric_names=metric_names)

        # If we've hit sota_min, declare bootstrap successful and break only
        # when no time remains. If we've never succeeded once and just failed,
        # try again until max_retries-style cap.
        if sp.status == "OK" and existing_ports + 1 >= sota_min and remaining <= 0:
            break
        # Cap to avoid infinite loop if every port keeps failing.
        if sota_attempts >= 8:
            log.warning("bootstrap: SOTA loop hit attempt cap (8) — breaking")
            break

    if _existing_port_count(task_dir) < sota_min:
        report.status = "FAIL_SOTA_BASELINES"
        return report

    return report


def _existing_port_count(task_dir: Path) -> int:
    return sum(
        1 for r in scan_nodes(task_dir)
        if r.node_type == NODE_TYPE_WORK
        and r.meta.get("provenance") == PROVENANCE_PUBLISHED_PORT
    )
