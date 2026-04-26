"""Curate a human-readable review of a research-graph.

After hundreds of nodes the graph is too large to read end-to-end.
This module produces a ranked, categorised pick list focusing the
human reader on the nodes most likely to be informative.

Pure analysis — no LLM calls, no task-specific assumptions. Every
heuristic reads from spec.md frontmatter (for metric directions) or
node `meta.json` (for parents, techniques, provenance) which are
both framework-required structures, not domain-specific.

Public API:

    compute_review(task_dir, *, top_per_category=5) -> ReviewReport
    render_review_md(report)                        -> str

Each Pick belongs to exactly one category (assigned by priority when
a node qualifies for several). Categories cover the orthogonal axes a
human reviewer typically wants to check after a long autor run:

  - pareto:        non-dominated points on the declared metric axes
  - near_baseline: closest non-baseline approach to the published
                   baseline envelope (i.e. closest-to-SOTA)
  - novelty:       first appearance of a method-family (lowest tag-set
                   overlap with all earlier nodes)
  - outlier:       z-score blow-up on some metric vs technique-cluster
                   peers (over- or under-performance worth explaining)
  - lineage_hub:   ancestors of many descendants (informationally
                   fertile; their idea propagated)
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

# Priority for de-duplication when a node qualifies for multiple
# categories (highest priority wins).
_CATEGORY_PRIORITY = [
    CATEGORY_PARETO,
    CATEGORY_NEAR_BASELINE,
    CATEGORY_NOVELTY,
    CATEGORY_OUTLIER,
    CATEGORY_LINEAGE_HUB,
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


def compute_review(
    task_dir: Path | str,
    *,
    top_per_category: int = 5,
) -> ReviewReport:
    """Compute the full review for a task directory."""
    task_dir = Path(task_dir).resolve()
    records = scan_nodes(task_dir)
    work = [r for r in records if r.node_type == NODE_TYPE_WORK]
    papers = [r for r in records if r.node_type == NODE_TYPE_PAPER]
    metric_names = dashboard.read_metric_names(task_dir)
    metric_directions = dashboard.read_metric_directions(task_dir)
    closes = _close_status_counts(task_dir)

    # Compute candidates per category
    raw_picks: dict[str, list[Pick]] = {
        CATEGORY_PARETO: compute_pareto_picks(work, metric_directions, top=top_per_category + 2),
        CATEGORY_NEAR_BASELINE: compute_near_baseline_picks(work, metric_directions, top=top_per_category),
        CATEGORY_NOVELTY: compute_novelty_picks(work, top=top_per_category),
        CATEGORY_OUTLIER: compute_outlier_picks(work, metric_directions, top=top_per_category),
        CATEGORY_LINEAGE_HUB: compute_lineage_hub_picks(records, top=top_per_category),
    }

    # Dedup: assign each node to its highest-priority category.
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
        total_works=len(work),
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
    CATEGORY_PARETO:        ("🏆 Pareto champions",        "non-dominated points on the declared metric axes"),
    CATEGORY_NEAR_BASELINE: ("🎯 Near-baseline approaches", "closest non-baseline candidates to the published baseline envelope"),
    CATEGORY_NOVELTY:       ("💡 Method novelty",          "first nodes introducing a technique combination"),
    CATEGORY_OUTLIER:       ("🔍 Statistical outliers",    "z-score blow-ups within their technique cluster"),
    CATEGORY_LINEAGE_HUB:   ("🌐 Lineage hubs",            "ancestors with many descendants — their idea propagated"),
}


def _fmt_metrics(metrics: dict[str, float], names: list[str] | None) -> str:
    if not metrics:
        return "(no metrics)"
    keys = names if names else list(metrics.keys())
    parts: list[str] = []
    for k in keys:
        v = metrics.get(k)
        if isinstance(v, float):
            if abs(v) >= 1000 or (v != 0 and abs(v) < 0.001):
                parts.append(f"{k}={v:.3e}")
            else:
                parts.append(f"{k}={v:.4g}")
        elif v is not None:
            parts.append(f"{k}={v}")
        else:
            parts.append(f"{k}=?")
    return ", ".join(parts)


def render_review_md(report: ReviewReport) -> str:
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
        lines.append(
            f"**Metrics**: {', '.join(f'{n} ({d})' for n, d in report.metric_directions.items() or [(n, '?') for n in report.metric_names])}"
        )
    lines.append("")
    total_picks = sum(len(v) for v in report.picks_by_category.values())
    lines.append(f"**Total picks**: {total_picks}")
    lines.append("")

    for cat in _CATEGORY_PRIORITY:
        picks = report.picks_by_category.get(cat, [])
        if not picks:
            continue
        title, desc = _CATEGORY_HEADERS[cat]
        lines.append(f"## {title} ({len(picks)} picks)")
        lines.append("")
        lines.append(f"_{desc}_")
        lines.append("")
        for p in picks:
            lines.append(f"### `{p.node_id}`")
            if p.provenance:
                lines.append(f"- provenance: `{p.provenance}`")
            lines.append(f"- direction: {p.direction}")
            if p.techniques:
                lines.append(f"- techniques: {', '.join(p.techniques)}")
            if p.metrics:
                lines.append(f"- metrics: {_fmt_metrics(p.metrics, report.metric_names)}")
            lines.append(f"- **why look at this**: {p.rationale}")
            lines.append("")

    if total_picks == 0:
        lines.append("_(no picks — graph too small or no metrics declared)_")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("To inspect a node:")
    lines.append("")
    lines.append("```bash")
    lines.append("# full report")
    lines.append("cat tasks/<task>/nodes/<node_id>/report.md")
    lines.append("# just the takeaways section")
    lines.append("awk '/^## Takeaways/,0' tasks/<task>/nodes/<node_id>/report.md")
    lines.append("# the design notes")
    lines.append("cat tasks/<task>/nodes/<node_id>/notes.md")
    lines.append("```")
    return "\n".join(lines)
