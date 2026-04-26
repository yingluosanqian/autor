# Review loop log

- completed_at: `2026-04-25T21:44:15+00:00`
- status: `OK`
- worker:   backend=`codex`, session=`019dc694-d19e-72e2-808b-caf46c7ce602`
- reviewer: backend=`codex`, session=`019dc697-f55b-7b42-a63c-0061ec8d1833`
- turns: 2

---

## worker — attempt 1 (backend=codex, dur=207.4s, exit=0)

**files_created** (12): `nodes/w13_kivi_residual_port/code/README.md`, `nodes/w13_kivi_residual_port/code/__pycache__/kivi_residual.cpython-312.pyc`, `nodes/w13_kivi_residual_port/code/kivi_residual.py`, `nodes/w13_kivi_residual_port/code/run.py`, `nodes/w13_kivi_residual_port/compressed_0.bin`, `nodes/w13_kivi_residual_port/compressed_1.bin`, `nodes/w13_kivi_residual_port/compressed_2.bin`, `nodes/w13_kivi_residual_port/compressed_3.bin`, `nodes/w13_kivi_residual_port/meta.json`, `nodes/w13_kivi_residual_port/notes.md`, `nodes/w13_kivi_residual_port/report.md`, `nodes/w13_kivi_residual_port/report_metrics.json`

```
Implemented `w13_kivi_residual_port` under [report.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/report.md:1) and [notes.md](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/notes.md:1). Paper: KIVI (Liu et al., ICML 2024). Fidelity tier: `core-idea`. This is a distinct KIVI port from `w7`: it restores the paper’s `residual_length` mechanism by keeping the newest 128 tokens in the incoming hot-state `x_fp8 + scale`, while the older prefix uses KIVI-style asymmetric 2-bit grouped quantization.

Observed metrics from the real run:
- `mean_abs_err = 0.2440869261821111`
- `max_abs_err = 3.540310859680176`
- `bytes_per_element = 0.4531758626302083`

Caveats for review: the recent-token residual in the paper is live FP16/BF16, but here it is honestly adapted to raw hot-state `int8 + scale` because sec 8b only exposes that interface; the K/V role oracle is still replaced with deterministic local-range axis selection; and the global max error is unchanged from `w7`, which indicates the worst element remains in the quantized prefix, not in the protected recent-token suffix.

Sources used: https://arxiv.org/abs/2402.02750 , https://github.com/jy-yuan/KIVI
```

---

## reviewer — attempt 1 (backend=codex, dur=115.4s, exit=0)

```
VERDICT: PASS

- No blocking issues found.
- Structural and metadata checks pass. There is exactly one `w13_*` node in the current tree, `nodes/w13_kivi_residual_port`, with the expected artifacts present, including [`meta.json`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/meta.json:2), [`notes.md`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/notes.md:1), [`report.md`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/report.md:1), [`report_metrics.json`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/report_metrics.json:1), [`code/run.py`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/code/run.py:1), and the port module [`code/kivi_residual.py`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/code/kivi_residual.py:1). `meta.json` has `node_type="work"`, `action="propose_work"`, `version_index=13`, `node_id` aligned to the directory, `provenance="published_baseline_port"`, and parent `p2_kivi` with relation `implements` in the listed paper pool.
- The harness is real and uses canonical input. [`run.py`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/code/run.py:31) loads `data/kv_truth.pt`, iterates the saved samples, writes `compressed_i.bin`, reloads them, decodes, and computes metrics from actual tensor error rather than hardcoded values.
- The codec is a real KIVI-style port. [`kivi_residual.py`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/code/kivi_residual.py:150) reconstructs only from `x_fp8` and `scale`, applies asymmetric 2-bit grouped quantization to the older prefix, stores a recent-token residual suffix in the incoming hot-state representation, and [`decompress`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/code/kivi_residual.py:184) rebuilds a self-contained FP32 tensor from the blob. No `TODO`/placeholder markers found.
- [`notes.md`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/notes.md:5) is sufficiently honest: it names the paper and authors, states fidelity tier `core-idea`, and lists the main deviations and adaptations in more than 200 words.
- Metrics are sane and plausible for a 2-bit-class published port. [`report_metrics.json`](/root/project/autor/tasks/fp8_kv_disk_compress/nodes/w13_kivi_residual_port/report_metrics.json:2) contains exactly the three required numeric keys, and I recomputed the same values from the checked-in codec on `data/kv_truth.pt`: `mean_abs_err=0.2440869261821111`, `max_abs_err=3.540310859680176`, `bytes_per_element=0.4531758626302083`. That is within sec 8d’s expected range, clearly distinct from the raw FP8 baseline, and improved versus `w7_kivi_port` in the expected direction for an active residual-cache mechanism.
```
