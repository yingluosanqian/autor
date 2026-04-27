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
    outcome: str | None = None,
    hypothesis: str | None = None,
    prediction: str | None = None,
    report_md: str | None = None,
) -> None:
    nd = td / "nodes" / f"w{n}_{tag}"
    nd.mkdir(parents=True, exist_ok=True)
    (nd / "code").mkdir(exist_ok=True)
    (nd / "code" / "run.py").write_text("x")
    (nd / "report.md").write_text(report_md or "r")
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
    if outcome is not None:
        meta["outcome"] = outcome
    if hypothesis is not None:
        meta["hypothesis"] = hypothesis
    if prediction is not None:
        meta["prediction"] = prediction
    (nd / "meta.json").write_text(json.dumps(meta))


def write_reservation_log(td: Path, entries: list[tuple[int, str]]) -> None:
    """Write a synthetic _reservations.jsonl with (reserved_n, status) pairs."""
    lines = []
    for i, (n, status) in enumerate(entries):
        rid = f"r-test-{i}"
        lines.append(json.dumps({
            "event": "open", "reservation_id": rid,
            "reserved_n": n, "start_ts": "2026-04-26T00:00:00+00:00",
        }))
        lines.append(json.dumps({
            "event": "close", "reservation_id": rid,
            "status": status, "end_ts": "2026-04-26T00:01:00+00:00",
        }))
    (td / "_reservations.jsonl").write_text("\n".join(lines) + "\n")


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


def test_informative_refutations_surfaces_concrete_hypotheses():
    """Refuted nodes whose hypothesis is concrete (mechanism + anchor +
    target) get a sidebar pick. Refuted-but-vague nodes do NOT."""
    print("\n[review.compute_informative_refutations]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        # Concrete refutation — should be surfaced
        write_work(
            td, 0, "concrete",
            metrics={"m": 0.9},
            outcome="refuted — predicted m ≤ 0.4 but measured 0.9",
            hypothesis="per-channel quantization can hold m ≤ 0.4 vs baseline m=0.5 by absorbing outlier energy in the scale row",
            prediction="m ≤ 0.4",
        )
        # Vague refutation — should NOT be surfaced
        write_work(
            td, 1, "vague",
            metrics={"m": 0.7},
            outcome="refuted",
            hypothesis="exploratory — no specific claim",
            prediction=None,
        )
        # Supported refutation-shape (outcome=supported) — not a refutation at all
        write_work(
            td, 2, "supp",
            metrics={"m": 0.3},
            outcome="supported — measured 0.3 within predicted 0.4 bound",
            hypothesis="similar to w0 — same mechanism but smaller block",
            prediction="m ≤ 0.4",
        )
        rep = review.compute_review(td)
        ids = [p.node_id for p in
               rep.picks_by_category.get(review.CATEGORY_INFORMATIVE_REFUTATIONS, [])]
        check("concrete refutation surfaced", "w0_concrete" in ids, str(ids))
        check("vague refutation NOT surfaced", "w1_vague" not in ids, str(ids))
        check("supported NOT in refutations", "w2_supp" not in ids, str(ids))


def test_audit_failed_recovery_surfaces_substantial_rejected_nodes():
    """audit_failed nodes with a real report.md are surfaced in the
    recovery sidebar; trivial / empty audit_failed nodes are not."""
    print("\n[review.compute_audit_failed_recovery]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        # Substantial audit_failed node
        write_work(
            td, 0, "rejected_substantial",
            metrics={"m": 0.4},
            report_md=("# Result\n\n" + "x" * 500),
        )
        # Trivial audit_failed node — should NOT be surfaced
        write_work(
            td, 1, "rejected_thin",
            metrics={"m": 0.5},
            report_md="t",  # too short
        )
        # Committed node — appears in main rankings, not sidebar
        write_work(
            td, 2, "ok",
            metrics={"m": 0.3},
            report_md=("# OK\n\n" + "y" * 500),
        )
        # Reservation log: w0/w1 audit_failed, w2 committed
        write_reservation_log(td, [
            (0, "audit_failed"),
            (1, "audit_failed"),
            (2, "committed"),
        ])
        rep = review.compute_review(td)
        rec_ids = [p.node_id for p in
                   rep.picks_by_category.get(review.CATEGORY_AUDIT_FAILED_RECOVERY, [])]
        check("substantial audit_failed surfaced",
              "w0_rejected_substantial" in rec_ids, str(rec_ids))
        check("thin audit_failed NOT surfaced",
              "w1_rejected_thin" not in rec_ids, str(rec_ids))
        # The recovery rationale must clearly flag the numbers as unverified
        if rec_ids:
            sub = next(p for p in
                       rep.picks_by_category[review.CATEGORY_AUDIT_FAILED_RECOVERY]
                       if p.node_id == "w0_rejected_substantial")
            check("rationale flags UNVERIFIED",
                  "UNVERIFIED" in sub.rationale or "unverified" in sub.rationale.lower(),
                  sub.rationale)


def test_audit_failed_excluded_from_main_rankings():
    """audit_failed nodes must NOT appear in Pareto / near_baseline /
    novelty / outlier / lineage_hub. Their numbers may be unverified."""
    print("\n[review: audit_failed nodes excluded from main rankings]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        # w0 has GREAT numbers but is audit_failed — should NOT win Pareto
        write_work(td, 0, "rejected_winner", metrics={"m": 0.0001},
                   report_md="# r\n\n" + "x" * 500)
        write_work(td, 1, "ok", metrics={"m": 0.5},
                   report_md="# r\n\n" + "x" * 500)
        write_reservation_log(td, [
            (0, "audit_failed"),
            (1, "committed"),
        ])
        rep = review.compute_review(td)
        main_cats = [
            review.CATEGORY_PARETO,
            review.CATEGORY_NEAR_BASELINE,
            review.CATEGORY_NOVELTY,
            review.CATEGORY_OUTLIER,
            review.CATEGORY_LINEAGE_HUB,
        ]
        main_ids = [
            p.node_id
            for cat in main_cats
            for p in rep.picks_by_category.get(cat, [])
        ]
        check("audit_failed winner NOT in main rankings",
              "w0_rejected_winner" not in main_ids, str(main_ids))
        # But it CAN appear in the recovery sidebar
        rec_ids = [p.node_id for p in
                   rep.picks_by_category.get(review.CATEGORY_AUDIT_FAILED_RECOVERY, [])]
        check("audit_failed winner in recovery sidebar",
              "w0_rejected_winner" in rec_ids, str(rec_ids))


def test_render_md_uses_paths_not_inlined_reports():
    """The rendered review must point at paths, not embed full report
    content. This is the path-only contract."""
    print("\n[review render: path-only, no inlined reports]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        write_work(
            td, 0, "n0",
            metrics={"m": 0.1},
            report_md="DISTINCTIVE_REPORT_BODY_THAT_MUST_NOT_LEAK " * 50,
        )
        nd = td / "nodes" / "w0_n0"
        (nd / "notes.md").write_text("DISTINCTIVE_NOTES_BODY")
        rep = review.compute_review(td)
        md = review.render_review_md(rep)
        check("output references path nodes/w0_n0/",
              "nodes/w0_n0/" in md, md[:500])
        check("report body NOT inlined",
              "DISTINCTIVE_REPORT_BODY" not in md)
        check("notes body NOT inlined",
              "DISTINCTIVE_NOTES_BODY" not in md)


def test_render_md_includes_sidebar_categories_with_clear_labels():
    print("\n[review render: sidebars are labelled distinctly]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        write_spec(td, [("m", "lower")])
        # One concrete refuted node, one substantial audit_failed node
        write_work(
            td, 0, "refuted",
            metrics={"m": 0.9},
            outcome="refuted — predicted ≤0.4 but got 0.9",
            hypothesis="extending baseline with X should hold m ≤ 0.4 by leveraging outlier sparsity",
            prediction="m ≤ 0.4",
        )
        write_work(td, 1, "rejected", metrics={"m": 0.3},
                   report_md="# r\n\n" + "x" * 500)
        write_reservation_log(td, [
            (0, "committed"),
            (1, "audit_failed"),
        ])
        rep = review.compute_review(td)
        md = review.render_review_md(rep)
        check("Informative refutations heading present",
              "Informative refutations" in md, md[:1000])
        check("Audit-failed heading present",
              "Audit-failed" in md or "audit_failed" in md.lower())
        check("UNVERIFIED warning surfaced",
              "UNVERIFIED" in md or "unverified" in md.lower())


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
    test_informative_refutations_surfaces_concrete_hypotheses()
    test_audit_failed_recovery_surfaces_substantial_rejected_nodes()
    test_audit_failed_excluded_from_main_rankings()
    test_render_md_uses_paths_not_inlined_reports()
    test_render_md_includes_sidebar_categories_with_clear_labels()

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
