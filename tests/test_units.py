"""Focused unit tests for autor's state layer.

Run as `python tests/test_units.py`. Designed to catch regressions in
the small invariants the e2e mock test relies on but does not pin down
explicitly: node-id parsing, version index ordering, parent-list
normalization, metric-frontmatter tolerance, reservation N allocation
across crashes / partial state.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from autor.state import dashboard, graph, guidance, reservation


# --------------- assertions ---------------

_failures: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    if not cond:
        _failures.append(f"{label}: {detail}".rstrip(": "))
        print(f"  FAIL  {label}  {detail}")
    else:
        print(f"  ok    {label}")


def eq(label: str, actual, expected) -> None:
    check(label, actual == expected, f"got {actual!r} expected {expected!r}")


# --------------- graph.parse_node_id ---------------


def test_parse_node_id():
    print("\n[parse_node_id]")
    eq("work parses", graph.parse_node_id("w0_baseline"), ("work", 0))
    eq("paper parses", graph.parse_node_id("p3_smoothquant"), ("paper", 3))
    eq("two-digit", graph.parse_node_id("w42_x_y_z"), ("work", 42))
    eq("None on bad prefix", graph.parse_node_id("v0_kernel"), None)
    eq("None on no underscore", graph.parse_node_id("w0"), None)
    eq("None on empty tag", graph.parse_node_id("w0_"), None)


# --------------- graph.scan_nodes ---------------


def make_paper(td: Path, n: int, tag: str) -> None:
    nd = td / "nodes" / f"p{n}_{tag}"
    nd.mkdir(parents=True, exist_ok=True)
    (nd / "abstract.md").write_text("a")
    (nd / "key_idea.md").write_text("b")
    (nd / "meta.json").write_text(json.dumps({
        "node_id": f"p{n}_{tag}", "node_type": "paper", "version_index": n,
        "parents": [], "action": "add_paper", "title": tag,
    }))


def make_work(
    td: Path, n: int, tag: str,
    parents=None, action="propose_work", metrics=None
) -> None:
    nd = td / "nodes" / f"w{n}_{tag}"
    nd.mkdir(parents=True, exist_ok=True)
    (nd / "code").mkdir(exist_ok=True)
    (nd / "code" / "run.py").write_text("x")
    metrics = metrics if metrics is not None else {"a": 1.0, "b": 2.0}
    (nd / "report_metrics.json").write_text(json.dumps(metrics))
    (nd / "report.md").write_text("r")
    (nd / "meta.json").write_text(json.dumps({
        "node_id": f"w{n}_{tag}", "node_type": "work", "version_index": n,
        "parents": parents or [], "action": action,
        "direction": "x",
    }))


def test_scan_nodes_orders_by_version_index():
    print("\n[scan_nodes ordering]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        make_work(td, 5, "fifth")
        make_paper(td, 0, "zero")
        make_paper(td, 12, "twelfth")
        make_work(td, 3, "third")
        recs = graph.scan_nodes(td)
        eq("count", len(recs), 4)
        eq("order", [r.version_index for r in recs], [0, 3, 5, 12])
        eq("types interleave", [r.node_type for r in recs],
           ["paper", "work", "work", "paper"])
        eq("next_version_index", graph.next_version_index(recs), 13)


def test_scan_nodes_skips_unparseable_dirs():
    print("\n[scan_nodes skips non-conforming dirs]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        make_paper(td, 0, "ok")
        # garbage dirs
        (td / "nodes" / "v0_oldformat").mkdir()
        (td / "nodes" / ".w1_staging.tmp").mkdir(parents=True)
        (td / "nodes" / "README.md").write_text("hi")
        # valid dir but missing meta.json
        (td / "nodes" / "p99_metameta").mkdir()
        recs = graph.scan_nodes(td)
        eq("only the well-formed one", [r.node_id for r in recs], ["p0_ok"])


def test_scan_nodes_handles_invalid_json_meta():
    print("\n[scan_nodes tolerates broken meta.json]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        make_paper(td, 0, "ok")
        nd = td / "nodes" / "p1_broken"
        nd.mkdir(parents=True)
        (nd / "abstract.md").write_text("a")
        (nd / "key_idea.md").write_text("b")
        (nd / "meta.json").write_text("{not json")
        recs = graph.scan_nodes(td)
        eq("broken silently skipped", [r.node_id for r in recs], ["p0_ok"])


def test_scan_nodes_loads_metrics_for_work():
    print("\n[scan_nodes loads work metrics]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        make_work(td, 0, "x", metrics={"mae": 0.01, "bpe": 0.5})
        recs = graph.scan_nodes(td)
        eq("metrics dict present", recs[0].metrics, {"mae": 0.01, "bpe": 0.5})


# --------------- graph.format_graph_summary (now an INDEX) -------------


def test_index_lists_every_node_with_path():
    """The new format_graph_summary is an INDEX — every node appears
    once with its on-disk path. Full content (reports, abstracts) is
    NOT inlined; readers use Read on the path."""
    print("\n[format_graph_summary: INDEX has every node + path]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        make_paper(td, 0, "smoothquant")
        make_work(td, 1, "baseline", parents=["p0_smoothquant"])
        make_work(td, 2, "merge", parents=[
            {"node_id": "w1_baseline", "relation": "extends"},
            {"node_id": "p0_smoothquant", "relation": "cites"},
        ])
        recs = graph.scan_nodes(td)
        s = graph.format_graph_summary(recs)
        # Index header — must cue the AI to use Read
        check("mentions Read tool", "Read" in s, s[:400])
        check("calls itself an index", "index" in s.lower(), s[:400])
        # Every node id appears
        check("paper id in index", "p0_smoothquant" in s)
        check("work id w1 in index", "w1_baseline" in s)
        check("work id w2 in index", "w2_merge" in s)
        # Paths point at nodes/<id>/
        check("path nodes/p0_smoothquant/", "nodes/p0_smoothquant/" in s)
        check("path nodes/w1_baseline/", "nodes/w1_baseline/" in s)


def test_index_does_not_inline_reports_or_notes():
    """Verify no report.md/abstract.md/notes content is inlined."""
    print("\n[format_graph_summary: no inlined content]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        make_paper(td, 0, "p0")
        # Stuff distinctive content into notes.md / report.md / abstract.md
        (td / "nodes" / "p0_p0" / "notes.md").write_text("DISTINCTIVE_NOTES_TOKEN")
        (td / "nodes" / "p0_p0" / "abstract.md").write_text("DISTINCTIVE_ABSTRACT_TOKEN")
        make_work(td, 1, "w1")
        (td / "nodes" / "w1_w1" / "report.md").write_text("DISTINCTIVE_REPORT_TOKEN")
        (td / "nodes" / "w1_w1" / "notes.md").write_text("DISTINCTIVE_NOTES_W1")
        recs = graph.scan_nodes(td)
        s = graph.format_graph_summary(recs)
        check("notes content not inlined",
              "DISTINCTIVE_NOTES_TOKEN" not in s, s[:300])
        check("abstract content not inlined",
              "DISTINCTIVE_ABSTRACT_TOKEN" not in s)
        check("report content not inlined",
              "DISTINCTIVE_REPORT_TOKEN" not in s)
        check("w1 notes not inlined",
              "DISTINCTIVE_NOTES_W1" not in s)


def test_index_marks_pareto_frontier():
    """When metric_directions is given, frontier rows get a ★ marker."""
    print("\n[format_graph_summary: pareto marker]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        make_work(td, 0, "best", metrics={"a": 0.0, "b": 0.0})
        make_work(td, 1, "dom",  metrics={"a": 0.5, "b": 0.5})
        recs = graph.scan_nodes(td)
        s = graph.format_graph_summary(
            recs,
            metric_names=["a", "b"],
            metric_directions={"a": "lower", "b": "lower"},
        )
        # w0_best dominates w1_dom — w0 should have ★, w1 should not.
        best_line = [ln for ln in s.splitlines() if "w0_best" in ln][0]
        dom_line = [ln for ln in s.splitlines() if "w1_dom" in ln][0]
        check("w0_best row marked", "★" in best_line, best_line)
        check("w1_dom row not marked", "★" not in dom_line, dom_line)


def test_index_includes_outcome_column():
    """Every work row shows its `outcome` so the reader can scan for
    refuted claims (which are first-class research output)."""
    print("\n[format_graph_summary: outcome column]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        # Work node with explicit outcome
        nd = td / "nodes" / "w0_x"
        nd.mkdir(parents=True)
        (nd / "code").mkdir()
        (nd / "code" / "run.py").write_text("x")
        (nd / "report.md").write_text("r")
        (nd / "report_metrics.json").write_text(json.dumps({"a": 1.0}))
        (nd / "meta.json").write_text(json.dumps({
            "node_id": "w0_x", "node_type": "work", "version_index": 0,
            "parents": [], "action": "propose_work",
            "outcome": "refuted — predicted 0.5, got 0.9",
        }))
        recs = graph.scan_nodes(td)
        s = graph.format_graph_summary(recs)
        check("outcome surfaces", "refuted" in s, s)


def test_audit_requires_bilingual_work_node_artefacts():
    """Work nodes must ship both English and Chinese report.md / notes.md.
    Missing .zh.md must surface as an audit error."""
    print("\n[iterate audit: bilingual report/notes required]")
    from autor.phases import iterate as it
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        nd = td / "nodes" / "w0_x"
        nd.mkdir(parents=True)
        (nd / "code").mkdir()
        (nd / "code" / "run.py").write_text("x")
        # Write English versions but skip Chinese
        (nd / "report.md").write_text("# r\n")
        (nd / "notes.md").write_text("n")
        (nd / "report_metrics.json").write_text(json.dumps({"a": 0.1}))
        (nd / "meta.json").write_text(json.dumps({
            "node_id": "w0_x", "node_type": "work", "version_index": 0,
            "parents": [], "action": "propose_work",
        }))
        errors = it._audit_new_node(td, "w0_x", 0)
        check("missing report.zh.md flagged",
              any("report.zh.md" in e for e in errors), errors)
        check("missing notes.zh.md flagged",
              any("notes.zh.md" in e for e in errors), errors)
        # Now add the Chinese versions; audit should pass on file-presence side
        (nd / "report.zh.md").write_text("# r 中文\n")
        (nd / "notes.zh.md").write_text("中文")
        errors2 = it._audit_new_node(td, "w0_x", 0)
        check("no missing-file errors after adding zh files",
              not any("missing" in e for e in errors2), errors2)


def test_index_cost_is_flat_in_node_count():
    """Adding many nodes should not balloon the index — it scales as
    1 row per node, not as embedded report content."""
    print("\n[format_graph_summary: flat cost per node]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        for n in range(100):
            make_work(td, n, f"node{n}", metrics={"a": float(n), "b": float(n)})
            # Each report.md is 5 KB of synthetic content — should NOT
            # show up in the index.
            (td / "nodes" / f"w{n}_node{n}" / "report.md").write_text("z" * 5000)
            (td / "nodes" / f"w{n}_node{n}" / "notes.md").write_text("y" * 5000)
        recs = graph.scan_nodes(td)
        s = graph.format_graph_summary(recs, metric_names=["a", "b"])
        # Output should be small (a few rows of metadata, not 100×10KB)
        size = len(s)
        check("index stays under 30 KB even with 100 nodes",
              size < 30_000, f"index size {size} bytes")
        check("none of the synthetic content leaked",
              "z" * 100 not in s and "y" * 100 not in s)
        # All 100 ids should still be present
        missing = [n for n in range(100) if f"w{n}_node{n}" not in s]
        check("all 100 work ids present", len(missing) == 0, str(missing[:5]))


# --------------- dashboard.read_metric_names ---------------


def test_read_required_data_fields_basic():
    print("\n[read_required_data_fields]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        (td / "spec.md").write_text(
            "---\n"
            "task: x\n"
            "metrics:\n"
            "  - name: m\n"
            "    direction: lower\n"
            "required_data_fields:\n"
            "  dtype: float8_e4m3fn\n"
            "  scheme: per_tensor_symmetric\n"
            "---\n"
            "# body\n"
        )
        eq("two fields parsed",
           dashboard.read_required_data_fields(td),
           {"dtype": "float8_e4m3fn", "scheme": "per_tensor_symmetric"})


def test_read_required_data_fields_absent():
    print("\n[read_required_data_fields — absent block]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        (td / "spec.md").write_text(
            "---\n"
            "task: x\n"
            "metrics:\n"
            "  - name: m\n"
            "    direction: lower\n"
            "---\n"
        )
        eq("returns empty dict", dashboard.read_required_data_fields(td), {})


def test_read_metric_names_basic():
    print("\n[read_metric_names]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        (td / "spec.md").write_text(
            "---\n"
            "task: x\n"
            "metrics:\n"
            "  - name: alpha\n"
            "    direction: lower\n"
            "    unit: u\n"
            "  - name: beta\n"
            "    direction: higher\n"
            "    unit: v\n"
            "---\n"
            "# 1. Task name\nx\n"
        )
        eq("two metric names parsed",
           dashboard.read_metric_names(td), ["alpha", "beta"])


def test_read_metric_names_no_frontmatter():
    print("\n[read_metric_names — no frontmatter]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        (td / "spec.md").write_text("# Spec\nno frontmatter\n")
        eq("returns empty list", dashboard.read_metric_names(td), [])


def test_read_metric_names_quoted_values():
    print("\n[read_metric_names — quoted values]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        (td / "spec.md").write_text(
            "---\nmetrics:\n  - name: 'with_quotes'\n  - name: \"double\"\n---\n"
        )
        eq("strips quotes",
           dashboard.read_metric_names(td), ["with_quotes", "double"])


def test_read_metric_names_missing_spec():
    print("\n[read_metric_names — missing spec.md]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        eq("returns []", dashboard.read_metric_names(td), [])


# --------------- reservation lifecycle ---------------


def test_reservation_unique_n_across_open_close():
    print("\n[reservation: N never reused]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        r0 = reservation.open_reservation(td)
        r1 = reservation.open_reservation(td)
        reservation.close_reservation(td, r0.reservation_id, status="committed")
        # close r1 as crashed (worker died)
        reservation.close_reservation(td, r1.reservation_id, status="crashed")
        # next open should NOT reuse 0 or 1
        r2 = reservation.open_reservation(td)
        eq("first N", r0.reserved_n, 0)
        eq("second N", r1.reserved_n, 1)
        eq("crashed N is retired", r2.reserved_n, 2)


def test_reservation_aligns_with_existing_disk_state():
    print("\n[reservation: aligns with on-disk node max]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        # Simulate an old task with nodes on disk but no _reservations.jsonl
        make_paper(td, 0, "p0")
        make_work(td, 5, "w5")
        r = reservation.open_reservation(td)
        eq("next N skips past on-disk max", r.reserved_n, 6)


def test_reservation_concurrent_open_no_collisions():
    """Spawn N threads that race to open reservations; verify all Ns are unique
    and form a contiguous range. Uses threads (not processes) so we share
    one tempdir without fixtures."""
    print("\n[reservation: concurrent open allocates unique Ns]")
    import threading
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        n_threads = 20
        results: list[int] = []
        lock = threading.Lock()

        def opener():
            r = reservation.open_reservation(td)
            with lock:
                results.append(r.reserved_n)

        ts = [threading.Thread(target=opener) for _ in range(n_threads)]
        for t_ in ts:
            t_.start()
        for t_ in ts:
            t_.join()
        eq("all unique", len(set(results)), n_threads)
        eq("contiguous from 0", sorted(results), list(range(n_threads)))


def test_count_close_events():
    print("\n[reservation: count_close_events]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        for _ in range(3):
            r = reservation.open_reservation(td)
            reservation.close_reservation(td, r.reservation_id, status="committed")
        # one open without close
        reservation.open_reservation(td)
        eq("3 closes", reservation.count_close_events(td), 3)


# --------------- guidance ---------------


def test_guidance_write_read_roundtrip():
    print("\n[guidance: write → read]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        # Open one reservation so created_at_open_count is non-zero.
        r = reservation.open_reservation(td)
        reservation.close_reservation(td, r.reservation_id, status="committed")
        g = guidance.write(td, "focus on storage axis", ttl_rounds=5)
        eq("ttl_rounds round-trips", g.ttl_rounds, 5)
        eq("created at open count 1", g.created_at_open_count, 1)
        roundtrip = guidance.read(td)
        check("roundtrip not None", roundtrip is not None)
        eq("body roundtrips", roundtrip.body.strip(), "focus on storage axis")


def test_guidance_ttl_expiry_archives():
    print("\n[guidance: TTL expiry triggers archive]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        # No reservations yet — created_at_open_count = 0
        guidance.write(td, "do X", ttl_rounds=2)
        check("guidance.md exists", (td / "guidance.md").is_file())
        # Simulate 3 rounds of opens (> ttl=2)
        for _ in range(3):
            r = reservation.open_reservation(td)
            reservation.close_reservation(td, r.reservation_id, status="committed")
        active = guidance.read_active(td)
        eq("expired guidance returns None", active, None)
        check("guidance.md archived", not (td / "guidance.md").is_file())
        check("archive dir exists", (td / "_guidance_archive").is_dir())
        archived = list(guidance.archived_files(td))
        eq("one archived file", len(archived), 1)


def test_guidance_render_for_prompt_active():
    print("\n[guidance: render_for_prompt active]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        guidance.write(td, "be concise", ttl_rounds=3)
        rendered = guidance.render_for_prompt(td)
        check("contains active heading", "active for" in rendered, rendered)
        check("contains body", "be concise" in rendered, rendered)


def test_guidance_render_for_prompt_empty_when_absent():
    print("\n[guidance: render_for_prompt empty when no guidance]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        eq("empty string", guidance.render_for_prompt(td), "")


def test_guidance_write_archives_prior():
    print("\n[guidance: writing new archives the prior]")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        guidance.write(td, "first", ttl_rounds=10)
        guidance.write(td, "second", ttl_rounds=10)
        active = guidance.read_active(td)
        eq("active body is the second one", active.body.strip(), "second")
        archived = list(guidance.archived_files(td))
        eq("one prior archived", len(archived), 1)


def test_guidance_malformed_archived_defensively():
    print("\n[guidance: malformed frontmatter archived as 'malformed']")
    with tempfile.TemporaryDirectory() as t:
        td = Path(t)
        # Frontmatter with non-integer ttl_rounds → read() returns None,
        # read_active then archives the file.
        (td / "guidance.md").write_text(
            "---\n"
            "created_at: 2026-04-25T12:00:00+00:00\n"
            "created_at_open_count: 0\n"
            "ttl_rounds: not_a_number\n"
            "---\n"
            "\nbody\n"
        )
        active = guidance.read_active(td)
        eq("malformed treated as None", active, None)
        check("guidance.md archived", not (td / "guidance.md").is_file())
        archived = list(guidance.archived_files(td))
        eq("one archived file", len(archived), 1)
        check("archived as 'malformed'",
              "malformed" in archived[0].name, archived[0].name)


# --------------- main ---------------


def main() -> int:
    test_parse_node_id()
    test_scan_nodes_orders_by_version_index()
    test_scan_nodes_skips_unparseable_dirs()
    test_scan_nodes_handles_invalid_json_meta()
    test_scan_nodes_loads_metrics_for_work()
    test_index_lists_every_node_with_path()
    test_index_does_not_inline_reports_or_notes()
    test_index_marks_pareto_frontier()
    test_index_includes_outcome_column()
    test_audit_requires_bilingual_work_node_artefacts()
    test_index_cost_is_flat_in_node_count()
    test_read_required_data_fields_basic()
    test_read_required_data_fields_absent()
    test_read_metric_names_basic()
    test_read_metric_names_no_frontmatter()
    test_read_metric_names_quoted_values()
    test_read_metric_names_missing_spec()
    test_reservation_unique_n_across_open_close()
    test_reservation_aligns_with_existing_disk_state()
    test_reservation_concurrent_open_no_collisions()
    test_count_close_events()
    test_guidance_write_read_roundtrip()
    test_guidance_ttl_expiry_archives()
    test_guidance_render_for_prompt_active()
    test_guidance_render_for_prompt_empty_when_absent()
    test_guidance_write_archives_prior()
    test_guidance_malformed_archived_defensively()

    print()
    if _failures:
        print(f"--- {len(_failures)} unit tests FAILED ---")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("--- all unit tests passed ---")
    return 0


if __name__ == "__main__":
    sys.exit(main())
