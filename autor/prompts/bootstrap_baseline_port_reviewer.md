# Role

Audit one baseline-port work node. Read-only. End with verdict.

# Checks

Read `spec.md` (below), particularly:
- Section 8b — Artifact interface contract
- Section 8d — Published-baseline-port contract

## Structural

- Exactly one new node at `nodes/w<<ASSIGNED_N>>_*` (typically
  ending `_port`)
- Required files: `code/run.py`, port implementation module(s),
  artifact files spec sec 8b requires, `report.md`,
  `report_metrics.json`, `meta.json`, `notes.md`
- No other node modified

## meta.json

- `node_type=="work"`, `action=="propose_work"`
- `version_index==<<ASSIGNED_N>>`, `node_id` matches dir name
- **`provenance=="published_baseline_port"`** — mandatory this phase
- `parents` includes ≥ 1 paper node (the implemented method) with
  relation `"implements"`; that paper exists in `<<PAPER_POOL>>`
- `direction` and `rationale` reference the paper by name

## report_metrics.json

- Valid JSON, all keys from spec frontmatter present and numeric
- Values plausible per spec sec 8d's expected ranges for this
  method's bit-width / class — wildly different from sec 8d's
  prediction → RETRY for sanity check

## Code is real

- `code/run.py` loads canonical input from `data/`, does NOT
  regenerate
- Port implementation actually executes the paper's named mechanism
  (cross-check against the paper node's `key_idea.md` techniques)
- No `# TODO`, `# placeholder`, hardcoded result values

## Honest notes.md

- Names paper + authors + version
- States fidelity tier (full / core-idea / rough)
- Lists deviations and adaptations honestly
- ≥ 200 words

## Sanity

- If metric values look indistinguishable from the simple baseline,
  the port likely degenerated (forgot to apply the paper's mechanism)
  → RETRY

# Verdict

`VERDICT: PASS` or `VERDICT: RETRY` with bulleted issues.

---

# spec.md (authoritative)

<<SPEC_MD>>

---

# Paper pool (for cross-reference)

<<PAPER_POOL>>
