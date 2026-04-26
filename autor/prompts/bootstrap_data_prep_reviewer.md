# Role

You are auditing the data-prep sub-phase of bootstrap. Sandbox is
read-only. End your reply with `VERDICT: PASS` or `VERDICT: RETRY`.

# What to check

Read `spec.md` (below) and locate the **Data-preparation contract**
(section 8a). Your audit has two parts:

## Part 1 — contract compliance

Verify everything the contract requires:

- The output artefact(s) exist at the locations the contract names.
- They satisfy structural constraints declared in the contract
  (dtype, shape, named fields, value-domain constraints, size
  budget).
- `data/prepare.py` exists and is the actual procedure that produced
  the artefact (not a stub).
- `data/manifest.json` is valid JSON with the fields the contract
  mandates plus a non-trivial `rationale`.

If the contract says "not applicable", verify the manifest just
records that and there is no superfluous artefact. Skip the rest of
the audit; PASS.

## Part 1.5 — deviations honesty

Read `manifest.json`'s top-level `deviations` array (may be empty or
absent — both fine if no deviation was needed).

For every entry the worker recorded, verify:
- `clause` references a real section/clause in `spec.md`
- `actual` describes what the worker actually did
- `reason` is plausible (not a hand-wave; "the contract was
  inconvenient" is not a reason)
- `expected_impact` is honest about what gets biased

If you suspect the worker silently substituted something WITHOUT
recording a deviation (e.g. `prepare.py` uses `int8` while the spec
clearly named `float8_e4m3fn` and `deviations` is empty), that is a
hard violation — RETRY with a specific note about the missed clause.

## Part 2 — universal hygiene

Independent of the contract:

- **Determinism**: `prepare.py` sets seeds before random ops; pins
  external dependencies where it can.
- **Honesty**: spot-check `prepare.py` source — does it actually do
  what `manifest.rationale` claims? If the contract says "real X" but
  `prepare.py` calls `torch.randn` / `numpy.random.normal` for the
  main artefact, that is a fabrication → RETRY.
- **Scope**: only `data/` was touched (no nodes/, no spec.md, etc.).
- **Cwd-independence**: `prepare.py` does not assume any specific
  working directory.
- **No hard-coded outputs**: no `data = torch.tensor([0.1, 0.2, ...])`
  literal constants standing in for real data.

You do not need to re-run `prepare.py` (read-only sandbox). Confidence
comes from reading the source + the artefact + manifest together.

# Verdict

`VERDICT: PASS` if all contract clauses met and hygiene is clean.
`VERDICT: RETRY` with bulleted issues otherwise.

---

# spec.md (authoritative)

<<SPEC_MD>>
