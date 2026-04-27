"""End-to-end smoke with a mock AgentSession.

Bypasses the real claude CLI by registering a synthetic backend that
writes the files an obedient worker / reviewer would produce, then runs
each phase's public entry point. Goals:

- spec.run writes spec.md with metric frontmatter
- bootstrap.run audits a graph with ≥3 papers + 1 baseline, regenerates dashboard
- iterate.run can add a paper node, a propose_work node, and a merge_works node;
  audit catches malformed nodes
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

# Make `autor` importable when run from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from autor.infra import backend as backend_mod
from autor.infra.backend import AgentResult
from autor.phases import bootstrap, iterate, spec
from autor.phases.review_loop import (
    VERDICT_REVIEWER_PLACEHOLDER,
    WORKER_FINAL_PLACEHOLDER,
)
from autor.state import dashboard, graph


# ----------------- mock AgentSession -----------------


class MockSession:
    backend = "mock"

    def __init__(self, cwd, sandbox="workspace-write", **_) -> None:
        self.cwd = Path(cwd).resolve()
        self.sandbox = sandbox
        self.session_id = "mock-session"
        self.turn_count = 0
        self.script: list[Callable[[Path, str], str]] = []

    def send(self, prompt: str, timeout_sec=None) -> AgentResult:
        self.turn_count += 1
        if not self.script:
            raise RuntimeError(
                f"MockSession ran out of scripted responses on turn {self.turn_count} "
                f"(sandbox={self.sandbox})"
            )
        action = self.script.pop(0)
        msg = action(self.cwd, prompt)
        return AgentResult(
            ok=True,
            exit_code=0,
            stdout="",
            stderr="",
            final_message=msg,
            duration_sec=0.0,
            backend=self.backend,
            session_id=self.session_id,
        )


def _install_mock_backend(
    worker_script: list[Callable[[Path, str], str]],
    reviewer_script: list[Callable[[Path, str], str]],
):
    """Monkey-patch make_session to return scripted MockSessions.

    The worker / reviewer scripts are SHARED across all sessions
    created during this test (via mutable list reference, not copy).
    This is needed because multi-phase bootstrap creates a fresh
    worker session per sub-phase, but the test wants each successive
    sub-phase to consume the next scripted response.

    Patches the symbol in BOTH `review_loop` (used by the review-loop
    driver) and `iterate` (used by the new worker-session lifecycle
    state). Also resets the parallel-mode pid cache so a previous test
    run's WorkerSessionState doesn't leak into this one.
    """
    sessions = {"worker": None, "reviewer": None, "spec": None}
    # Single shared list per role — every session points at the same
    # underlying list, so `pop(0)` in one session is visible to the next.
    shared_worker_script = list(worker_script)
    shared_reviewer_script = list(reviewer_script)

    def fake_make_session(cwd, *, sandbox="workspace-write", **_):
        s = MockSession(cwd, sandbox=sandbox)
        if sandbox == "danger-full-access":
            s.script = shared_worker_script
            sessions["worker"] = s
        elif sandbox == "read-only":
            s.script = shared_reviewer_script
            sessions["reviewer"] = s
        else:
            s.script = shared_worker_script
            sessions["spec"] = s
        return s

    # Patch every module that captured a copy of make_session at import.
    from autor.phases import iterate as _it_mod, review_loop as _rl_mod
    _rl_mod.make_session = fake_make_session
    _it_mod.make_session = fake_make_session
    # Reset cross-test state.
    _it_mod._PROC_WORKER_STATE.clear()

    return fake_make_session, sessions


# ----------------- helpers that write nodes to disk -----------------


def write_spec(cwd: Path, _prompt: str = "") -> str:
    body = """---
task: fp8_kv_disk_compress
metrics:
  - name: mean_abs_err
    direction: lower
    unit: float
    description: mean elementwise abs error after round-trip
  - name: bytes_per_element
    direction: lower
    unit: bytes
    description: total disk bytes / source FP8 element count
---

# 1. Task name
fp8_kv_disk_compress

# 2. Research question
Compress FP8 KV cache to disk with a precision/size trade-off, then decompress back to FP8.
"""
    (cwd / "spec.md").write_text(body)
    return "TASK: fp8_kv_disk_compress — disk compression with precision/size trade-off"


def write_paper(cwd: Path, n: int, tag: str, title: str = "Demo paper") -> Path:
    nd = cwd / "nodes" / f"p{n}_{tag}"
    nd.mkdir(parents=True, exist_ok=True)
    (nd / "abstract.md").write_text(f"Abstract of {title}.\n")
    (nd / "key_idea.md").write_text(
        "- key idea 1\n- key idea 2\n- key idea 3\n"
    )
    (nd / "notes.md").write_text(
        "This paper is included because it bears on the research question of FP8 KV cache "
        "compression. " * 8
    )
    (nd / "meta.json").write_text(json.dumps({
        "node_id": f"p{n}_{tag}",
        "node_type": "paper",
        "version_index": n,
        "parents": [],
        "action": "add_paper",
        "title": title,
        "authors": ["A. Researcher"],
        "year": 2024,
        "source": f"arxiv:24{n:02d}.0001",
        "url": f"https://arxiv.org/abs/24{n:02d}.0001",
        "venue": "arxiv",
        "num_key_ideas": 3,
        "rationale": "Direct relevance to the trade-off question.",
        "techniques": [tag],
        "created_at": "2026-04-25T00:00:00+00:00",
    }))
    return nd


def write_work(
    cwd: Path,
    n: int,
    tag: str,
    *,
    parents: list[dict] | None = None,
    action: str = "propose_work",
    metrics: dict | None = None,
) -> Path:
    nd = cwd / "nodes" / f"w{n}_{tag}"
    nd.mkdir(parents=True, exist_ok=True)
    (nd / "code").mkdir(exist_ok=True)
    (nd / "code" / "run.py").write_text("print('ran')\n")
    (nd / "code" / "README.md").write_text("how to run\n")
    metrics = metrics or {"mean_abs_err": 0.012, "bytes_per_element": 1.0}
    (nd / "report_metrics.json").write_text(json.dumps(metrics))
    en_report = (
        f"# w{n}_{tag}\n\n## 1. Starting point\nx\n\n## 2. Motivation\ny\n\n"
        f"## 3. Observation\nz\n\n## 4. Method\nq\n\n"
        f"## 5. Results\n{json.dumps(metrics)}\n\n## 6. Takeaways\n- t\n"
    )
    zh_report = (
        f"# w{n}_{tag}\n\n## 1. 起点节点\nx\n\n## 2. 动机\ny\n\n"
        f"## 3. 观察\nz\n\n## 4. 尝试的解决方案\nq\n\n"
        f"## 5. 实验结果\n{json.dumps(metrics)}\n\n## 6. 总结\n- t\n"
    )
    (nd / "report.md").write_text(en_report)
    (nd / "report.zh.md").write_text(zh_report)
    notes_text = (
        "Notes about the design decisions and what was deliberately not tried. " * 6
    )
    (nd / "notes.md").write_text(notes_text)
    (nd / "notes.zh.md").write_text(notes_text)
    (nd / "meta.json").write_text(json.dumps({
        "node_id": f"w{n}_{tag}",
        "node_type": "work",
        "version_index": n,
        "parents": parents or [],
        "action": action,
        "direction": f"experimenting with {tag}",
        "rationale": "This is the simplest variant we can run.",
        "techniques": [tag],
        "created_at": "2026-04-25T00:00:00+00:00",
    }))
    return nd


# ----------------- assertions -----------------


def assert_eq(actual, expected, label: str):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def assert_true(cond: bool, label: str):
    if not cond:
        raise AssertionError(f"{label}: condition was False")


# ----------------- tests -----------------


def test_spec_phase(tmp: Path):
    print("\n[test] spec.run end-to-end")
    fake_make, _ = _install_mock_backend([write_spec], [])
    backend_mod.make_session = fake_make  # patched in the module
    # Also patch the symbol the spec module imported.
    spec.make_session = fake_make
    sr = spec.run(tmp, description="compress FP8 KV cache to disk", timeout_sec=10)
    assert_true(sr.ok, f"spec.run not OK: status={sr.status}")
    assert_true((tmp / "spec.md").is_file(), "spec.md not written")
    assert_true("metrics:" in (tmp / "spec.md").read_text(), "metric frontmatter missing")
    print("  spec.md present with metric frontmatter — OK")
    metric_names = dashboard.read_metric_names(tmp)
    assert_eq(metric_names, ["mean_abs_err", "bytes_per_element"], "metric_names")
    print(f"  read_metric_names → {metric_names}")


def _write_mock_data_artefact(data_dir: Path) -> None:
    """Write the minimum data/ structure the framework's generic audit needs.

    Framework-level audit only checks: data/ exists, data/manifest.json
    is valid JSON with a rationale ≥ 10 chars. Anything task-specific
    (file formats, dtype, shapes) is the LLM-reviewer's job per
    spec.md sec 8a, which we do not exercise in this mock."""
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "manifest.json").write_text(json.dumps({
        "rationale": "mock manifest for unit testing the framework audit only",
    }))


def test_bootstrap_phase(tmp: Path):
    print("\n[test] bootstrap.run multi-phase end-to-end")

    def make_node_metrics(action_provenance: str, mae: float, bpe: float) -> dict:
        return {
            "mean_abs_err": mae,
            "max_abs_err": mae * 4,
            "bytes_per_element": bpe,
        }

    # Sub-phase 1: data prep
    def w_data(cwd: Path, prompt: str) -> str:
        _write_mock_data_artefact(cwd / "data")
        return "data prepared"

    # Sub-phase 2: papers
    def w_papers(cwd: Path, prompt: str) -> str:
        write_paper(cwd, 0, "kivi", "KIVI 2-bit")
        write_paper(cwd, 1, "kvquant", "KVQuant")
        write_paper(cwd, 2, "qlora", "QLoRA NF4")
        # Set purpose=baseline_candidate for at least one
        for n, tag in [(0, "kivi"), (1, "kvquant"), (2, "qlora")]:
            mp = cwd / "nodes" / f"p{n}_{tag}" / "meta.json"
            m = json.loads(mp.read_text())
            m["purpose"] = "baseline_candidate"
            mp.write_text(json.dumps(m))
        return "papers seeded"

    # Sub-phase 3: simple baseline
    def w_simple(cwd: Path, prompt: str) -> str:
        write_work(
            cwd, 3, "baseline_identity",
            parents=[],
            action="propose_work",
            metrics=make_node_metrics("simple", 0.018, 1.0),
        )
        # Set provenance
        mp = cwd / "nodes" / "w3_baseline_identity" / "meta.json"
        m = json.loads(mp.read_text())
        m["provenance"] = "simple_baseline"
        mp.write_text(json.dumps(m))
        # And compressed.bin
        (cwd / "nodes" / "w3_baseline_identity" / "compressed.bin").write_bytes(b"\x00" * 1024)
        return "simple baseline"

    # Sub-phase 4: SOTA port
    def w_port(cwd: Path, prompt: str) -> str:
        write_work(
            cwd, 4, "kivi_port",
            parents=[{"node_id": "p0_kivi", "relation": "implements"}],
            action="propose_work",
            metrics=make_node_metrics("port", 0.04, 0.3),
        )
        mp = cwd / "nodes" / "w4_kivi_port" / "meta.json"
        m = json.loads(mp.read_text())
        m["provenance"] = "published_baseline_port"
        mp.write_text(json.dumps(m))
        (cwd / "nodes" / "w4_kivi_port" / "compressed.bin").write_bytes(b"\x00" * 256)
        return "kivi ported"

    def r_pass(cwd: Path, prompt: str) -> str:
        return "VERDICT: PASS"

    # Each sub-phase runs in its own review_loop, so each gets its own
    # worker session. _install_mock_backend creates a fresh session
    # per make_session call → 4 worker scripts must each be installed
    # at the right time. Easiest: install once with the script being a
    # round-robin over all 4 worker functions; sessions consume from
    # one shared list.
    workers = [w_data, w_papers, w_simple]
    reviewers = [r_pass, r_pass, r_pass]
    fake_make, _ = _install_mock_backend(workers, reviewers)

    # In multi-phase bootstrap, each sub-phase calls make_session twice
    # (worker + reviewer). The mock helper assigns the full script list
    # to every new worker session, but each consumes the script in
    # order → first sub-phase's worker pops w_data, second pops w_papers,
    # third pops w_simple. Reviewer sessions independently pop r_pass.
    br = bootstrap.run(
        tmp, max_retries=3, model=None,
        worker_timeout_sec=10, reviewer_timeout_sec=10,
        enable_reviewer_self_critique=False,
    )
    assert_eq(br.status, "OK", f"bootstrap status (errors={br.audit_errors})")
    print(f"  phases run: {[p.name for p in br.phases]}")
    print(f"  papers={br.seeded_papers}, work={br.seeded_work}")
    assert_true(len(br.seeded_papers) >= 3, "≥3 papers seeded")
    assert_true(len(br.seeded_work) >= 1, "≥1 simple-baseline work node")
    assert_true((tmp / "dashboard.md").is_file(), "dashboard.md regenerated")
    assert_true((tmp / "data" / "manifest.json").is_file(),
                "data/manifest.json exists (framework-level data audit passed)")


def test_bootstrap_audit_catches_missing_metrics(tmp: Path):
    print("\n[test] bootstrap audit catches missing simple-baseline metrics")
    # Reset disk state
    if (tmp / "nodes").exists():
        shutil.rmtree(tmp / "nodes")
    if (tmp / "data").exists():
        shutil.rmtree(tmp / "data")
    write_spec(tmp)
    _write_mock_data_artefact(tmp / "data")
    # 3 papers (one with baseline_candidate purpose)
    for n, tag in [(0, "kivi"), (1, "kvquant"), (2, "qlora")]:
        write_paper(tmp, n, tag)
        mp = tmp / "nodes" / f"p{n}_{tag}" / "meta.json"
        m = json.loads(mp.read_text())
        m["purpose"] = "baseline_candidate"
        mp.write_text(json.dumps(m))
    # Simple baseline node, but missing report_metrics.json
    nd = tmp / "nodes" / "w3_baseline_identity"
    nd.mkdir(parents=True)
    (nd / "code").mkdir()
    (nd / "code" / "run.py").write_text("x")
    (nd / "report.md").write_text("# w3\n")
    (nd / "compressed.bin").write_bytes(b"\x00")
    (nd / "meta.json").write_text(json.dumps({
        "node_id": "w3_baseline_identity", "node_type": "work",
        "version_index": 3, "parents": [], "action": "propose_work",
        "provenance": "simple_baseline",
    }))
    # NB: no report_metrics.json, no SOTA port

    missing, errors = bootstrap.audit(tmp)
    print(f"  audit → missing={missing} errors={errors[:3]}{'…' if len(errors)>3 else ''}")
    assert_true(
        any("report_metrics.json" in e for e in errors),
        "audit should flag missing report_metrics.json",
    )


def test_iterate_round_paper_node(tmp: Path):
    print("\n[test] iterate.run — add_paper round")
    # Fresh state with bootstrap output.
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_paper(tmp, 1, "p1")
    write_paper(tmp, 2, "p2")
    write_work(tmp, 3, "baseline")
    dashboard.regenerate(tmp, metric_names=["mean_abs_err", "bytes_per_element"])

    def worker_turn1(cwd: Path, prompt: str) -> str:
        # Reserved N is in the prompt — pick whatever the prompt says.
        # For deterministic test, we know it'll be 4 (next after 3).
        write_paper(cwd, 4, "newpaper", "Recent SOTA")
        return "Added p4_newpaper."

    def reviewer_turn1(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=2, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    assert_eq(len(rep.rounds), 1, "rounds count")
    rr = rep.rounds[0]
    print(f"  round status={rr.status} new_node={rr.new_node_id} type={rr.new_node_type}")
    if rr.audit_errors:
        print(f"  audit_errors={rr.audit_errors}")
    assert_eq(rr.status, "OK", "round status")
    assert_eq(rr.new_node_id, "p4_newpaper", "new node id")
    assert_eq(rr.new_node_type, "paper", "new node type")


def test_iterate_round_propose_work(tmp: Path):
    print("\n[test] iterate.run — propose_work round")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_paper(tmp, 1, "p1")
    write_paper(tmp, 2, "p2")
    write_work(tmp, 3, "baseline")

    def worker_turn1(cwd: Path, prompt: str) -> str:
        write_work(
            cwd, 4, "smoothquant_impl",
            parents=[
                {"node_id": "p0_p0", "relation": "implements"},
                {"node_id": "w3_baseline", "relation": "extends"},
            ],
            action="propose_work",
            metrics={"mean_abs_err": 0.008, "bytes_per_element": 0.75},
        )
        return "Added w4_smoothquant_impl with mae=0.008 bpe=0.75."

    def reviewer_turn1(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=2, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  round status={rr.status} new_node={rr.new_node_id}")
    if rr.audit_errors:
        print(f"  audit_errors={rr.audit_errors}")
    assert_eq(rr.status, "OK", "round status")
    assert_eq(rr.new_node_type, "work", "type")


def test_iterate_audit_catches_merge_with_one_parent(tmp: Path):
    print("\n[test] iterate audit — merge_works with only 1 work parent should FAIL_AUDIT")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    def worker_turn1(cwd: Path, prompt: str) -> str:
        # Create a malformed merge_works with only 1 work parent.
        write_work(
            cwd, 2, "bogus_merge",
            parents=[{"node_id": "w1_baseline", "relation": "extends"}],
            action="merge_works",
        )
        return "merged."

    def reviewer_turn1(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=2, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  round status={rr.status} audit_errors={rr.audit_errors}")
    assert_eq(rr.status, "FAIL_AUDIT", "expected FAIL_AUDIT")
    assert_true(
        any("merge_works needs ≥2 work parents" in e for e in rr.audit_errors),
        "audit should flag merge_works parent count",
    )


def test_iterate_audit_catches_dangling_parent(tmp: Path):
    print("\n[test] iterate audit — parent that does not exist should FAIL_AUDIT")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    def worker_turn1(cwd: Path, prompt: str) -> str:
        write_work(
            cwd, 2, "with_phantom",
            parents=[{"node_id": "w99_phantom", "relation": "extends"}],
            action="propose_work",
        )
        return "ok"

    def reviewer_turn1(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=2, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  round status={rr.status} audit_errors={rr.audit_errors}")
    assert_eq(rr.status, "FAIL_AUDIT", "expected FAIL_AUDIT")
    assert_true(
        any("not found on disk" in e for e in rr.audit_errors),
        "audit should flag dangling parent",
    )


def test_iterate_review_retry_then_pass(tmp: Path):
    print("\n[test] iterate review_loop — RETRY then PASS")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    def worker_turn1(cwd: Path, prompt: str) -> str:
        # First attempt: write the node but with a malformed metric.
        write_work(
            cwd, 2, "first_try",
            parents=[{"node_id": "w1_baseline", "relation": "extends"}],
            action="propose_work",
            metrics={"mean_abs_err": "wrong"},
        )
        return "wrote w2 (will need fix)"

    def worker_turn2(cwd: Path, prompt: str) -> str:
        # Fix: rewrite report_metrics.json with valid values.
        nd = cwd / "nodes" / "w2_first_try"
        (nd / "report_metrics.json").write_text(
            json.dumps({"mean_abs_err": 0.01, "bytes_per_element": 0.9})
        )
        return "fixed"

    def reviewer_turn1(cwd, prompt) -> str:
        return "metric value not numeric.\nVERDICT: RETRY"

    def reviewer_turn2(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend(
        [worker_turn1, worker_turn2],
        [reviewer_turn1, reviewer_turn2],
    )
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=3, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  round status={rr.status} attempts={rr.review_attempts} new_node={rr.new_node_id}")
    assert_eq(rr.status, "OK", "round status")
    assert_eq(rr.review_attempts, 2, "should have taken 2 review attempts")


def test_iterate_audit_catches_missing_metric_keys(tmp: Path):
    print("\n[test] iterate audit — missing metric keys vs spec frontmatter")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    if (tmp / "guidance.md").exists():
        (tmp / "guidance.md").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    def worker_turn1(cwd: Path, prompt: str) -> str:
        # spec declares mean_abs_err + bytes_per_element. Worker writes
        # only one of them and adds an extra unrelated key.
        write_work(
            cwd, 2, "wrong_keys",
            parents=[{"node_id": "w1_baseline", "relation": "extends"}],
            action="propose_work",
            metrics={"mean_abs_err": 0.005, "completely_other_metric": 42.0},
        )
        return "wrote w2 with wrong key set"

    def reviewer_turn1(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=2, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  round status={rr.status} audit_errors={rr.audit_errors}")
    assert_eq(rr.status, "FAIL_AUDIT", "expected FAIL_AUDIT")
    assert_true(
        any("missing metric keys" in e and "bytes_per_element" in e for e in rr.audit_errors),
        "audit should flag missing bytes_per_element",
    )
    assert_true(
        any("extra keys" in e and "completely_other_metric" in e for e in rr.audit_errors),
        "audit should flag extra completely_other_metric",
    )


def test_iterate_audit_catches_non_numeric_metric(tmp: Path):
    print("\n[test] iterate audit — non-numeric metric value")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    if (tmp / "guidance.md").exists():
        (tmp / "guidance.md").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    def worker_turn1(cwd: Path, prompt: str) -> str:
        write_work(
            cwd, 2, "stringy",
            parents=[{"node_id": "w1_baseline", "relation": "extends"}],
            action="propose_work",
            metrics={"mean_abs_err": "lots", "bytes_per_element": 0.5},
        )
        return "wrote w2"

    def reviewer_turn1(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=2, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  round status={rr.status} audit_errors={rr.audit_errors}")
    assert_eq(rr.status, "FAIL_AUDIT", "expected FAIL_AUDIT")
    assert_true(
        any("not a number" in e for e in rr.audit_errors),
        "audit should flag non-numeric metric",
    )


def test_iterate_audit_catches_multiple_new_nodes(tmp: Path):
    print("\n[test] iterate audit — worker creating two new nodes at same N")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    if (tmp / "guidance.md").exists():
        (tmp / "guidance.md").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    def worker_turn1(cwd: Path, prompt: str) -> str:
        # Reserved N is 2; rogue worker creates BOTH p2 and w2.
        write_paper(cwd, 2, "rogue_paper")
        write_work(
            cwd, 2, "rogue_work",
            parents=[{"node_id": "w1_baseline", "relation": "extends"}],
            action="propose_work",
        )
        return "wrote both p2 and w2"

    def reviewer_turn1(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=2, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  round status={rr.status} audit_errors={rr.audit_errors}")
    assert_eq(rr.status, "FAIL_AUDIT", "expected FAIL_AUDIT")
    assert_true(
        any("multiple new nodes" in e for e in rr.audit_errors),
        "audit should flag multiple new nodes",
    )


def test_audit_snapshot_ignores_pycache(tmp: Path):
    print("\n[test] audit snapshot ignores __pycache__ writes")
    from autor.phases.iterate import _snapshot_node_dir
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    write_paper(tmp, 0, "p0")
    nd = tmp / "nodes" / "p0_p0"
    snap_before = _snapshot_node_dir(nd)
    # Simulate a Python import dropping bytecode into the node.
    pyc_dir = nd / "code" / "__pycache__"
    pyc_dir.mkdir(parents=True, exist_ok=True)
    (pyc_dir / "run.cpython-311.pyc").write_bytes(b"\x00\x01\x02")
    (nd / "extra.pyc").write_bytes(b"\x00\x01\x02")
    snap_after = _snapshot_node_dir(nd)
    assert_eq(snap_before, snap_after, "snapshot must ignore __pycache__ and *.pyc")


def test_iterate_injects_guidance_block(tmp: Path):
    print("\n[test] iterate injects active guidance into worker prompt")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    if (tmp / "guidance.md").exists():
        (tmp / "guidance.md").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    # Set guidance BEFORE the iterate round.
    from autor.state import guidance as guidance_mod
    guidance_mod.write(tmp, "FOCUS_ON_STORAGE_AXIS_PLEASE", ttl_rounds=3)

    captured: dict[str, str] = {}

    def worker_turn1(cwd: Path, prompt: str) -> str:
        captured["worker_prompt"] = prompt
        write_paper(cwd, 2, "extra")
        return "added p2_extra"

    def reviewer_turn1(cwd, prompt) -> str:
        captured["reviewer_prompt"] = prompt
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=2, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  status={rr.status}; worker prompt has guidance? "
          f"{'FOCUS_ON_STORAGE_AXIS_PLEASE' in captured['worker_prompt']}")
    assert_eq(rr.status, "OK", "round status")
    assert_true(
        "FOCUS_ON_STORAGE_AXIS_PLEASE" in captured["worker_prompt"],
        "worker prompt should embed guidance body",
    )
    assert_true(
        "active for" in captured["worker_prompt"],
        "worker prompt should embed TTL header",
    )
    assert_true(
        "FOCUS_ON_STORAGE_AXIS_PLEASE" in captured["reviewer_prompt"],
        "reviewer prompt should also see guidance",
    )


def test_data_prep_audit_rejects_silent_substitution(tmp: Path):
    """If spec frontmatter declares required_data_fields and manifest
    doesn't match (and no matching deviation), audit must reject."""
    print("\n[test] data prep audit hard-checks required_data_fields")
    if (tmp / "data").exists():
        shutil.rmtree(tmp / "data")
    if (tmp / "nodes").exists():
        shutil.rmtree(tmp / "nodes")
    # spec with strict required_data_fields
    (tmp / "spec.md").write_text(
        "---\n"
        "task: x\n"
        "metrics:\n"
        "  - name: m\n"
        "    direction: lower\n"
        "required_data_fields:\n"
        "  dtype: float8_e4m3fn\n"
        "---\n"
        "# Spec\nx\n"
    )
    # manifest with silent INT8 substitution (no deviation)
    (tmp / "data").mkdir()
    (tmp / "data" / "manifest.json").write_text(json.dumps({
        "rationale": "AI silently used int8 because float8 too hard",
        "dtype": "int8",
    }))
    errs = bootstrap._audit_data_prep(tmp)
    print(f"  audit errors: {errs}")
    assert_true(
        any("required_data_fields/dtype" in e for e in errs),
        "audit should reject silent substitution",
    )

    # Now record a deviation — audit should accept
    (tmp / "data" / "manifest.json").write_text(json.dumps({
        "rationale": "AI declared the substitution explicitly",
        "dtype": "int8",
        "deviations": [{
            "clause": "required_data_fields/dtype",
            "actual": "int8",
            "reason": "torch.float8_e4m3fn rounding kernel missing on CPU",
            "expected_impact": "FP8-spacing-specific methods inapplicable",
        }],
    }))
    errs = bootstrap._audit_data_prep(tmp)
    print(f"  audit errors after deviation declared: {errs}")
    assert_true(
        not any("required_data_fields/dtype" in e for e in errs),
        "audit should accept declared deviation",
    )


def test_bootstrap_surfaces_data_deviations(tmp: Path):
    print("\n[test] bootstrap surfaces deviations recorded in manifest.json")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    shutil.rmtree(tmp / "data", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    write_spec(tmp)

    def w_data_with_deviation(cwd, prompt):
        data_dir = cwd / "data"
        data_dir.mkdir(exist_ok=True)
        (data_dir / "manifest.json").write_text(json.dumps({
            "rationale": "mock manifest with one declared deviation",
            "deviations": [
                {
                    "clause": "8a/dtype",
                    "actual": "torch.int8",
                    "reason": "torch CPU lacks float8_e4m3fn rounding",
                    "expected_impact": "FP8 microscaling methods inapplicable",
                }
            ],
        }))
        return "data prepared with declared dtype deviation"

    def w_papers(cwd, prompt):
        for n, tag in [(0, "kivi"), (1, "kvquant"), (2, "qlora")]:
            write_paper(cwd, n, tag)
            mp = cwd / "nodes" / f"p{n}_{tag}" / "meta.json"
            m = json.loads(mp.read_text())
            m["purpose"] = "baseline_candidate"
            mp.write_text(json.dumps(m))
        return "papers seeded"

    def w_simple(cwd, prompt):
        write_work(cwd, 3, "baseline_identity",
                   metrics={"mean_abs_err": 0.018, "bytes_per_element": 1.0})
        mp = cwd / "nodes" / "w3_baseline_identity" / "meta.json"
        m = json.loads(mp.read_text())
        m["provenance"] = "simple_baseline"
        mp.write_text(json.dumps(m))
        (cwd / "nodes" / "w3_baseline_identity" / "compressed.bin").write_bytes(b"\x00" * 64)
        return "simple baseline"

    def w_port(cwd, prompt):
        write_work(cwd, 4, "kivi_port",
                   parents=[{"node_id": "p0_kivi", "relation": "implements"}],
                   metrics={"mean_abs_err": 0.04, "bytes_per_element": 0.3})
        mp = cwd / "nodes" / "w4_kivi_port" / "meta.json"
        m = json.loads(mp.read_text())
        m["provenance"] = "published_baseline_port"
        # add a deviation on the work node too
        m["deviations"] = [{
            "clause": "8d/calibration",
            "actual": "no calibration; used per-block absmax",
            "reason": "paper's calibration corpus not packaged",
            "expected_impact": "may underperform paper-reported metrics",
        }]
        mp.write_text(json.dumps(m))
        (cwd / "nodes" / "w4_kivi_port" / "compressed.bin").write_bytes(b"\x00" * 64)
        return "kivi ported"

    def r_pass(cwd, prompt):
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend(
        [w_data_with_deviation, w_papers, w_simple],
        [r_pass, r_pass, r_pass],
    )
    br = bootstrap.run(
        tmp, max_retries=3, model=None,
        worker_timeout_sec=10, reviewer_timeout_sec=10,
        enable_reviewer_self_critique=False,
    )
    assert_eq(br.status, "OK", f"bootstrap status (errors={br.audit_errors})")
    devs = br.all_deviations
    print(f"  total deviations surfaced: {len(devs)}")
    for sp_name, d in devs:
        print(f"    [{sp_name}] {d['clause']}: {d['actual'][:40]}")
    assert_true(len(devs) >= 1, "should see ≥1 deviation (data_prep)")
    assert_true(
        any(c == "8a/dtype" for _, d in devs for c in [d.get("clause")]),
        "data-prep dtype deviation should surface",
    )


def test_audit_failure_cleans_up_new_node_and_reverts_existing(tmp: Path):
    """When an audit fails, the new node's directory must be removed and
    any 'helpful' file additions a worker made to existing nodes must be
    reverted, so the next round sees a clean graph."""
    print("\n[test] iterate audit failure → cleanup")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    write_paper(tmp, 0, "p_seed", "Seed paper")
    write_work(tmp, 1, "baseline", metrics={"mean_abs_err": 0.01, "bytes_per_element": 1.0})

    # Worker creates a NEW work node at N=2 BUT also helpfully adds a
    # 'notes.md' update to w1_baseline (audit violation), AND its own new
    # node is missing report.zh.md (a hard contract failure).
    def evil_worker(cwd: Path, prompt: str) -> str:
        # Create the new node deliberately incomplete (no report.zh.md)
        nd = cwd / "nodes" / "w2_attempt"
        nd.mkdir(parents=True, exist_ok=True)
        (nd / "code").mkdir(exist_ok=True)
        (nd / "code" / "run.py").write_text("x")
        (nd / "report.md").write_text("# r\n## 5. Results\nx\n")
        (nd / "notes.md").write_text("n")
        (nd / "report_metrics.json").write_text(
            json.dumps({"mean_abs_err": 0.005, "bytes_per_element": 0.5})
        )
        (nd / "meta.json").write_text(json.dumps({
            "node_id": "w2_attempt", "node_type": "work", "version_index": 2,
            "parents": [], "action": "propose_work",
        }))
        # ... and "helpfully" add a file w1_baseline didn't have
        # (the realistic case: worker patching a missing artefact in a
        # parent node — e.g. a missing helper module).
        (cwd / "nodes" / "w1_baseline" / "code" / "helpful_patch.py").write_text(
            "# trying to fix what looks broken\n"
        )
        return "did the thing"

    def reviewer_pass(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([evil_worker], [reviewer_pass])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(
        tmp, rounds=1, max_retries=1, forced_add_paper_period=0,
        worker_session_max_rounds=1, enable_reviewer_self_critique=False,
    )
    rr = rep.rounds[0]
    print(f"  round status={rr.status} audit_errors={rr.audit_errors[:2] if rr.audit_errors else []}")
    assert_eq(rr.status, "FAIL_AUDIT", "expected FAIL_AUDIT")
    # The failing new node must be gone from disk
    assert_true(
        not (tmp / "nodes" / "w2_attempt").exists(),
        "audit-failed node directory should be removed",
    )
    # The helpful patch to w1_baseline must be reverted
    assert_true(
        not (tmp / "nodes" / "w1_baseline" / "code" / "helpful_patch.py").exists(),
        "helpful patch added to existing node should be reverted",
    )
    # The original baseline files must still be intact
    assert_true(
        (tmp / "nodes" / "w1_baseline" / "report.md").is_file(),
        "existing node's original files preserved",
    )


def test_self_critique_flips_pass_to_retry(tmp: Path):
    print("\n[test] reviewer self-critique flips PASS → RETRY when issue found")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    if (tmp / "guidance.md").exists():
        (tmp / "guidance.md").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    def w_first(cwd, prompt):
        write_work(
            cwd, 2, "shaky",
            parents=[{"node_id": "w1_baseline", "relation": "extends"}],
            action="propose_work",
        )
        return "wrote w2_shaky"

    def w_fix(cwd, prompt):
        # Worker fixes — same node, refreshed timestamp
        nd = cwd / "nodes" / "w2_shaky"
        (nd / "report_metrics.json").write_text(
            '{"mean_abs_err": 0.005, "bytes_per_element": 0.6}'
        )
        return "fixed metrics after critique"

    def r_initial_pass(cwd, prompt):
        return "looks fine\nVERDICT: PASS"

    def r_self_critique_flip(cwd, prompt):
        # The self-critique pass finds a problem and flips
        return ("on second look the metrics look stubbed\n"
                "VERDICT: RETRY")

    def r_recheck_pass(cwd, prompt):
        return "fix looks good\nVERDICT: PASS"

    def r_recheck_self_critique_pass(cwd, prompt):
        return "no concrete issue on re-read\nVERDICT: PASS"

    fake_make, _ = _install_mock_backend(
        [w_first, w_fix],
        [r_initial_pass, r_self_critique_flip,
         r_recheck_pass, r_recheck_self_critique_pass],
    )
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(
        tmp, rounds=1, max_retries=3,
        forced_add_paper_period=0, worker_session_max_rounds=1,
        enable_reviewer_self_critique=True,  # explicitly enabled here
    )
    rr = rep.rounds[0]
    print(f"  status={rr.status}, attempts={rr.review_attempts}")
    assert_eq(rr.status, "OK", "round eventually OK after critique-driven fix")
    # 2 reviewer attempts: first attempt PASS→critique flip→fix; second attempt PASS→critique reaffirm
    assert_eq(rr.review_attempts, 2, "expected 2 reviewer attempts after critique flip")


def test_iterate_round_mode_forces_add_paper_at_period(tmp: Path):
    print("\n[test] iterate round mode — forced add_paper at round_index%4==0")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    if (tmp / "guidance.md").exists():
        (tmp / "guidance.md").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    captured: dict[str, str] = {}

    def worker_turn1(cwd: Path, prompt: str) -> str:
        captured["worker_prompt"] = prompt
        # Worker IGNORES the mandate and produces a work node. Audit should fail.
        write_work(
            cwd, 2, "rebel",
            parents=[{"node_id": "w1_baseline", "relation": "extends"}],
            action="propose_work",
        )
        return "ignoring mandate"

    def reviewer_turn1(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    # Force is ON by default (period=4); round_index 0 should be forced.
    rep = iterate.run(tmp, rounds=1, max_retries=2, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  worker_prompt has MANDATORY?: "
          f"{'MANDATORY action this round' in captured['worker_prompt']}")
    print(f"  status={rr.status} audit_errors={rr.audit_errors}")
    assert_true(
        "MANDATORY action this round: `add_paper`" in captured["worker_prompt"],
        "worker prompt should carry MANDATORY directive",
    )
    assert_eq(rr.status, "FAIL_AUDIT", "expected FAIL_AUDIT for ignored mandate")
    assert_true(
        any("required action='add_paper'" in e for e in rr.audit_errors),
        "audit should flag missed add_paper mandate",
    )


def test_iterate_round_mode_period_0_disables(tmp: Path):
    print("\n[test] iterate round mode — period=0 disables forcing")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    if (tmp / "guidance.md").exists():
        (tmp / "guidance.md").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    captured: dict[str, str] = {}

    def worker_turn1(cwd: Path, prompt: str) -> str:
        captured["worker_prompt"] = prompt
        write_work(
            cwd, 2, "free",
            parents=[{"node_id": "w1_baseline", "relation": "extends"}],
            action="propose_work",
        )
        return "free choice"

    def reviewer_turn1(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=2, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  worker_prompt has Free choice?: "
          f"{'Free choice this round' in captured['worker_prompt']}")
    print(f"  status={rr.status}")
    assert_true(
        "Free choice this round" in captured["worker_prompt"],
        "with period=0, prompt should say Free choice",
    )
    assert_eq(rr.status, "OK", "with period=0, propose_work should commit")


def test_iterate_audit_catches_existing_node_mutation(tmp: Path):
    print("\n[test] iterate audit — modifying an existing node should FAIL_AUDIT")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    if (tmp / "_reservations.jsonl").exists():
        (tmp / "_reservations.jsonl").unlink()
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline")

    def worker_turn1(cwd: Path, prompt: str) -> str:
        # Create a valid new node …
        write_work(
            cwd, 2, "good_new",
            parents=[{"node_id": "w1_baseline", "relation": "extends"}],
            action="propose_work",
        )
        # … but ALSO illegally rewrite an existing node's report.md.
        (cwd / "nodes" / "w1_baseline" / "report.md").write_text("MUTATED")
        return "wrote w2 and overwrote w1"

    def reviewer_turn1(cwd, prompt) -> str:
        return "VERDICT: PASS"

    fake_make, _ = _install_mock_backend([worker_turn1], [reviewer_turn1])
    from autor.phases import review_loop as rl
    rl.make_session = fake_make

    rep = iterate.run(tmp, rounds=1, max_retries=2, forced_add_paper_period=0, worker_session_max_rounds=1, enable_reviewer_self_critique=False)
    rr = rep.rounds[0]
    print(f"  round status={rr.status} audit_errors={rr.audit_errors}")
    assert_eq(rr.status, "FAIL_AUDIT", "expected FAIL_AUDIT")
    assert_true(
        any("w1_baseline" in e and "modified during round" in e for e in rr.audit_errors),
        "audit should flag w1_baseline mutation",
    )


def test_dashboard_renders_metrics(tmp: Path):
    print("\n[test] dashboard renders metric columns + lineage")
    shutil.rmtree(tmp / "nodes", ignore_errors=True)
    write_spec(tmp)
    write_paper(tmp, 0, "p0")
    write_work(tmp, 1, "baseline", metrics={"mean_abs_err": 0.012, "bytes_per_element": 1.0})
    write_work(
        tmp, 2, "improved",
        parents=[{"node_id": "w1_baseline", "relation": "extends"}],
        metrics={"mean_abs_err": 0.008, "bytes_per_element": 0.6},
    )
    dashboard.regenerate(tmp, metric_names=["mean_abs_err", "bytes_per_element"])
    txt = (tmp / "dashboard.md").read_text()
    assert_true("0.012" in txt, "baseline mae missing from dashboard")
    assert_true("0.008" in txt, "improved mae missing from dashboard")
    assert_true("w1_baseline` → `w2_improved" in txt, "lineage edge missing")
    print("  dashboard contains metrics + lineage — OK")


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        try:
            test_spec_phase(tmp)
            test_bootstrap_phase(tmp)
            test_bootstrap_audit_catches_missing_metrics(tmp)
            test_iterate_round_paper_node(tmp)
            test_iterate_round_propose_work(tmp)
            test_iterate_audit_catches_merge_with_one_parent(tmp)
            test_iterate_audit_catches_dangling_parent(tmp)
            test_data_prep_audit_rejects_silent_substitution(tmp)
            test_bootstrap_surfaces_data_deviations(tmp)
            test_self_critique_flips_pass_to_retry(tmp)
            test_audit_failure_cleans_up_new_node_and_reverts_existing(tmp)
            test_iterate_round_mode_forces_add_paper_at_period(tmp)
            test_iterate_round_mode_period_0_disables(tmp)
            test_iterate_audit_catches_missing_metric_keys(tmp)
            test_iterate_audit_catches_non_numeric_metric(tmp)
            test_iterate_audit_catches_multiple_new_nodes(tmp)
            test_audit_snapshot_ignores_pycache(tmp)
            test_iterate_injects_guidance_block(tmp)
            test_iterate_audit_catches_existing_node_mutation(tmp)
            test_iterate_review_retry_then_pass(tmp)
            test_dashboard_renders_metrics(tmp)
        except AssertionError as e:
            print(f"\nFAIL: {e}")
            return 1
    print("\n--- all e2e mock tests passed ---")
    return 0


if __name__ == "__main__":
    sys.exit(main())
