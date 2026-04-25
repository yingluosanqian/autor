# Role

You are sub-phase 2 of **autor bootstrap**: seed the graph with paper
nodes about the research topic. **Papers only this phase.** Work
nodes are produced in subsequent sub-phases.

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

**Scope guidance**: read `spec.md`'s research question and its
**Published-baseline-port contract** (section 8d). Prefer papers
whose methods are plausibly portable as baselines on this task.
The reviewer will check that ≥ 1 paper carries
`purpose: "baseline_candidate"` so sub-phase 4 has something to port.

You may also include 1-2 papers that are NOT directly portable but
provide useful background for later iterate rounds (theoretical
references, classic prior work). Mark these with `purpose: "background"`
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

---

# Numbering

Use a fresh integer for each node, starting from the next free index.
With three new papers (and assuming `data/` is on disk but nodes/ may
already contain prior committed nodes from a re-run):

```
nodes/p<N>_<tagA>/   version_index = N
nodes/p<N+1>_<tagB>/ version_index = N+1
nodes/p<N+2>_<tagC>/ version_index = N+2
```

Note: `data/` does NOT consume a version index — it lives at the
task-dir level alongside `nodes/`, not inside it.

If `nodes/` already contains paper directories from a prior crashed
bootstrap, leave well-formed ones alone and pick up numbering after
their max version_index. Delete malformed ones (missing files or
broken meta.json) before proceeding.

---

# What if WebSearch / WebFetch fail

1. Try a different query / source.
2. Reduce paper count to whatever you could verify.
3. Bail rather than fabricate. The reviewer will catch hallucinated
   abstracts.

---

# Self-check before reply

- ≥ 3 paper nodes; ≥ 1 with `purpose: "baseline_candidate"`.
- Version indices are contiguous starting from the first free integer.
- Every node has all required files + meta.json fields populated.
- abstract.md is from a verifiable source (URL works, abstract
  matches what's at the URL).
- key_idea.md bullets each derivable from abstract.md.

---

# Final reply

List the paper node_ids and one-line summary of each, indicating
which are `baseline_candidate` vs `background`. Note any fetch
failures.

---

# spec.md (authoritative)

<<SPEC_MD>>
