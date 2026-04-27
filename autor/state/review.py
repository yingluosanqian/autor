"""Curate a human-readable review of a research-graph.

After hundreds of nodes the graph is too large to read end-to-end.
This module produces a ranked, categorised **pick index** — every pick
is just a node_id + path + 1-line rationale + key metrics. The human
reader then opens `nodes/<id>/` directly with `cat` / `Read` / their
editor; no full report content is inlined into the review markdown.

Pure analysis — no LLM calls, no task-specific assumptions. Every
heuristic reads from spec.md frontmatter (for metric directions) or
node `meta.json` (for parents, techniques, provenance, hypothesis,
prediction, outcome) which are framework-required structures.

Public API:

    compute_review(task_dir, *, top_per_category=5) -> ReviewReport
    render_review_md(report)                        -> str

Each Pick belongs to exactly one main category (assigned by priority
when a node qualifies for several). Two informational sidebars
(`informative_refutations`, `audit_failed_recovery`) sit alongside
the main categories and may overlap with them.

Main categories (deduped against each other):

  - pareto:        non-dominated points on the declared metric axes
  - near_baseline: closest non-baseline approach to the published
                   baseline envelope (i.e. closest-to-SOTA)
  - novelty:       first appearance of a method-family (lowest tag-set
                   overlap with all earlier nodes)
  - outlier:       z-score blow-up on some metric vs technique-cluster
                   peers (over- or under-performance worth explaining)
  - lineage_hub:   ancestors of many descendants (informationally
                   fertile; their idea propagated)

Informational sidebars (independent — node may also appear in main):

  - informative_refutations:
        outcome=refuted nodes whose `hypothesis` was concrete enough
        to be falsifiable; surfaces "we tried X with claim Y, X did
        not deliver Y" as first-class research output
  - audit_failed_recovery:
        nodes whose reservation closed as audit_failed but whose
        report.md / report_metrics.json are still on disk; flagged
        as "unverified, may still be informative"
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from autor.state import dashboard
from autor.state.graph import (
    NODE_TYPE_PAPER,
    NODE_TYPE_WORK,
    NodeRecord,
    pareto_frontier,
    scan_nodes,
)
from autor.state.reservation import (
    CLOSE_AUDIT_FAILED,
    CLOSE_BAILED,
    CLOSE_COMMITTED,
    CLOSE_CRASHED,
    read_events,
    reconstruct,
)

# ----------------------------- types -------------------------------------

CATEGORY_PARETO = "pareto"
CATEGORY_NEAR_BASELINE = "near_baseline"
CATEGORY_NOVELTY = "novelty"
CATEGORY_OUTLIER = "outlier"
CATEGORY_LINEAGE_HUB = "lineage_hub"

# Sidebars — independently surfaced, may overlap with main categories.
CATEGORY_INFORMATIVE_REFUTATIONS = "informative_refutations"
CATEGORY_AUDIT_FAILED_RECOVERY = "audit_failed_recovery"

# Priority for de-duplication of MAIN categories when a node qualifies
# for several (highest priority wins). Sidebars are not deduped.
_CATEGORY_PRIORITY = [
    CATEGORY_PARETO,
    CATEGORY_NEAR_BASELINE,
    CATEGORY_NOVELTY,
    CATEGORY_OUTLIER,
    CATEGORY_LINEAGE_HUB,
]

_SIDEBAR_CATEGORIES = [
    CATEGORY_INFORMATIVE_REFUTATIONS,
    CATEGORY_AUDIT_FAILED_RECOVERY,
]


@dataclass
class Pick:
    node_id: str
    category: str
    score: float                  # within-category sort key (higher = better)
    rationale: str                # one-line explanation
    direction: str                # from meta.direction
    techniques: list[str]         # from meta.techniques
    metrics: dict[str, float]     # from report_metrics.json (work nodes)
    provenance: str | None        # from meta.provenance
    node_type: str                # "work" | "paper"
    path: str = ""                # nodes/<id>/ — where to open for full content


@dataclass
class ReviewReport:
    task_name: str
    generated_at: str
    total_papers: int
    total_works: int
    committed: int
    audit_failed: int
    crashed: int
    bailed: int
    metric_names: list[str]
    metric_directions: dict[str, str]
    picks_by_category: dict[str, list[Pick]] = field(default_factory=dict)

    @property
    def all_picks(self) -> list[Pick]:
        return [p for picks in self.picks_by_category.values() for p in picks]


# ----------------------------- helpers -----------------------------------


def _parent_ids(rec: NodeRecord) -> list[str]:
    out: list[str] = []
    for p in rec.meta.get("parents", []) or []:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict) and "node_id" in p:
            out.append(str(p["node_id"]))
    return out


def _technique_set(rec: NodeRecord) -> set[str]:
    return set(rec.meta.get("techniques", []) or [])


def _is_baseline(rec: NodeRecord) -> bool:
    return rec.meta.get("provenance") in (
        "simple_baseline",
        "published_baseline_port",
    )


def _node_to_pick(rec: NodeRecord, category: str, score: float, rationale: str) -> Pick:
    return Pick(
        node_id=rec.node_id,
        category=category,
        score=score,
        rationale=rationale,
        direction=str(rec.meta.get("direction", "?")),
        techniques=list(rec.meta.get("techniques", []) or []),
        metrics=dict(rec.metrics or {}),
        provenance=rec.meta.get("provenance"),
        node_type=rec.node_type,
        path=f"nodes/{rec.node_id}/",
    )


def _normalize(values: list[float], direction: str) -> list[float]:
    """Map values to [0, 1] where 0 = best. Direction-aware."""
    if not values:
        return []
    lo, hi = min(values), max(values)
    if hi == lo:
        return [0.0] * len(values)
    if direction == "lower":
        return [(v - lo) / (hi - lo) for v in values]
    else:  # "higher" → flip so 0 means best
        return [1 - (v - lo) / (hi - lo) for v in values]


def _euclid(a: list[float], b: list[float]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


# ----------------------------- scoring -----------------------------------


def compute_pareto_picks(
    work: list[NodeRecord],
    metric_directions: dict[str, str],
    *,
    top: int = 7,
) -> list[Pick]:
    """Pareto-frontier picks. Scored by distance to the (unreachable)
    ideal point in normalised metric space — closer = more dominant
    on all axes simultaneously."""
    frontier = pareto_frontier(work, metric_directions)
    if not frontier or not metric_directions:
        return [
            _node_to_pick(r, CATEGORY_PARETO, 0.0, "on the Pareto frontier")
            for r in frontier[:top]
        ]
    # Distance to ideal: for each metric, distance from its best value.
    picks: list[Pick] = []
    metric_keys = list(metric_directions.keys())
    # Compute normalised distance to (0,...,0) (best on every axis after norm)
    matrix: list[tuple[NodeRecord, list[float]]] = []
    for k in metric_keys:
        direction = metric_directions[k]
        vals = [r.metrics.get(k) if r.metrics else None for r in frontier]
        # If any is missing, that node has unknown distance — skip it
    for r in frontier:
        if r.metrics is None:
            continue
        ok = True
        coords: list[float] = []
        for k in metric_keys:
            v = r.metrics.get(k)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                ok = False
                break
            coords.append(float(v))
        if ok:
            matrix.append((r, coords))
    if not matrix:
        return []
    # Per-metric normalisation across the frontier
    by_metric: list[list[float]] = []
    for i, k in enumerate(metric_keys):
        col = [coords[i] for _, coords in matrix]
        by_metric.append(_normalize(col, metric_directions[k]))
    # Distance to origin (best corner)
    for idx, (r, _) in enumerate(matrix):
        norm = [by_metric[i][idx] for i in range(len(metric_keys))]
        d = _euclid(norm, [0.0] * len(metric_keys))
        picks.append(_node_to_pick(
            r, CATEGORY_PARETO, score=-d,  # smaller d = higher score
            rationale=f"Pareto-frontier point; distance-to-ideal {d:.3f}",
        ))
    picks.sort(key=lambda p: -p.score)  # closest to ideal first
    return picks[:top]


def compute_near_baseline_picks(
    work: list[NodeRecord],
    metric_directions: dict[str, str],
    *,
    top: int = 3,
) -> list[Pick]:
    """Non-baseline work nodes closest to the baseline envelope in
    normalised metric space. If no baselines exist, returns empty."""
    if not metric_directions:
        return []
    baselines = [r for r in work if _is_baseline(r)]
    candidates = [r for r in work if not _is_baseline(r)]
    if not baselines or not candidates:
        return []

    metric_keys = list(metric_directions.keys())

    def _coords(r: NodeRecord) -> list[float] | None:
        if r.metrics is None:
            return None
        out = []
        for k in metric_keys:
            v = r.metrics.get(k)
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                return None
            out.append(float(v))
        return out

    base_coords = [c for r in baselines if (c := _coords(r)) is not None]
    if not base_coords:
        return []

    cand_pairs: list[tuple[NodeRecord, list[float]]] = []
    for r in candidates:
        c = _coords(r)
        if c is not None:
            cand_pairs.append((r, c))
    if not cand_pairs:
        return []

    # Normalise across union of baseline + candidate coordinates per metric.
    all_coords = base_coords + [c for _, c in cand_pairs]
    norm_cols: list[list[float]] = []
    for i, k in enumerate(metric_keys):
        col = [c[i] for c in all_coords]
        norm_cols.append(_normalize(col, metric_directions[k]))
    n_base = len(base_coords)
    norm_base = [
        [norm_cols[i][j] for i in range(len(metric_keys))]
        for j in range(n_base)
    ]
    norm_cand = [
        [norm_cols[i][n_base + j] for i in range(len(metric_keys))]
        for j in range(len(cand_pairs))
    ]

    picks: list[Pick] = []
    for j, (r, _) in enumerate(cand_pairs):
        # Distance to closest baseline point
        d = min(_euclid(norm_cand[j], b) for b in norm_base)
        picks.append(_node_to_pick(
            r, CATEGORY_NEAR_BASELINE, score=-d,
            rationale=f"Closest non-baseline approach to the baseline envelope (Δ={d:.3f})",
        ))
    picks.sort(key=lambda p: -p.score)
    return picks[:top]


def compute_novelty_picks(
    work: list[NodeRecord],
    *,
    top: int = 4,
    min_techniques: int = 1,
) -> list[Pick]:
    """First-of-family picks — for each node, compute max Jaccard
    similarity against ALL earlier work nodes' technique sets. Lowest
    max-similarity = most novel. Nodes with empty techniques are
    skipped."""
    sorted_work = sorted(work, key=lambda r: r.version_index)
    seen_sets: list[set[str]] = []
    novelty: list[tuple[NodeRecord, float]] = []
    for r in sorted_work:
        techs = _technique_set(r)
        if len(techs) < min_techniques:
            seen_sets.append(techs)
            continue
        if not seen_sets:
            novelty.append((r, 1.0))  # very first — fully novel
            seen_sets.append(techs)
            continue
        max_sim = 0.0
        for prior in seen_sets:
            if not prior or not techs:
                continue
            inter = len(techs & prior)
            union = len(techs | prior)
            sim = inter / union if union else 0.0
            max_sim = max(max_sim, sim)
        novelty.append((r, 1.0 - max_sim))
        seen_sets.append(techs)
    novelty.sort(key=lambda x: -x[1])
    picks: list[Pick] = []
    for r, score in novelty[:top]:
        if score < 0.4:
            # Not novel enough — every node has substantial overlap
            continue
        picks.append(_node_to_pick(
            r, CATEGORY_NOVELTY, score=score,
            rationale=(
                "First node introducing this technique mix"
                if score >= 0.95
                else f"Largely-fresh technique mix (novelty {score:.2f})"
            ),
        ))
    return picks


def compute_outlier_picks(
    work: list[NodeRecord],
    metric_directions: dict[str, str],
    *,
    top: int = 4,
    z_threshold: float = 2.0,
) -> list[Pick]:
    """Statistical outliers — for each node within its technique-tag
    cluster (≥2 nodes share an overlapping tag), compute z-score per
    metric. Pick nodes whose abs-z exceeds threshold on any metric.
    Reports both directions ("surprisingly good" and "surprisingly bad")."""
    if not metric_directions:
        return []
    # Build clusters keyed by primary technique (first in techniques list).
    clusters: dict[str, list[NodeRecord]] = {}
    for r in work:
        techs = list(_technique_set(r))
        if not techs:
            continue
        key = sorted(techs)[0]  # deterministic: alphabetically first tag
        clusters.setdefault(key, []).append(r)

    picks_with_score: list[tuple[Pick, float]] = []
    for key, members in clusters.items():
        if len(members) < 3:
            continue  # too few to compute meaningful z
        for k in metric_directions:
            vals = [
                m.metrics.get(k) for m in members
                if m.metrics and isinstance(m.metrics.get(k), (int, float))
                and not isinstance(m.metrics.get(k), bool)
            ]
            if len(vals) < 3:
                continue
            mu = sum(vals) / len(vals)
            var = sum((v - mu) ** 2 for v in vals) / len(vals)
            sd = math.sqrt(var)
            if sd == 0:
                continue
            for m in members:
                v = m.metrics.get(k) if m.metrics else None
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    continue
                z = (v - mu) / sd
                if abs(z) >= z_threshold:
                    direction = metric_directions[k]
                    surprising = (
                        "surprisingly good" if (
                            (direction == "lower" and z < 0)
                            or (direction == "higher" and z > 0)
                        )
                        else "surprisingly weak"
                    )
                    rat = (
                        f"In '{key}' cluster (n={len(members)}), "
                        f"{surprising} on {k}: z={z:+.1f} "
                        f"(value {v:g} vs cluster mean {mu:g})"
                    )
                    picks_with_score.append(
                        (_node_to_pick(m, CATEGORY_OUTLIER, score=abs(z), rationale=rat),
                         abs(z))
                    )

    # Dedup: same node appearing in multiple metrics — keep highest |z|
    by_node: dict[str, tuple[Pick, float]] = {}
    for pick, z in picks_with_score:
        prev = by_node.get(pick.node_id)
        if prev is None or z > prev[1]:
            by_node[pick.node_id] = (pick, z)
    picks = [p for p, _ in by_node.values()]
    picks.sort(key=lambda p: -p.score)
    return picks[:top]


def compute_lineage_hub_picks(
    records: list[NodeRecord],
    *,
    top: int = 3,
    min_descendants: int = 3,
) -> list[Pick]:
    """Nodes whose ID appears as a parent in ≥ min_descendants later nodes."""
    descendants: dict[str, int] = {}
    for r in records:
        for pid in _parent_ids(r):
            descendants[pid] = descendants.get(pid, 0) + 1
    by_id = {r.node_id: r for r in records}
    candidates = [
        (rid, n) for rid, n in descendants.items()
        if n >= min_descendants and rid in by_id
    ]
    candidates.sort(key=lambda x: -x[1])
    return [
        _node_to_pick(
            by_id[rid], CATEGORY_LINEAGE_HUB, score=float(n),
            rationale=f"Cited as parent by {n} descendant nodes — informationally fertile",
        )
        for rid, n in candidates[:top]
    ]


def _is_concrete_hypothesis(text: str | None) -> bool:
    """True if the hypothesis string looks falsifiable, not a placeholder.

    Concrete = non-empty, > 30 chars, and not flagged exploratory.
    Heuristic — the framework intentionally allows
    `"hypothesis": "exploratory — no specific claim"` as an escape
    hatch, so we exclude those plus a few similar templated phrases.
    """
    if not text:
        return False
    s = str(text).strip().lower()
    if len(s) < 30:
        return False
    placeholders = (
        "exploratory",
        "no specific claim",
        "no concrete claim",
        "tbd",
        "to be determined",
    )
    return not any(p in s for p in placeholders)


def compute_informative_refutations(
    work: list[NodeRecord],
    *,
    top: int = 3,
) -> list[Pick]:
    """Nodes whose `outcome` is `refuted` AND whose `hypothesis` was
    concrete enough to be falsifiable.

    A refuted-but-vague node ("we tried X, it didn't work") tells the
    next worker very little. A refuted-and-concrete node ("we
    predicted X would deliver Y; X delivered Z, missing by 2×") is a
    real research output — it rules out a specific mechanism in this
    regime and frees later rounds to attack a different angle.

    We surface the latter as a first-class category. Score is rough:
    longer prediction text + non-empty parents acts as a proxy for
    "the worker actually thought about this".
    """
    picks: list[Pick] = []
    for r in work:
        outcome = r.meta.get("outcome")
        if not isinstance(outcome, str) or not outcome.lower().startswith("refuted"):
            continue
        hyp = r.meta.get("hypothesis")
        if not _is_concrete_hypothesis(hyp):
            continue
        prediction = r.meta.get("prediction") or ""
        # Score: longer prediction = more falsifiable, parent count adds context.
        score = float(len(str(prediction))) + 5.0 * len(_parent_ids(r))
        # Build a 1-line rationale that the human can read in the index.
        hyp_short = str(hyp).strip().splitlines()[0]
        if len(hyp_short) > 120:
            hyp_short = hyp_short[:117] + "…"
        picks.append(_node_to_pick(
            r, CATEGORY_INFORMATIVE_REFUTATIONS, score=score,
            rationale=f"Refuted falsifiable claim — {hyp_short}",
        ))
    picks.sort(key=lambda p: -p.score)
    return picks[:top]


def compute_audit_failed_recovery(
    task_dir: Path,
    *,
    top: int = 3,
) -> list[Pick]:
    """Nodes whose reservation closed as audit_failed but whose on-disk
    content is non-empty enough to still be informative.

    These nodes are explicitly NOT trusted — the framework rejected
    them for some reason (extra metric keys, missing required fields,
    inconsistent results table, …). But many such rejections come with
    real implementation work and real measured numbers, just packaged
    in a way the audit refused. Surfacing them lets a human decide
    whether to recover the idea by hand without scraping the disk.

    Returns at most `top` picks, sorted by report.md size (proxy for
    "actually wrote something") then by version_index (recent first).
    """
    status_by_n = _reservation_status_by_n(task_dir)
    if not status_by_n:
        return []
    candidates: list[tuple[NodeRecord, int]] = []
    for r in scan_nodes(task_dir):
        if r.node_type != NODE_TYPE_WORK:
            continue
        if status_by_n.get(r.version_index) != CLOSE_AUDIT_FAILED:
            continue
        node_dir = task_dir / "nodes" / r.node_id
        report_path = node_dir / "report.md"
        metrics_path = node_dir / "report_metrics.json"
        if not report_path.is_file():
            continue
        try:
            size = report_path.stat().st_size
        except OSError:
            continue
        if size < 200:  # too short to carry useful information
            continue
        # Soft signal: report_metrics.json present (even if rejected) is
        # better than nothing.
        bonus = 100 if metrics_path.is_file() else 0
        candidates.append((r, size + bonus))
    candidates.sort(key=lambda x: (-x[1], -x[0].version_index))
    picks: list[Pick] = []
    for r, weight in candidates[:top]:
        picks.append(_node_to_pick(
            r, CATEGORY_AUDIT_FAILED_RECOVERY, score=float(weight),
            rationale=(
                "Audit-rejected but report.md/report_metrics.json present — "
                "numbers are UNVERIFIED; open the node to decide whether "
                "the underlying idea is worth recovering"
            ),
        ))
    return picks


# ----------------------------- aggregate ----------------------------------


def _close_status_counts(task_dir: Path) -> dict[str, int]:
    out: dict[str, int] = {
        CLOSE_COMMITTED: 0,
        CLOSE_AUDIT_FAILED: 0,
        CLOSE_BAILED: 0,
        CLOSE_CRASHED: 0,
    }
    for r in reconstruct(read_events(task_dir)).values():
        if r.status:
            out[r.status] = out.get(r.status, 0) + 1
    return out


def _reservation_status_by_n(task_dir: Path) -> dict[int, str]:
    """Map version_index → close status. Used to filter audit_failed
    nodes out of main rankings (their numbers may be unverified) and
    to surface them in the recovery sidebar."""
    out: dict[int, str] = {}
    for r in reconstruct(read_events(task_dir)).values():
        if r.status is not None and r.reserved_n >= 0:
            out[r.reserved_n] = r.status
    return out


def compute_review(
    task_dir: Path | str,
    *,
    top_per_category: int = 5,
) -> ReviewReport:
    """Compute the full review for a task directory.

    Audit-failed nodes are excluded from the **main** ranked
    categories (their numbers may be unverified) but are surfaced as a
    sidebar via `compute_audit_failed_recovery` if any have non-trivial
    content. Refuted-with-concrete-hypothesis nodes are surfaced as a
    second sidebar via `compute_informative_refutations` regardless of
    whether they also appear in the main rankings.
    """
    task_dir = Path(task_dir).resolve()
    records = scan_nodes(task_dir)
    metric_names = dashboard.read_metric_names(task_dir)
    metric_directions = dashboard.read_metric_directions(task_dir)
    closes = _close_status_counts(task_dir)
    status_by_n = _reservation_status_by_n(task_dir)

    # For main rankings: only consider committed nodes — audit_failed
    # numbers might be unverified or fabricated, so polluting the
    # Pareto frontier with them would mislead the reviewer.
    def _is_committed(r: NodeRecord) -> bool:
        st = status_by_n.get(r.version_index)
        # If we have no status info (legacy task or partial log),
        # default to including the node — better than silently dropping.
        return st is None or st == CLOSE_COMMITTED

    committed_records = [r for r in records if _is_committed(r)]
    committed_work = [r for r in committed_records if r.node_type == NODE_TYPE_WORK]
    papers = [r for r in records if r.node_type == NODE_TYPE_PAPER]

    # Main categories — operate on committed nodes only.
    raw_picks: dict[str, list[Pick]] = {
        CATEGORY_PARETO: compute_pareto_picks(committed_work, metric_directions, top=top_per_category + 2),
        CATEGORY_NEAR_BASELINE: compute_near_baseline_picks(committed_work, metric_directions, top=top_per_category),
        CATEGORY_NOVELTY: compute_novelty_picks(committed_work, top=top_per_category),
        CATEGORY_OUTLIER: compute_outlier_picks(committed_work, metric_directions, top=top_per_category),
        CATEGORY_LINEAGE_HUB: compute_lineage_hub_picks(committed_records, top=top_per_category),
    }

    # Dedup: assign each node to its highest-priority MAIN category.
    seen: set[str] = set()
    final: dict[str, list[Pick]] = {c: [] for c in _CATEGORY_PRIORITY}
    for cat in _CATEGORY_PRIORITY:
        for p in raw_picks.get(cat, []):
            if p.node_id in seen:
                continue
            final[cat].append(p)
            seen.add(p.node_id)
            if len(final[cat]) >= top_per_category:
                break

    # Sidebars — independent, may overlap with main categories above.
    final[CATEGORY_INFORMATIVE_REFUTATIONS] = compute_informative_refutations(
        committed_work, top=top_per_category
    )
    final[CATEGORY_AUDIT_FAILED_RECOVERY] = compute_audit_failed_recovery(
        task_dir, top=top_per_category
    )

    # Read task name from spec.md frontmatter if available
    task_name = task_dir.name
    spec = task_dir / "spec.md"
    if spec.is_file():
        text = spec.read_text(errors="replace")
        if text.startswith("---"):
            end = text.find("\n---", 3)
            if end != -1:
                for line in text[3:end].splitlines():
                    if line.strip().startswith("task:"):
                        task_name = line.split(":", 1)[1].strip()
                        break

    return ReviewReport(
        task_name=task_name,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        total_papers=len(papers),
        total_works=sum(1 for r in records if r.node_type == NODE_TYPE_WORK),
        committed=closes.get(CLOSE_COMMITTED, 0),
        audit_failed=closes.get(CLOSE_AUDIT_FAILED, 0),
        crashed=closes.get(CLOSE_CRASHED, 0),
        bailed=closes.get(CLOSE_BAILED, 0),
        metric_names=metric_names,
        metric_directions=metric_directions,
        picks_by_category=final,
    )


# ----------------------------- render -------------------------------------


_CATEGORY_HEADERS = {
    CATEGORY_PARETO:        ("Pareto champions",         "non-dominated points on the declared metric axes"),
    CATEGORY_NEAR_BASELINE: ("Near-baseline approaches", "closest non-baseline candidates to the published baseline envelope"),
    CATEGORY_NOVELTY:       ("Method novelty",           "first nodes introducing a technique combination"),
    CATEGORY_OUTLIER:       ("Statistical outliers",     "z-score blow-ups within their technique cluster"),
    CATEGORY_LINEAGE_HUB:   ("Lineage hubs",             "ancestors with many descendants — their idea propagated"),
    CATEGORY_INFORMATIVE_REFUTATIONS: ("Informative refutations",
        "outcome=refuted nodes whose hypothesis was concrete enough to be falsifiable — "
        "negative results that genuinely rule out a mechanism"),
    CATEGORY_AUDIT_FAILED_RECOVERY: ("Audit-failed but informative",
        "nodes the framework rejected at audit but whose report.md/metrics are on disk; "
        "numbers are UNVERIFIED — open the node to decide if the idea is recoverable"),
}

_RENDER_ORDER = _CATEGORY_PRIORITY + _SIDEBAR_CATEGORIES


def render_review_md(report: ReviewReport) -> str:
    """Render the review as a path-only markdown index.

    The output is meant to be **scannable**, not self-contained. Each
    pick row is one line: `node_id | path | key metrics | rationale`.
    Full content lives at the path; the reader opens it directly.

    Sections are emitted in priority order. Sidebars
    (`informative_refutations`, `audit_failed_recovery`) appear after
    the main categories and are clearly labelled.
    """
    lines: list[str] = []
    lines.append(f"# Review picks — {report.task_name}")
    lines.append("")
    lines.append(f"_generated {report.generated_at}_")
    lines.append("")
    lines.append(
        f"**Graph state**: {report.total_papers} papers, {report.total_works} works "
        f"({report.committed} committed / {report.audit_failed} audit_failed / "
        f"{report.crashed} crashed / {report.bailed} bailed)"
    )
    if report.metric_names:
        if report.metric_directions:
            metrics_text = ", ".join(
                f"{n} ({report.metric_directions.get(n, '?')})"
                for n in report.metric_names
            )
        else:
            metrics_text = ", ".join(report.metric_names)
        lines.append(f"**Metrics**: {metrics_text}")
    lines.append("")
    total_picks = sum(len(v) for v in report.picks_by_category.values())
    lines.append(
        f"**Total picks**: {total_picks}. "
        f"Each row points at a node directory — open `path/report.md`, "
        f"`path/code/run.py`, or `path/notes.md` for full content."
    )
    lines.append("")

    metric_keys = report.metric_names

    for cat in _RENDER_ORDER:
        picks = report.picks_by_category.get(cat, [])
        if not picks:
            continue
        title, desc = _CATEGORY_HEADERS[cat]
        lines.append(f"## {title} ({len(picks)} picks)")
        lines.append("")
        lines.append(f"_{desc}_")
        lines.append("")
        # Compact table: node | path | metrics | techniques | why
        header_cols = ["node_id", "path"]
        if metric_keys:
            header_cols += metric_keys
        header_cols += ["techniques", "rationale"]
        lines.append("| " + " | ".join(header_cols) + " |")
        lines.append("|" + "|".join(["---"] * len(header_cols)) + "|")
        for p in picks:
            row = [
                f"`{p.node_id}`",
                f"`{p.path}`",
            ]
            if metric_keys:
                for k in metric_keys:
                    v = p.metrics.get(k) if p.metrics else None
                    row.append(_fmt_one_metric(v))
            techs_cell = ",".join(p.techniques[:3]) if p.techniques else "-"
            if len(p.techniques) > 3:
                techs_cell += f"+{len(p.techniques) - 3}"
            row.append(techs_cell)
            row.append(_md_cell(p.rationale))
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

    if total_picks == 0:
        lines.append("_(no picks — graph too small or no metrics declared)_")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("To inspect a node, open the path shown in its row:")
    lines.append("")
    lines.append("```bash")
    lines.append("# work node — full report and measured numbers")
    lines.append("cat tasks/<task>/nodes/<node_id>/report.md")
    lines.append("cat tasks/<task>/nodes/<node_id>/report_metrics.json")
    lines.append("# paper node — abstract and key ideas")
    lines.append("cat tasks/<task>/nodes/<node_id>/abstract.md")
    lines.append("cat tasks/<task>/nodes/<node_id>/key_idea.md")
    lines.append("```")
    return "\n".join(lines)


def _fmt_one_metric(v) -> str:
    """Compact metric formatting for the review table."""
    if isinstance(v, float):
        if abs(v) >= 1000 or (v != 0 and abs(v) < 0.001):
            return f"{v:.3e}"
        return f"{v:.4g}"
    if v is None:
        return "?"
    return str(v)


def _md_cell(text: str | None) -> str:
    """Make a string safe-ish for a single markdown table cell."""
    if not text:
        return "-"
    s = str(text).replace("\n", " ").replace("|", "\\|")
    if len(s) > 140:
        s = s[:137] + "…"
    return s
