"""Graph state — scan `nodes/` on disk, render a summary for the worker.

Two node types live side-by-side under `nodes/`:

- **work node**  : `w<N>_<tag>/` with `code/`, `report.md`,
                   `report_metrics.json`, `meta.json`, `notes.md`.
- **paper node** : `p<N>_<tag>/` with `abstract.md`, `key_idea.md`,
                   `meta.json`, `notes.md`.

The integer `N` is **shared across both types** — version_index 7 may
be either a work node or a paper node, never both. This keeps the
reservation logic simple (one global counter) and makes the on-disk
ordering legible.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

NODE_TYPE_WORK = "work"
NODE_TYPE_PAPER = "paper"

# `w0_baseline`, `p3_smoothquant`, …
_NODE_ID_RE = re.compile(r"^([wp])(\d+)_[A-Za-z0-9_]+$")
_STAGING_RE = re.compile(r"^\.([wp])(\d+)_[A-Za-z0-9_]+\.tmp$")


@dataclass
class NodeRecord:
    node_id: str
    node_type: str            # "work" | "paper"
    version_index: int
    meta: dict
    metrics: dict | None = None    # for work nodes: parsed report_metrics.json
    notes_excerpt: str = ""        # first ~400 chars of notes.md if present


def parse_node_id(node_id: str) -> tuple[str, int] | None:
    """Return (`"work"` | `"paper"`, version_index) or None."""
    m = _NODE_ID_RE.match(node_id)
    if not m:
        return None
    prefix, idx = m.group(1), int(m.group(2))
    return (NODE_TYPE_WORK if prefix == "w" else NODE_TYPE_PAPER), idx


def node_id_prefix(node_type: str) -> str:
    if node_type == NODE_TYPE_WORK:
        return "w"
    if node_type == NODE_TYPE_PAPER:
        return "p"
    raise ValueError(f"unknown node_type: {node_type!r}")


def scan_nodes(task_dir: Path | str) -> list[NodeRecord]:
    """Return every committed node, ordered by version_index."""
    task_dir = Path(task_dir).resolve()
    nodes_dir = task_dir / "nodes"
    if not nodes_dir.is_dir():
        return []

    records: list[NodeRecord] = []
    for child in sorted(nodes_dir.iterdir()):
        if not child.is_dir():
            continue
        if child.name.startswith("."):
            continue
        parsed = parse_node_id(child.name)
        if parsed is None:
            continue
        node_type, idx = parsed
        meta_path = child / "meta.json"
        if not meta_path.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text())
        except json.JSONDecodeError:
            continue

        metrics = None
        if node_type == NODE_TYPE_WORK:
            mpath = child / "report_metrics.json"
            if mpath.is_file():
                try:
                    metrics = json.loads(mpath.read_text())
                except json.JSONDecodeError:
                    metrics = None

        notes_excerpt = ""
        npath = child / "notes.md"
        if npath.is_file():
            try:
                notes_excerpt = npath.read_text(errors="replace")[:400]
            except OSError:
                notes_excerpt = ""

        records.append(
            NodeRecord(
                node_id=child.name,
                node_type=node_type,
                version_index=idx,
                meta=meta,
                metrics=metrics,
                notes_excerpt=notes_excerpt,
            )
        )
    records.sort(key=lambda r: r.version_index)
    return records


def next_version_index(records: list[NodeRecord]) -> int:
    return max((r.version_index for r in records), default=-1) + 1


def split_by_type(records: list[NodeRecord]) -> tuple[list[NodeRecord], list[NodeRecord]]:
    work = [r for r in records if r.node_type == NODE_TYPE_WORK]
    papers = [r for r in records if r.node_type == NODE_TYPE_PAPER]
    return work, papers


# ----------------------------- summary rendering -------------------------


def _is_dominated(
    a: NodeRecord, b: NodeRecord, metric_directions: dict[str, str]
) -> bool:
    """True iff b dominates a — b is at-least-as-good on every metric and
    strictly better on at least one. Nodes with missing metrics on any
    declared axis are treated as not-comparable (returns False)."""
    if not a.metrics or not b.metrics:
        return False
    strictly_better_somewhere = False
    for k, direction in metric_directions.items():
        va = a.metrics.get(k)
        vb = b.metrics.get(k)
        if not isinstance(va, (int, float)) or not isinstance(vb, (int, float)):
            return False
        if direction == "lower":
            if vb > va:
                return False
            if vb < va:
                strictly_better_somewhere = True
        else:  # "higher"
            if vb < va:
                return False
            if vb > va:
                strictly_better_somewhere = True
    return strictly_better_somewhere


def pareto_frontier(
    work: list[NodeRecord],
    metric_directions: dict[str, str],
) -> list[NodeRecord]:
    """Return nodes not dominated by any other node, given metric directions.

    If `metric_directions` is empty or no node has comparable metrics,
    returns the input list unchanged (no pruning possible)."""
    if not metric_directions:
        return list(work)
    out: list[NodeRecord] = []
    for r in work:
        if any(_is_dominated(r, other, metric_directions) for other in work if other is not r):
            continue
        out.append(r)
    return out


def format_graph_summary(
    records: list[NodeRecord],
    *,
    metric_names: list[str] | None = None,
    metric_directions: dict[str, str] | None = None,
    max_work_nodes_displayed: int = 25,
    recent_keep: int = 5,
) -> str:
    """Render the current research-graph state as markdown for the worker.

    Sections:

    1. Work-node table — node_id, parents, action, direction, metrics.
       When the graph has > `max_work_nodes_displayed` work nodes, this
       table is pruned to (Pareto-frontier ∪ last `recent_keep` by
       version_index), with a one-line "N hidden" footer summarising
       the rest by techniques-tag histogram.
    2. Paper-node table — node_id, title, source, key_ideas count.
       Always shown in full (papers are cheap context).
    3. Per-node detail blocks for *displayed* work nodes + all papers.

    `metric_names` controls which columns appear; `metric_directions`
    enables Pareto pruning (without it, only the recent-N pruning
    applies). When pruning happens, the worker sees the truncation
    note explicitly so it knows part of the graph is hidden.
    """
    work, papers = split_by_type(records)

    # Decide which work nodes to display in detail.
    metric_directions = metric_directions or {}
    if len(work) <= max_work_nodes_displayed:
        displayed_work = list(work)
        hidden_work: list[NodeRecord] = []
    else:
        recent = sorted(work, key=lambda r: r.version_index)[-recent_keep:]
        frontier = pareto_frontier(work, metric_directions)
        # Union by node_id (preserve version_index order)
        keep_ids = {r.node_id for r in recent} | {r.node_id for r in frontier}
        displayed_work = [r for r in work if r.node_id in keep_ids]
        # If still too many (e.g. huge frontier), cap to most-recent of those.
        if len(displayed_work) > max_work_nodes_displayed:
            displayed_work = sorted(
                displayed_work, key=lambda r: r.version_index
            )[-max_work_nodes_displayed:]
            keep_ids = {r.node_id for r in displayed_work}
        hidden_work = [r for r in work if r.node_id not in keep_ids]

    displayed_records = displayed_work + papers

    out: list[str] = []

    out.append("# Research-graph state")
    out.append("")
    out.append(f"- work nodes: {len(work)}"
               + (f" ({len(displayed_work)} shown, {len(hidden_work)} hidden)"
                  if hidden_work else ""))
    out.append(f"- paper nodes: {len(papers)}")
    out.append("")

    out.append("## Work nodes")
    out.append("")
    if not work:
        out.append("_(none yet)_")
    else:
        cols = ["node_id", "parents", "action", "direction"]
        all_metric_keys: list[str] = []
        if metric_names:
            all_metric_keys = list(metric_names)
        else:
            seen: dict[str, None] = {}
            for r in displayed_work:
                if r.metrics:
                    for k in r.metrics.keys():
                        seen.setdefault(k, None)
            all_metric_keys = list(seen.keys())
        cols += all_metric_keys
        out.append("| " + " | ".join(cols) + " |")
        out.append("|" + "|".join(["---"] * len(cols)) + "|")
        for r in displayed_work:
            parents = ",".join(_parent_ids(r)) or "-"
            row = [
                r.node_id,
                parents,
                str(r.meta.get("action", "?")),
                _short(r.meta.get("direction"), 60),
            ]
            for k in all_metric_keys:
                v = (r.metrics or {}).get(k, "?")
                row.append(_fmt_metric(v))
            out.append("| " + " | ".join(row) + " |")
        if hidden_work:
            techs_hist: dict[str, int] = {}
            for r in hidden_work:
                for t in r.meta.get("techniques", []) or []:
                    techs_hist[t] = techs_hist.get(t, 0) + 1
            top_techs = sorted(
                techs_hist.items(), key=lambda kv: -kv[1]
            )[:10]
            tech_summary = ", ".join(f"{t}({n})" for t, n in top_techs)
            id_range = (
                f"v{min(r.version_index for r in hidden_work)}.."
                f"v{max(r.version_index for r in hidden_work)}"
            )
            out.append("")
            out.append(
                f"_+{len(hidden_work)} hidden work nodes (Pareto-dominated "
                f"or older than the last {recent_keep})_ — version range "
                f"{id_range}; top techniques: {tech_summary or '(none)'}"
            )
    out.append("")

    out.append("## Paper nodes")
    out.append("")
    if not papers:
        out.append("_(none yet)_")
    else:
        out.append("| node_id | title | source | key_ideas |")
        out.append("|---|---|---|---|")
        for r in papers:
            title = _short(r.meta.get("title"), 60)
            src = _short(r.meta.get("source") or r.meta.get("url"), 40)
            n_ideas = r.meta.get("num_key_ideas")
            if n_ideas is None:
                n_ideas = "?"
            out.append(f"| {r.node_id} | {title} | {src} | {n_ideas} |")
    out.append("")

    out.append("## Per-node detail")
    out.append("")
    for r in displayed_records:
        out.append(f"### {r.node_id}  ({r.node_type})")
        parents = _parent_ids(r)
        out.append(f"- parents: {', '.join(parents) if parents else '(none)'}")
        if r.node_type == NODE_TYPE_WORK:
            out.append(f"- action: {r.meta.get('action', '?')}")
            out.append(f"- direction: {r.meta.get('direction', '?')}")
            techs = r.meta.get("techniques") or []
            if techs:
                out.append(f"- techniques: {', '.join(techs)}")
            if r.metrics:
                m = ", ".join(f"{k}={_fmt_metric(v)}" for k, v in r.metrics.items())
                out.append(f"- metrics: {m}")
        else:
            out.append(f"- title: {r.meta.get('title', '?')}")
            out.append(f"- source: {r.meta.get('source') or r.meta.get('url') or '?'}")
            authors = r.meta.get("authors") or []
            if authors:
                out.append(f"- authors: {', '.join(authors[:5])}")
        rationale = r.meta.get("rationale")
        if rationale:
            out.append(f"- rationale: {_short(rationale, 200)}")
        if r.notes_excerpt:
            out.append("- notes excerpt:")
            out.append("  ```")
            for ln in r.notes_excerpt.splitlines()[:8]:
                out.append("  " + ln)
            out.append("  ```")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def _parent_ids(r: NodeRecord) -> list[str]:
    """parents may be `["w0_baseline"]` or `[{"node_id": ..., "relation": ...}]`."""
    raw = r.meta.get("parents") or []
    out: list[str] = []
    for p in raw:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict) and "node_id" in p:
            rel = p.get("relation")
            out.append(f"{p['node_id']}({rel})" if rel else str(p["node_id"]))
    return out


def _short(s, n: int) -> str:
    if s is None:
        return "?"
    s = str(s).replace("\n", " ").replace("|", "\\|")
    return s if len(s) <= n else s[: n - 1] + "…"


def _fmt_metric(v) -> str:
    if isinstance(v, float):
        if abs(v) >= 1000 or (v != 0 and abs(v) < 0.001):
            return f"{v:.3e}"
        return f"{v:.4g}"
    if isinstance(v, (int, str)):
        return str(v)
    if v is None:
        return "?"
    return str(v)
