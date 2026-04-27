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
    nodes_dir_relpath: str = "nodes",
    pareto_marker: str = "★",
    # Legacy kwargs accepted but ignored (kept for caller backwards-compat
    # while the prompt switches to the index-only pattern).
    max_work_nodes_displayed: int | None = None,
    recent_keep: int | None = None,
) -> str:
    """Render the current research-graph as a compact INDEX.

    Philosophy: every node in the graph appears as **one row** here.
    Full content (report.md, abstract.md, code, notes) lives on disk
    under `nodes/<id>/`; the worker / reviewer is expected to use its
    `Read` tool to fetch any file it actually wants to inspect. This
    keeps the prompt token cost flat with respect to graph size — a
    200-node graph still produces a ~6 KB index.

    Output layout:

      ## Work nodes
      table: node_id | action | outcome | techniques | parents | <metrics…> | path
      (Pareto-frontier rows are marked with `pareto_marker` in node_id col)

      ## Paper nodes
      table: node_id | title | source | path

      ## How to read
      (per-type file inventory the worker can `Read`)
    """
    work, papers = split_by_type(records)
    metric_directions = metric_directions or {}
    metric_keys: list[str] = list(metric_names) if metric_names else []
    frontier_ids = {
        r.node_id for r in pareto_frontier(work, metric_directions)
    } if metric_directions else set()

    out: list[str] = []
    out.append("# Research-graph index")
    out.append("")
    out.append(
        f"Total: {len(work)} work nodes + {len(papers)} paper nodes. "
        f"All nodes live under `{nodes_dir_relpath}/<node_id>/`."
    )
    out.append(
        "Every node is listed once below. **Use your `Read` tool to "
        "open any node file you want to inspect** — full reports, "
        "abstracts, code, and design notes are NOT inlined here."
    )
    if frontier_ids:
        out.append(
            f"Rows marked **{pareto_marker}** are on the current "
            f"Pareto frontier (non-dominated on declared metrics)."
        )
    out.append("")

    out.append("## Work nodes")
    out.append("")
    if not work:
        out.append("_(none yet)_")
    else:
        cols = ["node_id", "action", "outcome", "techniques", "parents"]
        cols += metric_keys
        cols.append("path")
        out.append("| " + " | ".join(cols) + " |")
        out.append("|" + "|".join(["---"] * len(cols)) + "|")
        for r in work:
            id_cell = r.node_id
            if r.node_id in frontier_ids:
                id_cell = f"{pareto_marker} {id_cell}"
            outcome = r.meta.get("outcome")
            outcome_cell = _short(outcome, 30) if outcome else "-"
            techs = r.meta.get("techniques") or []
            techs_cell = ",".join(techs[:3]) if techs else "-"
            if len(techs) > 3:
                techs_cell += f"+{len(techs) - 3}"
            parents_cell = ",".join(_parent_id_only(r)) or "-"
            row = [
                id_cell,
                str(r.meta.get("action", "?")),
                outcome_cell,
                techs_cell,
                parents_cell,
            ]
            for k in metric_keys:
                row.append(_fmt_metric((r.metrics or {}).get(k, "?")))
            row.append(f"{nodes_dir_relpath}/{r.node_id}/")
            out.append("| " + " | ".join(row) + " |")
    out.append("")

    out.append("## Paper nodes")
    out.append("")
    if not papers:
        out.append("_(none yet)_")
    else:
        out.append("| node_id | title | source | path |")
        out.append("|---|---|---|---|")
        for r in papers:
            title = _short(r.meta.get("title"), 60)
            src = _short(r.meta.get("source") or r.meta.get("url"), 40)
            out.append(
                f"| {r.node_id} | {title} | {src} | "
                f"{nodes_dir_relpath}/{r.node_id}/ |"
            )
    out.append("")

    out.append("## How to read a node")
    out.append("")
    out.append(
        "Work-node directories contain: `meta.json` (action, parents, "
        "hypothesis, prediction, outcome, techniques), `report.md` "
        "(Problem/Method/Setup/Results/Takeaways), `report_metrics.json` "
        "(measured numbers), `code/run.py`, `notes.md`."
    )
    out.append("")
    out.append(
        "Paper-node directories contain: `meta.json` (title, authors, "
        "source, year, techniques), `abstract.md`, `key_idea.md` "
        "(3-5 derived bullets), `notes.md`."
    )
    out.append("")
    out.append(
        "Read selectively: for an idea you're considering, open the "
        "1-2 most relevant parents' `report.md` / `key_idea.md` rather "
        "than scanning everything."
    )
    return "\n".join(out).rstrip() + "\n"


def _parent_id_only(r: NodeRecord) -> list[str]:
    """Return parent node_ids without relation suffixes (compact for index)."""
    raw = r.meta.get("parents") or []
    out: list[str] = []
    for p in raw:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict) and "node_id" in p:
            out.append(str(p["node_id"]))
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
