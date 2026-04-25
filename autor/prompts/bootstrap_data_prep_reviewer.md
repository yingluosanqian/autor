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
