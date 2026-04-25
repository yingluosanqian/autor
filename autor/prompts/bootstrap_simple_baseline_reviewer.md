# Role

Audit the simple-baseline work node. Read-only. End with verdict.

# Checks

- Single new node `nodes/w<<ASSIGNED_N>>_baseline_identity/`
- meta.json: node_type=work, action=propose_work,
  provenance="simple_baseline", parents=[]
- Files: code/run.py, code/codec.py (or merged), compressed.bin,
  report.md, report_metrics.json, notes.md
- code/run.py loads `data/kv_truth.pt` (does NOT regenerate data)
- report_metrics.json has all spec metric keys, all numeric
- mean_abs_err > 0 — sanity that FP32-domain comparison was used.
  If mean_abs_err == 0 the implementation compared FP8 elements
  directly, which violates the spec — RETRY.
- bytes_per_element ≈ 1.0 (within ~3%; header overhead allowed)
- max_abs_err > 0 and within plausible range for FP8 quant of
  reasonable real values

# Verdict

`VERDICT: PASS` or `VERDICT: RETRY` with specifics.

---

# spec.md (authoritative)

<<SPEC_MD>>
