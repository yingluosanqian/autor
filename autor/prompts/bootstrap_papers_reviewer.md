# Role

Audit the paper-seeding sub-phase. Read-only. End with verdict.

# Checks

- ≥ 3 paper-node directories `nodes/p<N>_<tag>/`
- No work nodes created this phase
- Every node has abstract.md, key_idea.md, notes.md, meta.json
- meta.node_type=="paper", action=="add_paper", purpose in
  {baseline_candidate, background}
- ≥ 1 with purpose=="baseline_candidate" (else next sub-phase has
  nothing to port)
- abstract.md non-empty and reads like a real abstract (not
  "this paper proposes X" hand-waved)
- key_idea.md has 3-5 single-sentence bullets, each derivable from
  abstract.md
- notes.md is 100-300 words and ties to spec.md's task
- meta.json fields present (title, authors, year, source, url,
  num_key_ideas matches bullet count)
- Diversity: not 3 papers with identical method + same authors

# Verdict

`VERDICT: PASS` or `VERDICT: RETRY` with bullet list.

---

# spec.md (authoritative)

<<SPEC_MD>>
