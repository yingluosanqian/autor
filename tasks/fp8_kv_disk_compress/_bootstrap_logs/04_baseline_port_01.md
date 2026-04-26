# Review loop log

- completed_at: `2026-04-25T20:38:59+00:00`
- status: `OK`
- worker:   backend=`claude`, session=`21954d4f-697e-4b17-9dbd-ffd89b25699a`
- reviewer: backend=`claude`, session=`3db78b96-83f3-4e7d-8b10-54ca51c501a2`
- turns: 2

---

## worker — attempt 1 (backend=claude, dur=749.2s, exit=0)

**files_created** (12): `nodes/w6_kvquant_port/code/README.md`, `nodes/w6_kvquant_port/code/__pycache__/kvquant.cpython-312.pyc`, `nodes/w6_kvquant_port/code/kvquant.py`, `nodes/w6_kvquant_port/code/run.py`, `nodes/w6_kvquant_port/compressed_0.bin`, `nodes/w6_kvquant_port/compressed_1.bin`, `nodes/w6_kvquant_port/compressed_2.bin`, `nodes/w6_kvquant_port/compressed_3.bin`, `nodes/w6_kvquant_port/meta.json`, `nodes/w6_kvquant_port/notes.md`, `nodes/w6_kvquant_port/report.md`, `nodes/w6_kvquant_port/report_metrics.json`

```
Done. Reviewer summary:

**Paper**: KVQuant (Hooper et al., NeurIPS 2024, arXiv:2401.18079).

**Fidelity tier**: `core-idea`. Implements three named mechanisms — per-channel quantization (last-dim, C=64), non-uniform 4-bit codebook (16 entries/channel, quantile init + 4 Lloyd-Max iters), and per-channel dense+sparse outlier separation (top 2% as uint32 row + fp16 value pairs). Omitted: pre-RoPE key rewriting, Q-Norm, sensitivity-weighted nF4 calibration — none portable through the spec sec 8b interface.

**Metrics** (from actual `run.py` execution on `kv_truth.pt`):
- `mean_abs_err = 0.1289`
- `max_abs_err = 3.688`
- `bytes_per_element = 0.6223`

**Sec 8d plausibility**: claims 4-bit dense payload, so floor `B/8 = 0.5` (✓ 0.62 ≥ 0.5), under the 0.90 suspect line (✓), under the 1.50 fail line (✓), neither error metric is zero (✓ no free-lunch).

**Caveats**:
- 2% sparse fraction (vs the paper's ~1%) was needed because GPT-2 raw KV in `kv_truth.pt` carries heavier per-channel tails than the paper's post-RoPE LLaMA: layer-3 key 99th-percentile abs ≈ 12.6 vs absmax ≈ 26. Documented in `notes.md` per sec 8d adaptation rules.
- Pareto-wise this saves ~0.38 bytes/element vs `w5_baseline_fp8raw` (1.0004 → 0.6223) but costs ~+0.10 mean abs err and a much larger max abs err — the expected 4-bit trade-off, with no calibration available to recover the paper's perplexity quality.
- Codec is fully deterministic, CPU-only, no networking, no sidecar files; each blob is independently decodable.
```

---

## reviewer — attempt 1 (backend=claude, dur=93.1s, exit=0)

```
## Audit summary — `w6_kvquant_port`

**Structural**
- Single new node `nodes/w6_kvquant_port` ending in `_port` ✓
- All required files present: `code/run.py`, `code/kvquant.py`, `compressed_{0..3}.bin`, `report.md`, `report_metrics.json`, `meta.json`, `notes.md` ✓
- No other node modified (working tree clean against HEAD) ✓

**meta.json**
- `node_type=work`, `action=propose_work`, `version_index=6`, `node_id=w6_kvquant_port` ✓
- `provenance=published_baseline_port` ✓
- Parents include `p1_kvquant` with `relation=implements`; paper exists in pool ✓
- `direction`/`rationale` reference KVQuant by name + venue ✓

**report_metrics.json**
- Valid JSON, 3 spec keys, all numeric ✓
- `bytes_per_element=0.6223` — within 4-bit envelope (≥B/8=0.5, <0.90 suspect, <1.50 fail) ✓
- `mean_abs_err=0.1289`, `max_abs_err=3.688` — finite, non-zero, distinct from baseline ✓

**Code is real**
- `run.py` loads `data/kv_truth.pt` with no regeneration; per-sample compress→write→read→assert→decompress ✓
- `kvquant.py` implements three named mechanisms from p1's `key_idea.md`: per-channel quantization, non-uniform (Lloyd-Max) codebook, per-vector dense-and-sparse outlier separation ✓
- No TODOs, no hardcoded results; codebook + sparse pairs + nibble-packed indices serialized into a single self-contained blob with full metadata ✓

**notes.md**
- Names paper, all authors, NeurIPS 2024, arXiv ID ✓
- Fidelity tier explicitly `core-idea` ✓
- Honest deviations: pre-RoPE omitted, Q-Norm omitted, sensitivity-weighted nF4 → on-canonical Lloyd-Max, sparse fraction bumped 1%→2%, fp16 codebook, uint32 sparse indices ✓
- Substantially over 200 words ✓

**Sanity vs simple baseline**
- w5 reports (0.0273, 0.1025, 1.00004); this port reports (0.1289, 3.688, 0.6223) — codec actually applies the paper's mechanism (lossy 4-bit codec trades error for 38% bytes savings); not degenerate ✓

`VERDICT: PASS`
```
