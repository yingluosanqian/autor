# Review loop log

- completed_at: `2026-04-25T20:52:19+00:00`
- status: `OK`
- worker:   backend=`claude`, session=`9e47d93e-2026-4fa3-9e4b-7a54fac805cb`
- reviewer: backend=`claude`, session=`1a95ef62-9646-4ac2-b87a-689c4b4243d7`
- turns: 2

---

## worker — attempt 1 (backend=claude, dur=695.3s, exit=0)

**files_created** (12): `nodes/w7_kivi_port/code/README.md`, `nodes/w7_kivi_port/code/__pycache__/kivi.cpython-312.pyc`, `nodes/w7_kivi_port/code/kivi.py`, `nodes/w7_kivi_port/code/run.py`, `nodes/w7_kivi_port/compressed_0.bin`, `nodes/w7_kivi_port/compressed_1.bin`, `nodes/w7_kivi_port/compressed_2.bin`, `nodes/w7_kivi_port/compressed_3.bin`, `nodes/w7_kivi_port/meta.json`, `nodes/w7_kivi_port/notes.md`, `nodes/w7_kivi_port/report.md`, `nodes/w7_kivi_port/report_metrics.json`

```
Everything's in place and reproducible.

## Summary for reviewer

**Paper ported:** KIVI (Liu et al., ICML 2024, arXiv:2402.02750) — tuning-free asymmetric **2-bit** KV cache quantization with axis-asymmetric grouping.

**Fidelity tier:** `core-idea`. The two named compressor mechanisms (asymmetric 2-bit per group of 32; axis-asymmetric grouping by per-axis statistics) are implemented inside a single self-contained CPU blob. Omitted: KIVI's sliding-window FP16 residual at attention time and fused CUDA dequant kernels (orthogonal to a disk codec); the `kv_kind` oracle for axis selection (sec 8b's anonymous-tensor interface doesn't expose it) is replaced with a deterministic intra-group-range minimization on the canonical input — sec 8d's allowed adaptation.

**Observed metrics on `kv_truth.pt` (4 samples, 3,145,728 elements):**
- `mean_abs_err = 0.2731`
- `max_abs_err = 3.5403`
- `bytes_per_element = 0.3751`

**Pareto position (vs prior nodes):**
| node              | mean_abs | max_abs | bytes/elem | bit class |
|-------------------|---------:|--------:|-----------:|-----------|
| w5_baseline_fp8raw| 0.0273   | 0.1025  | 1.0000     | 8 (fp8)   |
| w6_kvquant_port   | 0.1289   | 3.6877  | 0.6223     | 4         |
| **w7_kivi_port**  | **0.2731**| **3.5403** | **0.3751** | **2**     |

A genuinely distinct Pareto point: lowest bit class so far, ~−0.25 bytes/elem vs KVQuant in exchange for ~+0.14 mean abs error. Sec 8d plausibility checks all pass (`B/8 = 0.25` floor satisfied, `0.90` suspicion ceiling not tripped, errors non-zero, beats raw fp8 on bytes).

**Caveats for reviewer:**
1. The auto-detector picks `mode=0` (per-channel) for **all four** samples, including the two values. This is a metric-domain mismatch with the paper, not a bug: KIVI's "per-token for values" guidance is motivated by downstream task quality (perplexity), while our task scores local FP32 reconstruction error, where per-channel grouping wins on this canonical input. The intra-group-range table in `notes.md` confirms per-channel is Pareto-better on every sample.
2. `max_abs_err ≈ 3.54` is intrinsic to uniform 2-bit on a distribution with channel-localized outliers (range/6 ≈ 1.1 lower bound per heavy-tail group). KVQuant's non-uniform codebook + sparse outliers mitigates this; a future iterate could combine KIVI's 2-bit asymmetric mechanism with sparse-outlier offloading at a Pareto-cheaper budget.
```

---

## reviewer — attempt 1 (backend=claude, dur=104.0s, exit=0)

```
All checks pass. Summary of audit findings for `w7_kivi_port`:

**Structural** ✓
- Single new node `nodes/w7_kivi_port/` (ends `_port`)
- All required files present: `code/run.py`, `code/kivi.py`, `compressed_{0..3}.bin`, `report.md`, `report_metrics.json`, `meta.json`, `notes.md`

**meta.json** ✓
- `node_type=work`, `action=propose_work`, `version_index=7`, `node_id=w7_kivi_port`
- `provenance=published_baseline_port`
- `parents` lists `p2_kivi` with `relation=implements`; p2_kivi exists in pool
- `direction`/`rationale` reference KIVI by name and explain the bit-class slot vs w6

**report_metrics.json** ✓
- Valid JSON, exactly the 3 spec keys, all finite numeric
- `(mean=0.2731, max=3.5403, bpe=0.3751)`
- 2-bit class: `B/8=0.25 ≤ 0.3751 ≤ 0.90` (well inside sec 8d's "good 2-bit port" envelope); not free-lunch zero
- Bookkeeping: `4×294952 / (4×786432) = 0.37505…` exactly matches reported `bytes_per_element`; payload `0.25` + per-group fp16 (scale,zp) `4B/32=0.125` ≈ `0.375` ✓

**Code is real** ✓
- `run.py` loads canonical `data/kv_truth.pt`, asserts blob round-trip, no regeneration
- `kivi.py` implements all three named p2_kivi mechanisms: asymmetric 2-bit per-group quant with per-group `(scale, zp)`; axis-asymmetric grouping (mode 0/1) chosen at encode time; tuning-free, group_size=32 (paper default)
- No TODOs/placeholders/hardcoded results

**notes.md** ✓
- Names paper + 8 authors + ICML 2024 + arXiv:2402.02750
- Declares fidelity tier `core-idea` honestly
- Discloses deviations openly: kv_kind oracle replaced with deterministic intra-group-range detector (allowed under sec 8d), sliding-window FP16 residual omitted, fused CUDA kernels omitted; explicitly notes the detector picks per-channel for *all* samples including values and explains why (FP32-error metric ≠ KIVI's perplexity motivation) — exemplary honesty
- ~700+ words, well past 200

**Sanity** ✓
- Distinct from w5 baseline (`0.0273/0.1025/1.0000`): bpe drops 0.625, error rises ~10× — the 2-bit mechanism is clearly active, not a degenerate copy

VERDICT: PASS
```
