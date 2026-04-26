"""`autor` CLI entry point.

Two subcommands, mirroring Aker's `aker new` / `aker run`:

- `autor new <task_name> "<description>"`
      Create `tasks/<name>/`, run the spec phase if `spec.md` is missing,
      then run the bootstrap phase if no work node is committed yet.
      Idempotent: re-running picks up wherever a prior run stopped.

- `autor run <task_name> --rounds N`
      Run N iterate rounds against an already-bootstrapped task. Each
      round adds exactly one new node (paper or work) to the graph.

Task directories live under `--task-root` (default `./tasks/`).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from autor.infra.backend import ALL_BACKENDS, BACKEND_CLAUDE
from autor.phases import bootstrap, iterate, spec
from autor.state import dashboard, review as review_mod
from autor.state import guidance as guidance_mod
from autor.state.reservation import count_close_events

try:
    from tqdm import tqdm
except ImportError:  # pragma: no cover
    tqdm = None  # type: ignore[assignment]


def _abs_task_dir(task_root: Path, name: str) -> Path:
    return (task_root / name).resolve()


_BINARY_FOR_BACKEND = {"claude": "claude", "codex": "codex"}


def _preflight_backend() -> int:
    """Verify at least one usable backend is on PATH.

    - If `AUTOR_BACKEND` is set, exactly that backend's binary must be present.
    - Otherwise, at least one of `claude` / `codex` must be present (random
      selection picks among installed ones; we don't refuse to run just
      because one is missing).
    """
    forced = os.environ.get("AUTOR_BACKEND", "").strip().lower()
    if forced and forced not in ALL_BACKENDS:
        print(
            f"ERROR: AUTOR_BACKEND={forced!r} is not in the supported set {ALL_BACKENDS}.\n"
            f"       Either unset it or set it to one of those values."
        )
        return 1
    if forced:
        binary = _BINARY_FOR_BACKEND[forced]
        if shutil.which(binary) is None:
            print(
                f"ERROR: AUTOR_BACKEND={forced!r} but `{binary}` not on PATH.\n"
                f"       Install the CLI or unset AUTOR_BACKEND to fall back to "
                f"another backend.\n"
            )
            return 1
        return 0
    # No env override — make sure at least one supported binary is reachable.
    available = [b for b in ALL_BACKENDS if shutil.which(_BINARY_FOR_BACKEND[b])]
    if not available:
        print(
            "ERROR: neither `claude` nor `codex` was found on PATH.\n"
            "       autor needs at least one of them. Install Claude Code\n"
            "       (https://docs.anthropic.com/en/docs/claude-code) or codex,\n"
            "       and optionally set AUTOR_BACKEND=claude|codex to force one.\n"
        )
        return 1
    return 0


def _cmd_new(args: argparse.Namespace) -> int:
    rc = _preflight_backend()
    if rc != 0:
        return rc

    task_root = Path(args.task_root).resolve()
    task_dir = _abs_task_dir(task_root, args.task_name)
    task_dir.mkdir(parents=True, exist_ok=True)

    spec_path = task_dir / "spec.md"
    print(f"task dir: {task_dir}")

    if spec_path.exists():
        print("[spec ] spec.md already present — skipping spec phase")
    else:
        if not args.description:
            print(
                "ERROR: spec.md does not exist and no description was "
                "provided. Pass a description as the third positional "
                "argument so `autor new` can generate spec.md."
            )
            return 1
        print(f"[spec ] generating spec.md from description ({len(args.description)} chars)")
        sr = spec.run(
            task_dir,
            description=args.description,
            model=args.model,
            timeout_sec=args.spec_timeout_sec,
        )
        print(
            f"[spec ] status={sr.status} exit={sr.result.exit_code} "
            f"dur={sr.result.duration_sec:.1f}s"
        )
        if not sr.ok:
            print(f"[spec ] FAILED — inspect {task_dir} for partial output")
            return 2

    missing, errors = bootstrap.audit(task_dir)
    if not missing and not errors:
        print("[boot ] bootstrap already complete — skipping")
        return 0

    print(
        f"[boot ] running multi-phase bootstrap (budget {args.bootstrap_budget_sec/3600:.1f}h)…"
    )
    br = bootstrap.run(
        task_dir,
        max_retries=args.bootstrap_max_retries,
        model=args.model,
        worker_timeout_sec=args.timeout_sec,
        reviewer_timeout_sec=args.timeout_sec,
        total_budget_sec=args.bootstrap_budget_sec,
        enable_reviewer_self_critique=not args.no_reviewer_self_critique,
    )
    print(f"[boot ] overall status={br.status}")
    for sp in br.phases:
        rev = sp.review
        rev_status = rev.status if rev is not None else "n/a"
        rev_attempts = rev.attempts if rev is not None else 0
        nodes = ", ".join(sp.nodes_committed) if sp.nodes_committed else "-"
        print(
            f"[boot ]   sub-phase {sp.name:24} "
            f"status={sp.status:14} review={rev_status:12} "
            f"attempts={rev_attempts} nodes=[{nodes}]"
        )
        if sp.audit_errors:
            for e in sp.audit_errors:
                print(f"[boot ]     audit: {e}")
    # Deviations: surface explicitly so the user can review and accept/reject.
    devs = br.all_deviations
    if devs:
        print()
        print(f"[boot ] ⚠  {len(devs)} declared deviation(s) from spec.md contracts:")
        for sp_name, d in devs:
            print(f"[boot ]   - sub-phase {sp_name}, clause {d.get('clause', '?')!r}")
            print(f"[boot ]     actual:          {d.get('actual', '?')}")
            print(f"[boot ]     reason:          {d.get('reason', '?')}")
            print(f"[boot ]     expected_impact: {d.get('expected_impact', '?')}")
        print(
            "[boot ]   These are recorded by the worker and accepted by the reviewer.\n"
            "[boot ]   Inspect carefully before running iterate; if any deviation is\n"
            "[boot ]   unacceptable, abort and re-run `autor new` with a stricter spec."
        )
    if not br.ok:
        return 3

    print()
    print("[boot ] OK — graph seeded:")
    print(f"  papers: {br.seeded_papers}")
    print(f"  work  : {br.seeded_work}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    rc = _preflight_backend()
    if rc != 0:
        return rc

    task_root = Path(args.task_root).resolve()
    task_dir = _abs_task_dir(task_root, args.task_name)
    if not (task_dir / "spec.md").exists():
        print(f"ERROR: {task_dir}/spec.md not found. Run `autor new {args.task_name} \"...\"` first.")
        return 1
    missing, errors = bootstrap.audit(task_dir)
    if missing or errors:
        print(
            f"ERROR: bootstrap incomplete in {task_dir}: missing={missing} errors={errors}\n"
            f"Re-run `autor new {args.task_name}`."
        )
        return 1

    log_dir = task_dir / "_iterate_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%dT%H%M%S")
    log_file = log_dir / f"run_{ts}.log"
    fh = logging.FileHandler(log_file)
    fh.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.handlers = [fh]
    root.setLevel(getattr(logging, args.log_level.upper(), logging.INFO))

    prior = count_close_events(task_dir)
    total = prior + args.rounds

    print(f"task:    {task_dir.name}")
    print(f"rounds:  {args.rounds} this run; cumulative {prior+1}…{total} of {total}")
    print(f"slots:   {args.parallel} parallel")
    print(f"log:     {log_file}")
    print()

    pbar = None
    if tqdm is not None:
        pbar = tqdm(
            initial=prior,
            total=total,
            unit="round",
            desc=task_dir.name,
            dynamic_ncols=True,
            mininterval=0.5,
        )

    def _on_round(rep) -> None:
        if pbar is not None:
            pbar.update(1)
            postfix = {}
            if rep.ok and rep.new_node_id:
                postfix["last"] = rep.new_node_id
            else:
                postfix["last"] = f"{rep.status}({rep.new_node_id or '-'})"
            wb = (rep.worker_backend or "?")[0]   # 'c' or 'k' or '?'
            rb = (rep.reviewer_backend or "?")[0]
            postfix["backends"] = f"w={wb}/r={rb}"
            pbar.set_postfix(postfix)

    try:
        report = iterate.run(
            task_dir,
            rounds=args.rounds,
            parallel=args.parallel,
            max_retries=args.max_retries,
            model=args.model,
            worker_timeout_sec=args.timeout_sec,
            reviewer_timeout_sec=args.timeout_sec,
            forced_add_paper_period=args.forced_add_paper_period,
            worker_session_min_rounds=args.worker_session_min_rounds,
            worker_session_max_rounds=args.worker_session_max_rounds,
            enable_reviewer_self_critique=not args.no_reviewer_self_critique,
            on_round_done=_on_round,
        )
    finally:
        if pbar is not None:
            pbar.close()

    print()
    print(f"finished: {report.num_ok}/{len(report.rounds)} rounds OK in this session")
    if report.successful_nodes:
        print(f"new nodes  : {', '.join(report.successful_nodes)}")
    # Backend mix observed this run.
    from collections import Counter
    wbc = Counter(r.worker_backend for r in report.rounds if r.worker_backend)
    rbc = Counter(r.reviewer_backend for r in report.rounds if r.reviewer_backend)
    if wbc or rbc:
        print(f"backends   : worker={dict(wbc)}, reviewer={dict(rbc)}")
    print(f"log        : {log_file}")
    print(f"dashboard  : {task_dir / 'dashboard.md'}")
    return 0 if report.num_ok == len(report.rounds) and report.rounds else 2


def _cmd_hint(args: argparse.Namespace) -> int:
    task_root = Path(args.task_root).resolve()
    task_dir = _abs_task_dir(task_root, args.task_name)
    if not task_dir.is_dir():
        print(f"ERROR: task dir {task_dir} does not exist; create it with `autor new` first.")
        return 1

    if args.action == "show":
        g = guidance_mod.read(task_dir)
        if g is None:
            print(f"(no guidance.md at {task_dir})")
            return 0
        current = guidance_mod.count_reservation_opens(task_dir)
        if g.is_expired(current):
            print(
                f"guidance.md is EXPIRED "
                f"(created at open #{g.created_at_open_count}, ttl={g.ttl_rounds}, "
                f"current opens={current}). It will be archived on the next `autor run`."
            )
        else:
            print(
                f"guidance.md ACTIVE "
                f"({g.remaining(current)} of {g.ttl_rounds} round(s) remaining; "
                f"created at {g.created_at})\n"
            )
        print("---")
        print(g.body)
        print("---")
        return 0

    if args.action == "clear":
        dest = guidance_mod.archive(task_dir, reason="manual_clear")
        if dest is None:
            print(f"(no guidance.md to clear at {task_dir})")
            return 0
        print(f"archived: {dest}")
        return 0

    # action == "set"
    body = args.body
    if not body:
        body = sys.stdin.read()
    if not body.strip():
        print("ERROR: empty guidance body — pass text as the positional arg or via stdin.")
        return 1

    g = guidance_mod.write(task_dir, body, ttl_rounds=args.for_rounds)
    print(
        f"wrote {task_dir / 'guidance.md'} "
        f"(active for {g.ttl_rounds} round(s) starting from open #{g.created_at_open_count + 1})\n"
        f"the next `autor run` round will pick it up automatically — no need to "
        f"interrupt a running `autor run`."
    )
    return 0


def _cmd_review(args: argparse.Namespace) -> int:
    task_root = Path(args.task_root).resolve()
    task_dir = _abs_task_dir(task_root, args.task_name)
    if not task_dir.is_dir():
        print(f"ERROR: task dir {task_dir} does not exist.")
        return 1

    report = review_mod.compute_review(task_dir, top_per_category=args.top)
    md = review_mod.render_review_md(report)

    ts = datetime.now().strftime("%Y%m%dT%H%M%S")
    if args.out:
        out_path = Path(args.out).resolve()
    else:
        out_path = task_dir / f"review_{ts}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md)

    total_picks = sum(len(v) for v in report.picks_by_category.values())
    print(f"task:    {report.task_name}")
    print(f"graph:   {report.total_papers} papers, {report.total_works} works")
    print(f"closes:  {report.committed} committed / {report.audit_failed} audit_failed / "
          f"{report.crashed} crashed / {report.bailed} bailed")
    print(f"picks:   {total_picks} total")
    for cat in review_mod._CATEGORY_PRIORITY:
        n = len(report.picks_by_category.get(cat, []))
        if n > 0:
            print(f"           - {cat}: {n}")
    print(f"wrote:   {out_path}")

    if args.json:
        json_path = out_path.with_suffix(".json")
        # Lightweight serialisation
        from dataclasses import asdict
        json_path.write_text(json.dumps({
            "task_name": report.task_name,
            "generated_at": report.generated_at,
            "total_papers": report.total_papers,
            "total_works": report.total_works,
            "committed": report.committed,
            "audit_failed": report.audit_failed,
            "crashed": report.crashed,
            "bailed": report.bailed,
            "metric_names": report.metric_names,
            "metric_directions": report.metric_directions,
            "picks_by_category": {
                cat: [asdict(p) for p in picks]
                for cat, picks in report.picks_by_category.items()
            },
        }, indent=2, ensure_ascii=False))
        print(f"wrote:   {json_path}")

    if args.stdout:
        print()
        print(md)

    return 0


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="autor",
        description="LLM-driven research-graph exploration (work + paper nodes).",
    )
    p.add_argument(
        "--task-root", default="tasks",
        help="directory containing task subdirectories (default: ./tasks)",
    )
    p.add_argument(
        "--model", default=None,
        help="agent model override (default: claude's default)",
    )
    p.add_argument(
        "--timeout-sec", type=float, default=3600.0,
        help="per-session timeout for bootstrap/iterate (default: 3600)",
    )
    p.add_argument(
        "--log-level", default="INFO",
        help="logging level (default: INFO)",
    )

    sub = p.add_subparsers(dest="subcmd", required=True)

    new_p = sub.add_parser(
        "new",
        help="create + spec + bootstrap a research task (idempotent)",
    )
    new_p.add_argument("task_name", help="directory name under --task-root")
    new_p.add_argument(
        "description", nargs="?", default=None,
        help="natural-language research description (required on first run; "
             "ignored if spec.md already exists)",
    )
    new_p.add_argument(
        "--spec-timeout-sec", type=float, default=1800.0,
        help="timeout for the spec-generator call (default: 1800)",
    )
    new_p.add_argument(
        "--bootstrap-max-retries", type=int, default=10,
        help="max worker↔reviewer retries per bootstrap sub-phase (default: 10)",
    )
    new_p.add_argument(
        "--bootstrap-budget-sec", type=float, default=14400.0,
        help="total wall-clock budget for the multi-phase bootstrap, in "
             "seconds (default: 14400 = 4h). Sub-phases 1-3 (data prep, "
             "papers, simple baseline) always run; the SOTA-port loop "
             "(sub-phase 4) stops launching new ports when this budget is "
             "exhausted, but always tries at least 1.",
    )
    new_p.add_argument(
        "--no-reviewer-self-critique", action="store_true",
        help="disable the post-PASS self-critique reviewer turn. By default "
             "every PASS triggers a 'devil's advocate' second turn that may "
             "flip the verdict to RETRY if the reviewer's first answer missed "
             "a concrete issue. Disabling cuts ~1 reviewer turn per round but "
             "loses the safety net against first-answer-bias misses.",
    )
    new_p.set_defaults(func=_cmd_new)

    run_p = sub.add_parser(
        "run", help="iterate the research graph N rounds",
    )
    run_p.add_argument("task_name")
    run_p.add_argument(
        "--rounds", type=int, default=1,
        help="number of iterate rounds (default: 1)",
    )
    run_p.add_argument(
        "--max-retries", type=int, default=10,
        help="max worker↔reviewer retries per round (default: 10)",
    )
    run_p.add_argument(
        "--parallel", type=int, default=5,
        help="number of concurrent slot processes (default: 5; recommended 1-5). "
             "All slots share the same `--rounds` budget. LLM calls and code "
             "execution overlap; reservations are serialised via fcntl. "
             "Pass --parallel 1 for serial (debugging).",
    )
    run_p.add_argument(
        "--forced-add-paper-period", type=int, default=4,
        help="every Nth round (round_index 0, N, 2N, ...) the worker is required "
             "to pick action=add_paper, regardless of what the graph state would "
             "suggest. Keeps the paper pool growing in step with work nodes. "
             "Default 4. Pass 0 to disable.",
    )
    run_p.add_argument(
        "--worker-session-min-rounds", type=int, default=1,
        help="Worker sessions are reused across rounds within their slot. "
             "When a session is born, its lifespan is drawn uniformly from "
             "[min, max] rounds. Smaller = less context carry; larger = more "
             "stuck-in-mental-rut risk. Reviewer sessions are always fresh.",
    )
    run_p.add_argument(
        "--worker-session-max-rounds", type=int, default=5,
        help="Upper bound for the random worker-session lifespan. Pass 1 to "
             "force a fresh worker every round (matches v1 behaviour).",
    )
    run_p.add_argument(
        "--no-reviewer-self-critique", action="store_true",
        help="disable the post-PASS self-critique reviewer turn (see "
             "`autor new --help`). On by default; every reviewer PASS "
             "is challenged with a devil's-advocate prompt that can flip "
             "the verdict to RETRY.",
    )
    run_p.set_defaults(func=_cmd_run)

    hint_p = sub.add_parser(
        "hint",
        help="manage human guidance for a task (TTL'd; auto-expires)",
    )
    hint_p.add_argument("task_name", help="directory name under --task-root")
    hint_p.add_argument(
        "body", nargs="?", default=None,
        help="guidance text (optional; if omitted with --action set, read from stdin)",
    )
    hint_p.add_argument(
        "--action",
        choices=("set", "show", "clear"),
        default="set",
        help="set new guidance (default), show current, or clear it",
    )
    hint_p.add_argument(
        "--for", dest="for_rounds", type=int, default=10,
        help="TTL in rounds for `--action set` (default: 10). After this many "
             "reservation opens the guidance auto-archives.",
    )
    hint_p.set_defaults(func=_cmd_hint)

    review_p = sub.add_parser(
        "review",
        help="curate top picks from the graph for human reading",
    )
    review_p.add_argument("task_name", help="directory name under --task-root")
    review_p.add_argument(
        "--top", type=int, default=5,
        help="max picks per category (default: 5). Categories: pareto, "
             "near_baseline, novelty, outlier, lineage_hub.",
    )
    review_p.add_argument(
        "--out", default=None,
        help="output file path (default: tasks/<name>/review_<ts>.md)",
    )
    review_p.add_argument(
        "--json", action="store_true",
        help="also emit a sibling .json with the structured ReviewReport",
    )
    review_p.add_argument(
        "--stdout", action="store_true",
        help="print the markdown to stdout in addition to writing to file",
    )
    review_p.set_defaults(func=_cmd_review)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
