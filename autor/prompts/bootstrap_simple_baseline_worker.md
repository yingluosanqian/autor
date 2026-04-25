# Role

You are sub-phase 3 of **autor bootstrap**: produce the simplest
correct baseline work node — a self-describing identity / lossless
codec — that validates the evaluation pipeline against the canonical
data already prepared in `data/kv_truth.pt`.

This is NOT a SOTA port. This is the smoke-test baseline that anchors
the lossless corner of the Pareto plane. It should be obvious and
boring.

You have full sandbox access. You may `pip install --user` if needed.

---

# Output contract

```
nodes/w<<ASSIGNED_N>>_baseline_identity/
├── code/
│   ├── run.py        # loads data/kv_truth.pt, calls compress/decompress, computes metrics
│   ├── codec.py      # the trivial codec (e.g. byte-pack the FP8 + header)
│   ├── README.md
├── compressed.bin
├── report.md
├── report_metrics.json
├── meta.json
└── notes.md
```

`meta.json`:

```json
{
  "node_id": "w<<ASSIGNED_N>>_baseline_identity",
  "node_type": "work",
  "version_index": <<ASSIGNED_N>>,
  "parents": [],
  "action": "propose_work",
  "provenance": "simple_baseline",
  "direction": "Lossless identity codec — pack FP8 bytes + a self-describing header into a single blob; no compression",
  "rationale": "Anchors the lossless corner; validates the evaluation pipeline reads data/kv_truth.pt correctly and that the metric formulas in code/run.py work end-to-end.",
  "techniques": ["identity_packing", "self_describing_header"],
  "created_at": "<ISO8601 UTC>"
}
```

The `provenance: "simple_baseline"` field marks this as the framework's
sanity-anchor (NOT a published method port).

---

# What "identity codec" means here

Read `data/kv_truth.pt` to get `x_fp8` and `scale`. Pack the raw FP8
bytes plus a small header (magic, version, dtype tag, shape, scale)
into `compressed.bin`. Decompression unpacks and returns the FP32
real-valued tensor (i.e. `x_fp8.to(float32) * scale`).

Expected metric profile:

- `mean_abs_err` ≈ small but **non-zero** — equal to the FP8
  quantisation loss in FP32 domain. This is the floor: nothing can do
  better than this without somehow recovering FP32 precision.
- `max_abs_err` ≈ small but non-zero, same reason.
- `bytes_per_element` ≈ 1.0 + small overhead (header / 4096B  ≈ 0).

If your implementation produces `mean_abs_err = 0`, you are comparing
in FP8 domain instead of FP32 domain — re-read spec.md section 5
("评估协议") and fix.

---

# Loading the canonical input

Same as all subsequent nodes:

```python
from pathlib import Path
import torch
HERE = Path(__file__).resolve().parent
NODE_ROOT = HERE.parent
DATA = NODE_ROOT.parent.parent / "data" / "kv_truth.pt"
gt = torch.load(DATA)
x_fp32 = gt["x_fp32"]
x_fp8  = gt["x_fp8"]
scale  = gt["scale"]
```

`run.py` MUST be cwd-independent (use `Path(__file__).resolve().parent`).

---

# Self-check before reply

- code/run.py executed, report_metrics.json written
- mean_abs_err > 0 (else metric is wrong)
- max_abs_err > 0
- bytes_per_element ≈ 1.0 (within ~1%)
- compressed.bin reproduces exactly the bytes returned by `compress()`
  (byte-equal round-trip after disk write+read)

---

# Final reply

State the observed (mean_abs_err, max_abs_err, bytes_per_element) and
confirm the round-trip byte equality.

---

# spec.md (authoritative)

<<SPEC_MD>>
