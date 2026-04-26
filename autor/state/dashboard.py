"""Render `dashboard.md` — autor's analog of Aker's `leaderboard.md`.

Unlike kernel optimization (single objective, runtime), research has
no canonical scalar to sort by. Instead we render:

- a metrics table over all work nodes (every metric column shown),
- a paper-pool table,
- the lineage DAG (parent → child edges),

…and we let the worker reason. No automatic Pareto culling; the worker
sees full context every round and decides where to push next.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from autor.state.graph import (
    NODE_TYPE_PAPER,
    NODE_TYPE_WORK,
    NodeRecord,
    scan_nodes,
)


def regenerate(task_dir: Path | str, *, metric_names: list[str] | None = None) -> Path:
    """Re-render `dashboard.md` from the current on-disk graph.

    Returns the path to the file. Idempotent — overwrites in place.
    """
    task_dir = Path(task_dir).resolve()
    records = scan_nodes(task_dir)
    out = task_dir / "dashboard.md"
    out.write_text(_render(records, metric_names=metric_names))
    return out


def _render(records: list[NodeRecord], *, metric_names: list[str] | None) -> str:
    work = [r for r in records if r.node_type == NODE_TYPE_WORK]
    papers = [r for r in records if r.node_type == NODE_TYPE_PAPER]

    lines: list[str] = []
    lines.append("# autor dashboard")
    lines.append("")
    lines.append(f"_regenerated at {datetime.now(timezone.utc).isoformat(timespec='seconds')}_")
    lines.append("")
    lines.append(f"- total nodes: {len(records)}")
    lines.append(f"- work nodes : {len(work)}")
    lines.append(f"- paper nodes: {len(papers)}")
    lines.append("")

    lines.append("## Work-node metrics")
    lines.append("")
    if not work:
        lines.append("_(none)_")
    else:
        keys: list[str] = []
        if metric_names:
            keys = list(metric_names)
        seen: dict[str, None] = {k: None for k in keys}
        for r in work:
            for k in (r.metrics or {}).keys():
                seen.setdefault(k, None)
        keys = list(seen.keys())
        header = ["node_id", "parents", "direction"] + keys
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "|".join(["---"] * len(header)) + "|")
        for r in work:
            parents = ",".join(_parent_strs(r)) or "-"
            row = [
                r.node_id,
                parents,
                _short(r.meta.get("direction"), 60),
            ]
            for k in keys:
                row.append(_fmt(r.metrics.get(k) if r.metrics else None))
            lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    lines.append("## Paper pool")
    lines.append("")
    if not papers:
        lines.append("_(none)_")
    else:
        lines.append("| node_id | title | source |")
        lines.append("|---|---|---|")
        for r in papers:
            lines.append(
                f"| {r.node_id} "
                f"| {_short(r.meta.get('title'), 80)} "
                f"| {_short(r.meta.get('source') or r.meta.get('url'), 50)} |"
            )
    lines.append("")

    lines.append("## Lineage (parent → child)")
    lines.append("")
    edges: list[tuple[str, str, str]] = []
    for r in records:
        for p in _parent_pairs(r):
            edges.append((p[0], r.node_id, p[1] or ""))
    if not edges:
        lines.append("_(no edges yet)_")
    else:
        for src, dst, rel in edges:
            arrow = f"`{src}` → `{dst}`"
            if rel:
                arrow += f"  _({rel})_"
            lines.append(f"- {arrow}")
    lines.append("")

    return "\n".join(lines)


def _parent_pairs(r: NodeRecord) -> list[tuple[str, str | None]]:
    raw = r.meta.get("parents") or []
    pairs: list[tuple[str, str | None]] = []
    for p in raw:
        if isinstance(p, str):
            pairs.append((p, None))
        elif isinstance(p, dict) and "node_id" in p:
            pairs.append((str(p["node_id"]), p.get("relation")))
    return pairs


def _parent_strs(r: NodeRecord) -> list[str]:
    out: list[str] = []
    for nid, rel in _parent_pairs(r):
        out.append(f"{nid}({rel})" if rel else nid)
    return out


def _short(s, n: int) -> str:
    if s is None:
        return "?"
    s = str(s).replace("\n", " ").replace("|", "\\|")
    return s if len(s) <= n else s[: n - 1] + "…"


def _fmt(v) -> str:
    if v is None:
        return "?"
    if isinstance(v, float):
        if abs(v) >= 1000 or (v != 0 and abs(v) < 0.001):
            return f"{v:.3e}"
        return f"{v:.4g}"
    return str(v)


# --------------- spec metric extraction ---------------


def _read_frontmatter_block(task_dir: Path | str) -> str | None:
    """Return the raw text inside the `---\\n...\\n---` frontmatter, or None."""
    spec = Path(task_dir) / "spec.md"
    if not spec.is_file():
        return None
    text = spec.read_text(errors="replace")
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end == -1:
        return None
    return text[3:end]


def read_required_data_fields(task_dir: Path | str) -> dict[str, str]:
    """Parse `required_data_fields:` block from spec.md frontmatter.

    Format::

        ---
        ...
        required_data_fields:
          dtype: float8_e4m3fn
          scheme: per_tensor_symmetric
        ---

    Each entry is a literal-match constraint that data/manifest.json
    must either satisfy or document via a `deviations[]` entry whose
    `clause` field is `"required_data_fields/<key>"`.

    Tolerant: returns {} if missing, malformed, or no section.
    Values returned as strings (the audit string-compares).
    """
    block = _read_frontmatter_block(task_dir)
    if not block:
        return {}
    out: dict[str, str] = {}
    in_section = False
    for line in block.splitlines():
        if not line.strip():
            continue
        stripped_full = line.lstrip()
        # Top-level "required_data_fields:" opens the section
        if not (line.startswith(" ") or line.startswith("\t")):
            if stripped_full.startswith("required_data_fields:"):
                in_section = True
            else:
                in_section = False
            continue
        if not in_section:
            continue
        # Inside the section: indented "key: value" lines
        if ":" in stripped_full and not stripped_full.startswith("-"):
            k, _, v = stripped_full.partition(":")
            key = k.strip()
            val = v.strip().strip("'").strip('"')
            if key and val:
                out[key] = val
    return out


def read_metric_directions(task_dir: Path | str) -> dict[str, str]:
    """Return {metric_name: "lower" | "higher"} from spec.md frontmatter.

    Tolerant parser — same approach as `read_metric_names`. Missing or
    unrecognised direction defaults to `"lower"` (the common case).
    """
    block = _read_frontmatter_block(task_dir)
    if not block:
        return {}
    out: dict[str, str] = {}
    current_name: str | None = None
    for line in block.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("- name:"):
            current_name = stripped[len("- name:"):].strip().strip("'").strip('"')
            if current_name:
                out.setdefault(current_name, "lower")  # default
        elif stripped.startswith("name:") and (
            line.startswith("    ") or line.startswith("  ")
        ):
            current_name = stripped[len("name:"):].strip().strip("'").strip('"')
            if current_name:
                out.setdefault(current_name, "lower")
        elif stripped.startswith("direction:") and current_name:
            v = stripped[len("direction:"):].strip().strip("'").strip('"').lower()
            if v in ("lower", "higher"):
                out[current_name] = v
    return out


def read_metric_names(task_dir: Path | str) -> list[str]:
    """Parse declared metrics from `spec.md` if present.

    The spec template asks the spec-generator to emit a YAML-ish frontmatter
    block at the very top of `spec.md` of the form:

        ---
        metrics:
          - name: accuracy_loss
            direction: lower
            unit: mean_abs_err
          - name: bytes_per_element
            direction: lower
            unit: bytes
        ---

    This function does a tolerant extraction: if the block is missing or
    malformed, it returns `[]` and the dashboard / graph summary fall back
    to "show whatever keys the work nodes happened to report".
    """
    spec = Path(task_dir) / "spec.md"
    if not spec.is_file():
        return []
    text = spec.read_text(errors="replace")
    if not text.startswith("---"):
        return []
    end = text.find("\n---", 3)
    if end == -1:
        return []
    block = text[3:end]
    names: list[str] = []
    for line in block.splitlines():
        line = line.rstrip()
        # match `  - name: foo` style
        stripped = line.lstrip()
        if stripped.startswith("- name:"):
            name = stripped[len("- name:"):].strip().strip("'").strip('"')
            if name:
                names.append(name)
        elif stripped.startswith("name:") and (
            line.startswith("    ") or line.startswith("  ")
        ):
            # nested under metrics-list-item with hyphenless next line
            name = stripped[len("name:"):].strip().strip("'").strip('"')
            if name and name not in names:
                names.append(name)
    return names
