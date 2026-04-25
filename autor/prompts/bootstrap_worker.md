# Role

You are bootstrapping a research graph for an **autor** task. You read
`spec.md` (below). You then create the seed nodes the iterate phase will
build on.

You have full sandbox access — you may use WebSearch / WebFetch to
retrieve papers and run shell + Python to verify a baseline
implementation.

---

# What you produce

This single session produces ALL of the following on disk under the
current working directory. The framework will audit on-disk shape after
your reply, so the contract below is **non-negotiable**.

## Paper nodes (≥ 3)

Search the open web for at least three relevant papers, technical
reports, or high-quality blog posts that bear directly on the research
question in `spec.md`. They do **not** all need to be peer-reviewed —
arxiv preprints, vendor whitepapers, well-cited blog posts are all
fine. Diversity beats prestige: prefer covering different angles
(survey, baseline method, recent SOTA, contrarian view).

For each paper, pick a short snake_case `<tag>` (e.g.
`smoothquant`, `nf4_blockwise`, `low_rank_kv`) and create:

```
nodes/p<N>_<tag>/
├── abstract.md       # the paper's own abstract, verbatim where
│                     # possible. If you only have a blog post, use
│                     # the post's TL;DR or first paragraph.
├── key_idea.md       # YOUR distillation: 3–5 bullets, each one
│                     # sentence. Each bullet must be findable in the
│                     # source — no hallucinated extrapolation.
├── meta.json
└── notes.md          # 100–300 words on why this paper is in the graph:
                      # what gap it fills relative to spec.md, which
                      # later work nodes will likely cite it, and
                      # caveats (e.g. "results are GPU-specific; CPU
                      # extrapolation is open").
```

`<N>` for each paper is the next free integer in the global counter
(see "Numbering" below).

`meta.json` for a paper node MUST contain (concrete example shown — fill
in real values for your paper, do not copy this verbatim):

```json
{
  "node_id": "p0_smoothquant",
  "node_type": "paper",
  "version_index": 0,
  "parents": [],
  "action": "add_paper",
  "title": "SmoothQuant: Accurate and Efficient Post-Training Quantization for Large Language Models",
  "authors": ["Guangxuan Xiao", "Ji Lin", "Mickael Seznec", "Hao Wu", "Julien Demouth", "Song Han"],
  "year": 2023,
  "source": "arxiv:2211.10438",
  "url": "https://arxiv.org/abs/2211.10438",
  "venue": "ICML 2023",
  "num_key_ideas": 4,
  "rationale": "Establishes the activation-outlier framing that motivates per-channel scaling in KV-cache quantization.",
  "techniques": ["per_channel_quant", "activation_smoothing"],
  "created_at": "2026-04-25T12:00:00+00:00"
}
```

## Baseline work node (exactly 1)

After the paper nodes, create exactly ONE work node implementing the
**simplest correct baseline** that satisfies `spec.md`. Pick a short
tag like `baseline` or `naive_<approach>`.

```
nodes/w<M>_<tag>/
├── code/
│   ├── run.py        # entry point — runs the evaluation harness
│   │                 # described in spec.md section 5 and writes
│   │                 # ../report_metrics.json
│   ├── README.md     # how to run, dependencies, expected runtime
│   └── <other source files as needed>
├── report.md         # the report (see structure below)
├── report_metrics.json   # populated by `python code/run.py`
├── meta.json
└── notes.md          # 100–300 words: what this baseline does, what
                      # design choices were made, what was deliberately
                      # NOT tried (saved for later work nodes).
```

`<M>` is the next free integer AFTER the paper nodes.

### Running it for real

You MUST actually execute `code/run.py` and confirm:

- `report_metrics.json` lands at the **node-root** path
  `nodes/w<M>_<tag>/report_metrics.json` (NOT inside `code/`);
- it is valid JSON and contains exactly the metric keys named in
  `spec.md`'s frontmatter (no extra keys, no missing keys);
- the run finishes with exit code 0;
- numbers in `report.md` match `report_metrics.json` exactly.

Do not "simulate" the run. Do not write placeholder metrics. If the
baseline genuinely cannot run on this machine, reduce its ambition
until it can.

### Environment notes (read before writing code)

- **Pip install is allowed.** If `numpy` / `torch` (CPU build) / any
  other dependency you need is missing, run `pip install --user <pkg>`
  yourself before invoking `code/run.py`. Pin to CPU-only torch with
  `pip install --user torch --index-url https://download.pytorch.org/whl/cpu`
  if torch is missing — the GPU wheels are huge and not needed.
- **`run.py` MUST be cwd-independent.** Do **not** assume the user
  invokes it from any specific directory. Resolve `report_metrics.json`
  relative to the script's own location, e.g.

  ```python
  from pathlib import Path
  HERE = Path(__file__).resolve().parent       # nodes/w<M>_<tag>/code/
  NODE_ROOT = HERE.parent                      # nodes/w<M>_<tag>/
  (NODE_ROOT / "report_metrics.json").write_text(json.dumps(metrics))
  ```

  Same rule for any data files, seeds, or intermediate artefacts the
  script reads or writes.
- **Do NOT touch any other node's directory** while running. Anything
  outside your own `nodes/w<M>_<tag>/` is read-only from your
  perspective. If you need code from a paper / prior work node, copy
  the relevant files into your own `code/` dir; do not import across
  node boundaries (Python's `__pycache__/` writes would taint the
  source dir).
- The framework runs Python 3.9+. Stick to features available there.

### `report.md` structure

```
# <task_name> — w<M>_<tag>

## Problem
2–4 sentences restating the slice of spec.md this work tackles.

## Method
Plain-language description of the baseline. No code blocks longer than
~10 lines; cite `code/run.py` for the rest.

## Setup
- inputs (shape, dtype, seed)
- environment (Python version, package versions, hardware)

## Results
A small table over the metrics from spec.md frontmatter, with the
exact numbers from `report_metrics.json`.

## Takeaways
2–4 bullets: what this baseline shows, what its main weaknesses are,
which directions a future work node should attack first.
```

### `meta.json` for the work node

Concrete example (fill in real values for your baseline):

```json
{
  "node_id": "w3_baseline",
  "node_type": "work",
  "version_index": 3,
  "parents": [
    {"node_id": "p0_smoothquant", "relation": "inspired_by"}
  ],
  "action": "propose_work",
  "direction": "round-trip FP8 → uint8 packed → FP8 with no further compression",
  "rationale": "Simplest viable baseline: trivial encode/decode pair to anchor the trade-off plane and surface where real compression methods improve.",
  "techniques": ["identity_packing", "byte_alignment"],
  "created_at": "2026-04-25T12:00:00+00:00"
}
```

`parents` for the baseline may be `[]` if no specific paper directly
seeds the implementation — but cite at least one if any of the seed
papers is genuinely the source of the approach.

---

# Numbering

Use a fresh integer for each node, starting from 0. For example, with
three papers and one baseline:

```
nodes/p0_smoothquant/  version_index = 0
nodes/p1_nf4_blockwise/version_index = 1
nodes/p2_low_rank_kv/  version_index = 2
nodes/w3_baseline/     version_index = 3
```

Never reuse a number. Never skip one within a single bootstrap.

**If `nodes/` already contains directories from a prior crashed
bootstrap** (the framework is idempotent — you may be re-running after
a failure), inspect what is there first:

- If a node directory has all required files and a valid `meta.json`,
  leave it alone and reuse it; pick up numbering after the highest
  existing version_index.
- If a node directory is half-written (missing files, malformed
  `meta.json`), delete it before proceeding so it doesn't conflict
  with what you create.
- The audit will check that the final state matches the contract; the
  framework does not care whether you re-used or replaced.

---

# Self-check before you reply

Before your final message, verify on disk:

- ≥ 3 paper nodes, exactly 1 work node;
- version indices form a contiguous range from 0 to N-1 with no
  duplicates and no gaps;
- every node has `meta.json` with the right `node_type` and matching
  `version_index`;
- the work node's `report_metrics.json`:
  - is real (you actually executed `code/run.py` to produce it),
  - is valid JSON sitting at the **node-root**, not inside `code/`,
  - its keys are EXACTLY the set of metric names from `spec.md`'s
    frontmatter (no missing key, no extra key);
- every value in `report_metrics.json` is a number (`int` or `float`,
  not a string);
- `report.md`'s `## Results` table contains the same numbers as
  `report_metrics.json`.

If any check fails, fix it before replying.

# What to do if a paper search comes up empty

If WebSearch / WebFetch repeatedly fail to retrieve usable abstracts
(quota, network, tool unavailable, …), DO NOT fabricate paper content.
Better outcomes, in order of preference:

1. Try a different query / source (semanticscholar.org, arxiv.org
   listings, vendor blog posts, NeurIPS / ICLR / ICML proceedings).
2. Reduce the paper count to whatever you could verify and explain in
   your final reply that you fell short of 3.
3. Bail entirely — reply that bootstrap could not complete and the
   reviewer will issue RETRY with the failure mode flagged.

A reviewer can spot hallucinated abstracts and will reject them.

---

# Final reply

Reply with a short summary: list the node_ids you created and the
one-line direction of the baseline. The reviewer will read this plus
the on-disk state and either PASS or RETRY.

---

# spec.md (authoritative)

<<SPEC_MD>>
