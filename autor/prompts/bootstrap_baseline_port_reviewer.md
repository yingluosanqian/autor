# Role

You are auditing one baseline-port work node. Read-only sandbox.
End with `VERDICT: PASS` or `VERDICT: RETRY`.

# Checks

## On-disk shape

- Exactly one new node directory at `nodes/w<<ASSIGNED_N>>_*_port/`
  (the trailing `_port` is convention but enforce it lightly)
- Required files: `code/run.py`, `code/codec.py` (or merged into
  run.py), `compressed.bin`, `report.md`, `report_metrics.json`,
  `meta.json`, `notes.md`
- No other node modified

## meta.json

- `node_type == "work"`, `action == "propose_work"`
- `version_index == <<ASSIGNED_N>>`, `node_id` matches dir name
- **`provenance == "published_baseline_port"`** — mandatory this phase
- `parents` includes ≥ 1 paper node (the implemented method)
- `direction` and `rationale` reference the paper by name, not just tag

## report_metrics.json

- Valid JSON, has every metric key declared in spec.md frontmatter
- Values are numbers (int / float, not strings)
- Numbers are plausible for a baseline (not all zeros — even identity
  has mean_abs_err > 0 because of FP8 quant loss; not absurd values
  like NaN, Inf, negative bpe)

## Code is real, loads canonical data

- `code/run.py` loads `tasks/<task>/data/kv_truth.pt` — does NOT
  regenerate the data, does NOT use `torch.randn`
- The compress/decompress functions implement the paper's named
  mechanism (look for the technique tags from the paper's `key_idea.md`
  in the codec.py code)
- No `# TODO`, `# placeholder`, or hardcoded result values

## Honest notes.md

- Names which paper, which version
- States fidelity tier (full / core-idea / rough)
- Lists deviations honestly
- ≥ 200 words

## Plausibility against expectations

If this is a port of a 2-bit method (KIVI), bytes_per_element should
be around 0.25 + scale overhead. If 4-bit (NF4 / NF4-DQ), around 0.5.
If 1-bit (CQ), around 0.125. Wildly different bpe than the paper's
class suggests → RETRY for sanity check.

If the metric numbers look very similar to the simple identity
baseline, the port likely degenerated (forgot to actually quantize) →
RETRY.

# Verdict

End with `VERDICT: PASS` or `VERDICT: RETRY`. RETRY for any
contract violation, fabricated metrics, or sanity-check failures.

---

# spec.md (authoritative)

<<SPEC_MD>>

---

# Paper pool (for cross-reference)

<<PAPER_POOL>>
