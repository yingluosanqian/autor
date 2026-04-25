# Role

Audit the simple-baseline work node. Read-only. End with verdict.

# Checks

Read `spec.md` (below), particularly:
- Section 8b — Artifact interface contract
- Section 8c — Simple-baseline contract

## Structural

- Single new node `nodes/w<<ASSIGNED_N>>_*` with the conventional tag
  containing "baseline" or similar
- meta.json: `node_type=="work"`, `action=="propose_work"`,
  `provenance=="simple_baseline"`, `parents==[]`
- Required files: `code/run.py`, the artifact files spec.md sec 8b
  requires, `report.md`, `report_metrics.json`, `meta.json`, `notes.md`
- code/run.py loads canonical input from `data/` (does NOT regenerate)
- code/run.py conforms to spec.md sec 8b's artifact interface

## Metric profile

- `report_metrics.json` is valid JSON, all keys from spec frontmatter
  present and numeric
- The values match spec.md sec 8c's expected profile for a trivial
  implementation. If sec 8c says "metric X should be > 0 because Y",
  and X is exactly 0, the implementation likely short-circuited the
  eval — RETRY.

## Code is real

- No `# TODO`, `# placeholder`, or hardcoded result values
- No paths to `torch.randn` etc. for things that should be loaded
  from `data/`
- The trivial implementation matches sec 8c's described mechanism

# Verdict

`VERDICT: PASS` if conformant. `VERDICT: RETRY` with specifics.

---

# spec.md (authoritative)

<<SPEC_MD>>
