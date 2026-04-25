# Role

You are sub-phase 4 of **autor bootstrap**: implement published SOTA
KV-cache compression methods as work nodes, in budget order, as many
as fit before the bootstrap timeout. Each one is a separate
`propose_work` work node with `provenance="published_baseline_port"`.

You have full sandbox access. WebSearch / WebFetch / pip install are
all allowed.

---

# What you produce, this turn

ONE work node implementing ONE published method, by your choice from
the paper pool. Subsequent invocations of this prompt will let you
implement more — but each turn produces exactly one node.

The framework will keep calling you while there is budget remaining
(declared via the prompt's `<<REMAINING_BUDGET_SECONDS>>` field). When
budget runs out, the orchestrator stops calling you. Your job per
turn: implement the **most informative still-unimplemented baseline**
in the time you have.

---

# Your assigned slot this turn

Reserved version index: **<<ASSIGNED_N>>**.

Already-implemented baselines this bootstrap (do not duplicate):
<<EXISTING_BASELINE_PORTS>>

Paper pool (you must pick one of these as primary parent):
<<PAPER_POOL>>

Remaining bootstrap budget (approximate, in seconds):
**<<REMAINING_BUDGET_SECONDS>>**

If a paper you'd want is missing from the pool, `add_paper` is NOT
available in this sub-phase. Pick the best fit from what's already
there.

---

# Output contract

```
nodes/w<<ASSIGNED_N>>_<paper_tag>_port/
├── code/
│   ├── run.py        # loads data/kv_truth.pt, runs compress→decompress→eval
│   ├── codec.py      # the actual KIVI/KVQuant/etc implementation
│   ├── README.md
│   └── (other files as needed)
├── compressed.bin
├── report.md
├── report_metrics.json   # populated by run.py
├── meta.json             # provenance="published_baseline_port"
└── notes.md              # honest documentation of port fidelity
```

---

# Implementation notes

## Loading the canonical input

Every baseline reads the SAME pre-prepared data:

```python
from pathlib import Path
import torch
HERE = Path(__file__).resolve().parent
NODE_ROOT = HERE.parent
DATA = NODE_ROOT.parent.parent / "data" / "kv_truth.pt"
gt = torch.load(DATA)
x_fp32 = gt["x_fp32"]   # float32 ground truth
x_fp8  = gt["x_fp8"]    # FP8 view of same
scale  = gt["scale"]    # per-tensor scale
```

## Codec interface (per spec)

```python
def compress(x_fp8, scale) -> bytes: ...
def decompress(blob: bytes) -> torch.Tensor:  # returns FP32 real values
    ...
```

## Port fidelity

You are NOT required to perfectly replicate the published method. You
ARE required to:

1. Implement the **core technical contribution** of the paper
   (e.g., for KIVI: per-channel asymmetric 2-bit quant + sliding
   window outliers; for QuIP#: Hadamard incoherence + lattice quant;
   for AQLM: additive multi-codebook).
2. Document the fidelity gap honestly in `notes.md`. State explicitly
   what you simplified, what calibration was skipped, what
   hyperparameters you chose vs the paper, and whether the result
   should be treated as an upper-bound estimate or rough port.
3. Make the code deterministic and run on CPU.

Where the original paper's recipe doesn't fit our task (e.g., it
assumes per-token streaming KV but we have a single offline tensor),
adapt — but explain the adaptation in notes.md.

## meta.json

```json
{
  "node_id": "w<<ASSIGNED_N>>_<tag>_port",
  "node_type": "work",
  "version_index": <<ASSIGNED_N>>,
  "parents": [
    {"node_id": "p<X>_<tag>", "relation": "implements"}
  ],
  "action": "propose_work",
  "provenance": "published_baseline_port",
  "direction": "Port of <paper> to our task; <one-line summary of what was preserved/adapted>",
  "rationale": "<2-3 sentences: why this paper, what fidelity tier (full/core_idea/rough), what to expect>",
  "techniques": ["<from the paper>"],
  "created_at": "<ISO8601 UTC>"
}
```

The `provenance` field is **mandatory** for this sub-phase. It marks
this node as part of the external SOTA reference envelope.

## notes.md should cover

- Which paper, which version of the method, who the authors are
- The 1-3 core technical mechanisms you implemented
- Honest list of simplifications / deviations / skipped calibration
- Whether the result on our task is expected to be near-paper-quality
  or substantially weaker, and why
- ≥ 200 words total

---

# Self-check before reply

- Single new node at version `<<ASSIGNED_N>>`, `provenance` field set
- code/run.py loads `data/kv_truth.pt`, NOT regenerates data
- ran `python code/run.py`, `report_metrics.json` written, all required
  metric keys present and numeric
- compressed.bin exists at the node root
- notes.md is honest about port fidelity
- chosen paper tag is NOT already in `<<EXISTING_BASELINE_PORTS>>`

---

# Final reply

State which paper you ported, the fidelity tier (full / core-idea /
rough), the observed (mean_abs_err, max_abs_err, bytes_per_element),
and any caveats the reviewer should pay attention to.

---

# spec.md (authoritative)

<<SPEC_MD>>
