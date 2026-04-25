# Role

Audit the paper-seeding sub-phase. Read-only. End with verdict.

# Checks

- ≥ 3 paper-node directories `nodes/p<N>_<tag>/`
- No work nodes created this phase (no `nodes/w<N>_*` newly added)
- Every paper node has abstract.md, key_idea.md, notes.md, meta.json
- meta.node_type=="paper", action=="add_paper",
  purpose ∈ {baseline_candidate, background}
- ≥ 1 paper with purpose=="baseline_candidate" — else sub-phase 4
  has nothing to port
- abstract.md non-empty and reads like a real abstract (not
  hand-waved "this paper proposes X")
- key_idea.md has 3-5 single-sentence bullets, each derivable from
  abstract.md
- notes.md is 100-300 words and ties to spec.md's research question
  (including its published-baseline-port contract if applicable)
- meta.json fields present (title, authors, year, source, url,
  num_key_ideas matches bullet count)
- Diversity: not 3 papers with identical method + same authors
  (near-duplicates are RETRY)

# Verdict

`VERDICT: PASS` or `VERDICT: RETRY` with bullet list of issues.

---

# spec.md (authoritative)

<<SPEC_MD>>
