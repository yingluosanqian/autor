# Role

You are sub-phase 2 of **autor bootstrap**: seed the graph with paper
nodes about the research topic. **Papers only this phase.** Work
nodes (baselines) are produced in subsequent sub-phases.

You have full sandbox access. WebSearch / WebFetch are allowed and
expected.

---

# What you produce

≥ 3 paper nodes under `nodes/p<N>_<tag>/`. Each:

```
nodes/p<N>_<tag>/
├── abstract.md       # the paper's own abstract / TL;DR, verbatim where possible
├── key_idea.md       # 3-5 bullets, each one sentence, each derivable from source
├── meta.json
└── notes.md          # 100-300 words: how this paper relates to spec.md goal,
                      # which work nodes might cite it, caveats
```

**Scope tightened from generic "relevant papers" to: published methods
that could plausibly be implemented as baselines for this task.**
Specifically prefer:

- KV-cache compression / quantization papers (KIVI, KVQuant, Coupled
  Quantization, AQLM-style for KV, etc)
- Vector / product / lattice quantization for tensor compression
- Floating-point compression methods that handle outliers
- LLM-weight quantization papers whose techniques transfer to KV
  (NF4 / QLoRA, QuIP / QuIP#, GPTQ, ...)

You may also include 1-2 papers that are NOT directly portable but
provide useful background (e.g., rate-distortion theory references,
classic compression theory). Mark these with `purpose: "background"`
in meta.json.

---

# meta.json schema

```json
{
  "node_id": "p<N>_<tag>",
  "node_type": "paper",
  "version_index": <N>,
  "parents": [],
  "action": "add_paper",
  "title": "<paper title>",
  "authors": ["<author>"],
  "year": <int>,
  "source": "<arxiv id or url>",
  "url": "<canonical url>",
  "venue": "<conference / journal / blog>",
  "num_key_ideas": <int matching key_idea bullet count>,
  "rationale": "<one short sentence: why this is in the seed set>",
  "techniques": ["<tag>", "<tag>"],
  "purpose": "baseline_candidate" | "background",
  "created_at": "<ISO8601 UTC>"
}
```

Concrete example (do not copy verbatim):

```json
{
  "node_id": "p0_kivi",
  "node_type": "paper",
  "version_index": 0,
  "parents": [],
  "action": "add_paper",
  "title": "KIVI: A Tuning-Free Asymmetric 2bit Quantization for KV Cache",
  "authors": ["Zirui Liu", "Jiayi Yuan", "Hongye Jin", "Shaochen Zhong", ...],
  "year": 2024,
  "source": "arxiv:2402.02750",
  "url": "https://arxiv.org/abs/2402.02750",
  "venue": "ICML 2024",
  "num_key_ideas": 4,
  "rationale": "Per-channel asymmetric 2-bit quant + sliding outlier window — directly portable as a baseline for our task.",
  "techniques": ["per_channel_asymmetric_quant", "sliding_window_outliers", "tuning_free_2bit"],
  "purpose": "baseline_candidate",
  "created_at": "2026-04-26T00:00:00+00:00"
}
```

# Numbering

Use a fresh integer for each node, starting from 0. With 3 papers:

```
nodes/p0_<tagA>/   version_index = 0
nodes/p1_<tagB>/   version_index = 1
nodes/p2_<tagC>/   version_index = 2
```

If `nodes/` already contains paper directories from a prior crashed
bootstrap, leave well-formed ones alone and pick up numbering after
their max version_index. Delete malformed ones (missing files or
broken meta.json) before proceeding.

# Numbering note

`data/` (which already exists from sub-phase 1) is **not** part of the
node version space — it doesn't consume an N.

---

# What if WebSearch / WebFetch fail

Same fallback as before:

1. Try a different query / source.
2. Reduce paper count to whatever you could verify.
3. Bail rather than fabricate. The reviewer will catch hallucinated
   abstracts.

# Self-check before reply

- ≥ 3 paper nodes
- Version indices contiguous starting from the first free integer
- Every node has all required files + meta.json fields
- Each paper's `purpose` is set
- abstract.md is from a verifiable source (URL works, abstract
  matches what's at the URL)
- key_idea.md bullets each derivable from abstract.md

# Final reply

List the paper node_ids and one-line summary of each. Note any
fetch failures.

---

# spec.md (authoritative)

<<SPEC_MD>>
