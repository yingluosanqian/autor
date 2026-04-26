"""Tests for autor/state/review.py — task-agnostic curation logic.

The tests use synthetic graph state with no FP8/KV/codec assumptions.
Metric names and technique tags are deliberately abstract (`alpha`,
`beta`, `tag_a`, etc.) so this test file would still pass on any
future task with completely different domain vocabulary.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from autor.state import review

_failures: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    if not cond:
        _failures.append(f"{label}: {detail}".rstrip(": "))
        print(f"  FAIL  {label}  {detail}")
    else:
        print(f"  ok    {label}")


def eq(label, actual, expected):
    check(label, actual == expected, f"got {actual!r} expected {expected!r}")


# ------------- helpers (no domain-specific content) -------------


def write_spec(td: Path, metrics: list[tuple[str, str]]) -> None:
    """Write a minimal spec.md with the given metric (name, direction) pairs."""
    lines = ["---", "task: test_task", "metrics:"]
    for name, direction in metrics:
        lines += [
            f"  - name: {name}",
            f"    direction: {direction}",
            f"    unit: u",
            f"    description: test metric {name}",
        ]
    lines += ["---", "", "# Test spec", ""]
    (td / "spec.md").write_text("\n".join(lines))


def write_paper(td: Path, n: int, tag: str) -> None:
    nd = td / "nodes" / f"p{n}_{tag}"
    nd.mkdir(parents=True, exist_ok=True)
    (nd / "abstract.md").write_text("a")
    (nd / "key_idea.md").write_text("- 1\n- 2\n- 3\n")
    (nd / "meta.json").write_text(json.dumps({
        "node_id": f"p{n}_{tag}",
        "node_type": "paper",
        "version_index": n,
        "parents": [],
        "action": "add_paper",
        "title": f"Paper {tag}",
        "techniques": [tag],
    }))


def write_work(
    td: Path,
    n: int,
    tag: str,
    *,
    metrics: dict | None = None,
    techniques: list[str] | None = None,
    parents: list | None = None,
    provenance: str | None = None,
) -> None:
    nd = td / "nodes" / f"w{n}_{tag}"
    nd.mkdir(parents=True, exist_ok=True)
    (nd / "code").mkdir(exist_ok=True)
    (nd / "code" / "run.py").write_text("x")
    (nd / "report.md").write_text("r")
    if metrics is not None:
        (nd / "report_metrics.json").write_text(json.dumps(metrics))
    meta = {
        "node_id": f"w{n}_{tag}",
        "node_type": "work",
        "version_index": n,
        "parents": parents or [],
        "action": "propose_work",
        "direction": f"experimenting with {tag}",
        "techniques": techniques or [tag],
    }
    if provenance:
        meta["provenance"] = provenance
    (nd / "meta.json").write_text(json.dumps(meta))


# ------------- tests -------------


def test_pareto_picks():
    print("\n[review.compute_pareto_picks]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("alpha", "lower"), ("beta", "lower")])
        # 5 nodes; w0 dominates, w4 is also non-dominated (different corner)
        write_work(td, 0, "n0", metrics={"alpha": 0.1, "beta": 0.5})
        write_work(td, 1, "n1", metrics={"alpha": 0.2, "beta": 0.6})  # dominated by n0
        write_work(td, 2, "n2", metrics={"alpha": 0.3, "beta": 0.7})  # dominated
        write_work(td, 3, "n3", metrics={"alpha": 0.5, "beta": 0.3})  # different corner — frontier
        write_work(td, 4, "n4", metrics={"alpha": 0.4, "beta": 0.4})  # frontier
        rep = review.compute_review(td)
        ids = [p.node_id for p in rep.picks_by_category[review.CATEGORY_PARETO]]
        check("w0 in pareto", "w0_n0" in ids)
        check("w3 in pareto (different corner)", "w3_n3" in ids)
        check("w4 in pareto", "w4_n4" in ids)
        check("dominated w1 not in pareto", "w1_n1" not in ids)
        check("dominated w2 not in pareto", "w2_n2" not in ids)


def test_near_baseline_picks():
    print("\n[review.compute_near_baseline_picks]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        write_work(td, 0, "base", metrics={"m": 0.5}, provenance="published_baseline_port")
        write_work(td, 1, "close", metrics={"m": 0.55})  # close to baseline
        write_work(td, 2, "mid", metrics={"m": 0.7})
        write_work(td, 3, "far", metrics={"m": 1.0})
        rep = review.compute_review(td)
        nb = [p.node_id for p in rep.picks_by_category[review.CATEGORY_NEAR_BASELINE]]
        check("near-baseline non-empty", len(nb) > 0)
        # The Pareto-frontier picks may capture w1_close before it gets
        # to near_baseline (priority order); just verify the close one
        # appears in *some* category.
        all_ids = [p.node_id for picks in rep.picks_by_category.values() for p in picks]
        check("w1_close picked somewhere", "w1_close" in all_ids)


def test_novelty_picks():
    print("\n[review.compute_novelty_picks]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        # First node gets full novelty
        write_work(td, 0, "n0", metrics={"m": 0.5}, techniques=["tag_a", "tag_b"])
        # Second node shares 1/2 — partial novelty
        write_work(td, 1, "n1", metrics={"m": 0.5}, techniques=["tag_a", "tag_c"])
        # Third introduces fresh family — should be picked
        write_work(td, 2, "n2", metrics={"m": 0.5}, techniques=["tag_x", "tag_y"])
        # Fourth dup of first
        write_work(td, 3, "n3", metrics={"m": 0.5}, techniques=["tag_a", "tag_b"])
        rep = review.compute_review(td)
        all_ids = [p.node_id for picks in rep.picks_by_category.values() for p in picks]
        # n0 and n2 should appear; n3 (full duplicate) probably not
        check("first-of-family w0 picked", "w0_n0" in all_ids)
        check("fresh-family w2 picked", "w2_n2" in all_ids)


def test_outlier_picks():
    print("\n[review.compute_outlier_picks]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        # Cluster of 5 with technique 'shared'; one is a strong outlier
        for i, val in enumerate([0.50, 0.51, 0.52, 0.49, 0.10]):  # last is huge negative outlier
            write_work(td, i, f"n{i}", metrics={"m": val}, techniques=["shared"])
        rep = review.compute_review(td)
        outliers = rep.picks_by_category.get(review.CATEGORY_OUTLIER, [])
        # The strong outlier may end up in PARETO (it dominates all other shared-cluster nodes
        # on m). Check that it's picked SOMEWHERE.
        all_ids = [p.node_id for picks in rep.picks_by_category.values() for p in picks]
        check("strong outlier picked somewhere", "w4_n4" in all_ids)


def test_lineage_hub_picks():
    print("\n[review.compute_lineage_hub_picks]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        write_work(td, 0, "ancestor", metrics={"m": 0.5})
        # 4 descendants extend w0_ancestor
        for i in range(1, 5):
            write_work(td, i, f"d{i}", metrics={"m": 0.5},
                       parents=[{"node_id": "w0_ancestor", "relation": "extends"}])
        rep = review.compute_review(td)
        all_ids = [p.node_id for picks in rep.picks_by_category.values() for p in picks]
        check("ancestor with 4 descendants picked", "w0_ancestor" in all_ids)


def test_dedup_across_categories():
    print("\n[review: each node appears in at most one category]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        # Single node that could qualify for many categories
        write_work(td, 0, "ace", metrics={"m": 0.0}, techniques=["fresh_tag"])
        rep = review.compute_review(td)
        seen: dict[str, str] = {}
        for cat, picks in rep.picks_by_category.items():
            for p in picks:
                check(f"{p.node_id} not duplicated across categories",
                      p.node_id not in seen,
                      f"already in {seen.get(p.node_id, '?')}")
                seen[p.node_id] = cat


def test_render_md_no_task_specific_text():
    """The rendered markdown must not contain words specific to any
    particular research domain. This protects against accidental
    leakage of e.g. fp8/KV/codec terminology into the framework."""
    print("\n[review render: domain-agnostic output]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("alpha", "lower")])
        write_work(td, 0, "n0", metrics={"alpha": 0.1}, techniques=["tag_a"])
        write_work(td, 1, "n1", metrics={"alpha": 0.5}, techniques=["tag_a"])
        rep = review.compute_review(td)
        md = review.render_review_md(rep)
        forbidden_substrings = [
            "FP8", "fp8", "KV cache", "KIVI", "compress", "codec",
            "bytes_per_element",
        ]
        for s in forbidden_substrings:
            check(f"{s!r} not in rendered output", s not in md, f"leaked: {s!r}")


def test_review_on_empty_graph():
    print("\n[review on graph with no committed nodes]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        rep = review.compute_review(td)
        eq("no papers", rep.total_papers, 0)
        eq("no works", rep.total_works, 0)
        eq("no picks", sum(len(v) for v in rep.picks_by_category.values()), 0)
        md = review.render_review_md(rep)
        check("output mentions no picks gracefully", "no picks" in md.lower())


def test_review_without_metric_directions():
    """If spec.md has no readable metric directions, pareto/near-baseline/
    outlier all degrade gracefully (return empty), but novelty + lineage
    still work since they don't rely on metrics."""
    print("\n[review with no metric directions in spec]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        # Spec with no frontmatter — read_metric_directions returns {}
        (td / "spec.md").write_text("# Spec\n(no frontmatter)\n")
        write_work(td, 0, "n0", techniques=["fresh"])
        write_work(td, 1, "n1", techniques=["fresh"],
                   parents=[{"node_id": "w0_n0", "relation": "extends"}])
        write_work(td, 2, "n2", techniques=["fresh"],
                   parents=[{"node_id": "w0_n0", "relation": "extends"}])
        rep = review.compute_review(td)
        eq("no metric directions parsed", rep.metric_directions, {})
        # No exception, gracefully degrades; picks may exist via novelty/lineage
        all_ids = [p.node_id for picks in rep.picks_by_category.values() for p in picks]
        check("at least one pick from non-metric heuristics", len(all_ids) >= 1)


def main() -> int:
    test_pareto_picks()
    test_near_baseline_picks()
    test_novelty_picks()
    test_outlier_picks()
    test_lineage_hub_picks()
    test_dedup_across_categories()
    test_render_md_no_task_specific_text()
    test_review_on_empty_graph()
    test_review_without_metric_directions()

    print()
    if _failures:
        print(f"--- {len(_failures)} review test(s) FAILED ---")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("--- all review tests passed ---")
    return 0


if __name__ == "__main__":
    sys.exit(main())
