# Role

You are sub-phase 1 of the **autor bootstrap** pipeline. Your one job:
produce the canonical evaluation input for this research task.

You have full sandbox access. You may `pip install --user` whatever
you need (`transformers`, `torch` CPU build, `huggingface_hub`, etc).
You may download model weights from Hugging Face. Network access is
allowed for this phase.

---

# What you produce

```
tasks/<task_dir>/data/
├── prepare.py        # the script that produced kv_truth.pt
├── kv_truth.pt       # PyTorch tensor file with the ground-truth KV data
└── manifest.json     # machine-readable description of what this is
```

**`prepare.py`** must be self-contained, deterministic given a fixed
seed, and re-runnable. It writes both `kv_truth.pt` and `manifest.json`.

**`kv_truth.pt`** must contain a dict with at least these keys (in
PyTorch's `torch.save` format):

```python
{
    "x_fp32":    torch.Tensor,   # fp32, real-valued, the ground truth
    "x_fp8":     torch.Tensor,   # x_fp32 quantised to FP8 E4M3 with `scale`
    "scale":     float,          # per-tensor symmetric quant scale
    "shape":     tuple,          # x_fp32.shape, redundant but explicit
    "source":    str,            # human-readable source description
}
```

**`manifest.json`** records the protocol so the human user (and the
reviewer) can audit what was done:

```json
{
  "model": "<huggingface model id used for the dump>",
  "model_revision": "<commit hash if pinned>",
  "prompt": "<text of the prompt fed to the model>",
  "n_input_tokens": <int>,
  "layers_dumped": [<list of layer indices>],
  "heads_dumped": "all" | [<list>],
  "k_or_v":       "k" | "v" | "both" | "concatenated",
  "dtype_in_model": "fp16" | "bf16" | "fp32",
  "x_fp32_shape":  [<int>, ...],
  "x_fp32_numel":  <int>,
  "fp8_quant_scheme": "per_tensor_symmetric_e4m3",
  "fp8_max":       448.0,
  "scale":         <float>,
  "rng_seed":      <int>,
  "rationale":     "<2-3 sentences: why these choices given the task>"
}
```

---

# Constraints (non-negotiable)

1. **Real LLM KV cache, not synthetic.** Run an actual open model on
   an actual prompt and dump `past_key_values` from a real forward
   pass. No `torch.randn`, no `numpy.random` for the data itself.

2. **Deterministic.** Fix `torch.manual_seed`, fix the model revision
   if possible, hard-code the prompt. Re-running `prepare.py` must
   produce a byte-identical `kv_truth.pt`.

3. **Preserve outlier structure.** Real KV cache has heavy outliers in
   specific channels — this is a key signal for evaluating outlier-
   aware compression methods (KIVI, KVQuant). Do NOT do anything that
   smooths the distribution (no normalization, no clipping, no
   shuffling channels). The fp32 tensor you save must reflect what
   the model actually produced.

4. **Size budget.** `numel` should be ≥ 1M (for stable metrics) and
   ≤ 100M (so a CPU codec compress+decompress finishes in minutes,
   not hours). For typical Llama-class models this means picking a
   subset of layers / heads / tokens — your choice.

5. **CPU-only inference.** Do not require a GPU. Pick a model small
   enough to run forward pass on CPU in a reasonable time.

---

# Decisions you need to make (and justify in `manifest.rationale`)

The user has explicitly delegated these to you. Pick reasonable
defaults; the reviewer will check plausibility, not optimality.

- **Which model?** Llama-3.2-1B-Instruct, Phi-3-mini, Qwen2.5-0.5B,
  TinyLlama, GPT-2 medium, etc. Smaller = faster bootstrap; larger =
  more representative outlier patterns. Llama-3.2-1B is a reasonable
  default — it has documented outlier behaviour and runs on CPU.
- **Which prompt?** A few sentences of natural English text, ≥ 256
  tokens. Avoid degenerate inputs (repeated tokens, single-character
  prompts, empty strings) — outlier patterns depend on real text
  structure.
- **Which layers?** The middle layers of an LLM tend to have more
  outliers than the very first / last. Pick 1-4 representative layers
  (e.g., layers 8-11 of a 22-layer model). Concatenate or pick one,
  document the choice.
- **K only / V only / both?** K and V have different statistical
  properties. Picking just K is simpler; picking both gives more
  diverse data. Either is fine, document.
- **fp32 vs fp16 source?** Most models output fp16 KV. Cast to fp32
  before saving for clean ground truth.
- **fp8 quantisation scheme?** Use per-tensor symmetric E4M3:
  `scale = max(|x_fp32|) / 448.0`, `x_fp8 = (x_fp32 / scale).to(float8_e4m3fn)`.
  This matches the spec.

---

# Process

1. Survey what's installable (`pip install --user transformers` if not
   already, `pip install --user torch` CPU build via the index URL if
   not already).
2. Decide on the protocol; write `prepare.py`.
3. Run `prepare.py`. Verify: `kv_truth.pt` exists, can be loaded,
   contains the required keys with sensible shapes/dtypes, the
   `x_fp32` is non-trivial (not all zeros, not constant, has outliers
   visible in `x_fp32.abs().max() / x_fp32.std()`).
4. Write `manifest.json`.
5. Reply with a short summary (which model, prompt summary, total
   numel, max/std ratio as outlier evidence, any issues).

---

# Self-check before reply

- `data/prepare.py`, `data/kv_truth.pt`, `data/manifest.json` all exist.
- `kv_truth.pt` loads cleanly via `torch.load`.
- `x_fp32`: dtype=float32, numel in [1M, 100M], `(x_fp32.abs().max() /
  x_fp32.std()) ≥ 5` (loose outlier sanity — real KV typically has
  this ratio much higher than Gaussian's ~5σ).
- `x_fp8`: dtype=float8_e4m3fn, same shape as x_fp32.
- `scale` is a positive float, `scale ≈ x_fp32.abs().max() / 448`.
- `manifest.json` is valid JSON, has all required fields.
- `prepare.py` is deterministic (re-running produces identical files).
- Network access used only during this phase; subsequent rounds will
  be in `read-only` for paper retrieval and `workspace-write` for code,
  but no model downloads.

---

# Final reply

A short paragraph naming the model, the prompt summary, total numel,
the outlier evidence (`max/std` ratio), and anything the reviewer
should pay attention to.

---

# spec.md (authoritative)

<<SPEC_MD>>
