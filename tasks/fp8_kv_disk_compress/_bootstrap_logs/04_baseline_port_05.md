# Review loop log

- completed_at: `2026-04-25T21:15:30+00:00`
- status: `OK`
- worker:   backend=`claude`, session=`eebffb0e-259b-4505-bdc5-764ce636fca6`
- reviewer: backend=`claude`, session=`28b15bba-d7c4-40fc-8514-e4864f414cb9`
- turns: 2

---

## worker — attempt 1 (backend=claude, dur=408.7s, exit=0)

**files_created** (12): `nodes/w10_smoothquant_port/code/README.md`, `nodes/w10_smoothquant_port/code/__pycache__/smoothquant.cpython-312.pyc`, `nodes/w10_smoothquant_port/code/run.py`, `nodes/w10_smoothquant_port/code/smoothquant.py`, `nodes/w10_smoothquant_port/compressed_0.bin`, `nodes/w10_smoothquant_port/compressed_1.bin`, `nodes/w10_smoothquant_port/compressed_2.bin`, `nodes/w10_smoothquant_port/compressed_3.bin`, `nodes/w10_smoothquant_port/meta.json`, `nodes/w10_smoothquant_port/notes.md`, `nodes/w10_smoothquant_port/report.md`, `nodes/w10_smoothquant_port/report_metrics.json`

```
**Paper:** SmoothQuant (Xiao, Lin, Seznec, Wu, Demouth, Han; ICML 2023; arXiv:2211.10438) — only paper from the bootstrap pool not yet ported (p1/p2/p3 are taken by w6/w7/w8/w9; p4_smoothquant was the only remaining option even though purpose=`background`).

**Node:** `w10_smoothquant_port` — single self-contained blob: per-channel α=0.5 rescaling `s_j = max(|x_j|)^0.5`, then symmetric INT4 quantization of the smoothed payload. The per-channel `s` vector lives in-blob as fp16 (replacing the paper's weight-side `diag(s)` absorption, which doesn't exist on a single-tensor task).

**Fidelity tier:** `core-idea` (declared in `meta.json` and `notes.md`). Named mechanism intact end-to-end; weight-side absorption substituted by in-blob metadata; α not externally calibrated (hard-coded to the paper's default 0.5); no per-token variant; no outlier sparsification.

**Observed metrics on `data/kv_truth.pt` (4 GPT-2 KV samples, 3 145 728 elements total):**
- `bytes_per_element = 0.500213623046875` — at the 4-bit floor (B/8 = 0.5) plus 0.0002 from the 24-byte header + 16-byte shape + 128-byte per-channel `s` vector
- `max_abs_err = 1.9468` — *lower* than KVQuant (3.69) and KIVI (3.54); the per-channel rescaling tames heavy-tail worst case
- `mean_abs_err = 0.3791` — worse than KVQuant (0.129) and CacheGen (0.134); the paper-faithful single per-tensor scale on the smoothed payload trails KVQuant's per-channel codebook

**Caveats for the reviewer:** (1) p4_smoothquant is purpose=`background` in the bootstrap pool, not `baseline_candidate` — selected because all three baseline_candidates were already ported and the orchestrator launched another worker. (2) SmoothQuant is fundamentally a matmul-equivalence recipe; this port preserves the rescale-is-lossless invariant by storing `s` in-blob, which is the unavoidable one-sided adaptation flagged in spec sec 8d. (3) Not Pareto-dominant against `w8_cachegen_port` on bytes-or-error; serves as a published reference at the 4-bit no-codebook / no-entropy-coding point.
```

---

## reviewer — attempt 1 (backend=claude, dur=129.8s, exit=0)

```
Audit complete. Summary of findings on `w10_smoothquant_port`:

**Structural** ✓
- Single new node at `nodes/w10_smoothquant_port`
- All required files present: `code/run.py`, `code/smoothquant.py`, `compressed_{0..3}.bin`, `report.md`, `report_metrics.json`, `meta.json`, `notes.md`
- No other node touched

**meta.json** ✓
- `node_type=work`, `action=propose_work`, `version_index=10`, `node_id` matches dir
- `provenance=published_baseline_port` ✓
- `parents` lists `p4_smoothquant` with `relation: implements` (paper exists in pool, though marked `[background]` rather than `[baseline_candidate]` — rationale openly acknowledges and justifies this choice)
- `direction`/`rationale` name SmoothQuant (Xiao et al., ICML 2023)

**report_metrics.json** ✓
- Valid JSON, three required keys, all numeric
- `bytes_per_element=0.5002` for a self-described 4-bit port: ≥ B/8 = 0.5 floor (overhead 168 B = 24 header + 16 shape + 128 fp16 `s` = 2.1e-4 byte/elem above floor — math checks)
- Well below the 0.90/1.50 suspicion thresholds; errors finite & non-zero

**Code** ✓
- `run.py` loads `data/kv_truth.pt`, does not regenerate
- `smoothquant.py` actually implements the paper's mechanism: per-channel `s_j = max(|X_j|)^0.5`, rescale `X·diag(1/s)`, INT4 symmetric quantization of smoothed payload, fp16 `s` carried in-blob to substitute for weight-side absorption (encoder re-quantizes against rounded `s` so decoder sees identical `s`)
- No TODO / placeholder / hardcoded metric values

**notes.md** ✓
- Names authors, venue, arXiv id
- States fidelity tier `core-idea`
- Lists deviations honestly: no weight-side absorption (substituted by in-blob fp16 `s`), no external alpha calibration, per-tensor (not per-token) scale, no outlier sparsification, CPU-only, no layer-wise tuning, single-tensor self-contained blob
- Well over 200 words

**Sanity** ✓
- Numbers materially differ from simple baseline `w5` (1.0001 bpe, 0.0273 mean_abs); the SmoothQuant mechanism is genuinely applied, not degenerated to raw passthrough

VERDICT: PASS
```
