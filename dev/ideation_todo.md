# Ideation-mechanism TODO (parked)

## Source

A separate Claude-with-voice conversation about how to design an
AI-ideation tool. The other side proposed a structural-diagnosis +
differential-hypothesis pipeline that doesn't match autor's current
"propose_work writes code, runs it, reports metrics" loop. **User
explicit caveat: not all of these suggestions are obviously good.**
Recorded here so we don't lose them, not committed to.

## The frame the other side argued

- "AI doesn't generate ideas, it produces fluent post-hoc narratives
  that look like the structure of an idea." → today's autor
  `report.md` template (problem / method / setup / results / takeaways)
  may be exactly the post-hoc-narrative shape it warned about.
- "Discriminator is harder than generator. If you can only invest in
  one, build the critic." → autor's reviewer is contract-only; it
  never says "this idea is plausible-but-banal, RETRY".
- "Don't use a single structural decomposition; multiple structures
  in parallel surface different failure clusters." → autor today has
  one lens (the spec.md metric axes).
- "Force mutually-exclusive hypotheses + differential tests." → autor
  today has single-line proposals.
- "Failure reports' quality caps everything downstream." → autor's
  report.md is free-form prose; no schema for failure samples /
  per-shape breakdown / comparison tables.

## Concrete proposals, with our take

| # | Proposal | Honest take |
|---|---|---|
| 1 | Two-stage iterate prompt: Stage A = structural diagnosis (3 decompositions, gap map). Stage B = hypothesis-driven proposal (≥3 mutually-exclusive hypotheses + differential test design + implementation). | Plausible. Risk: doubles token cost per round; the Stage A "explanatory fit" judgement may be too vague for the model to do reliably. Worth trying as an opt-in mode (e.g. `--mode=hypothesis-driven`) before making default. |
| 2 | Add a novelty critic that scans aggregated `techniques` tags + flags plausible-but-banal ideas. | Already partly aligned with our existing diversity preference + forced-add-paper-period work. Would need to define "banal" rigorously enough to enforce in audit. Risk: false positives kill genuinely-incremental work that *should* be done. |
| 3 | Show worker a `techniques` frequency ledger in the graph summary. | Cheap. Almost certainly an improvement. Already on our internal list. |
| 4 | Outlier-favouring sampling: run N parallel workers per round, surface ideas that only 1 of N reached. | Interesting but expensive. Also: in a research setting we don't have ground truth for whether the outlier is genius or noise; needs a stronger critic to filter. Speculative. |
| 5 | Strict failure-report schema (error samples + indicator decomposition + comparison tables) so downstream rounds can chain off it. | Right direction, but requires re-engineering report.md and may be specific to certain task types. Defer until we have multiple example tasks to generalise from. |
| 6 | Make the prompt itself a search variable — multiple prompt styles tried in parallel, observe which works on which problem class. | Architecturally heavy. Worth it only if we have many tasks running simultaneously and a way to attribute outcome quality back to prompt variant. Not now. |
| 7 | Long-running session-bound state: explicit project state object per task, evolving across runs. | Already true in spirit (autor's task dir IS the project state). What's missing is: an explicit "structural views explored / hypotheses ruled out" log, distinct from the node graph. Could add a `dev/state.md`-style file the worker reads each round. |

## Our open questions about the proposals

- **Is Stage A's "multiple decompositions" actually different from
  what diversity-preference is already doing?** Diversity-preference
  asks the worker to look at techniques tags and pick something
  off-axis. Stage A asks for full structural decomposition + failure
  localisation. The latter is heavier but might just be the same
  signal with more wrapping. Need an A/B comparison.
- **Differential-experiment design is expensive.** For autor's
  current scope (CPU-only, single-tensor compression), running a
  "differential test" is the same cost as running the actual
  proposal. The mutually-exclusive-hypotheses pattern works well in
  domains where hypotheses are cheap to test independently; less
  clear it gives wins here.
- **The other side's framing assumed multi-domain generic ideation.**
  autor is task-specific (one spec.md, one metric axis). The
  multi-structure / cross-domain mechanism may be over-engineered
  for a system that already has a fixed task definition.

## What we are NOT going to do

- Adopt the proposed Stage A/B as the default iterate prompt. The
  current `<<ROUND_MODE>>` + diversity preference + periodic forced
  add_paper already addresses the same concerns at lower complexity
  cost; we should see how those play out across more runs first.
- Add a separate "novelty critic" agent. The audit already has a
  multi-new-node check + metric-key check + parent-existence check;
  bloating audit further risks false positives more than it helps.
- Re-shape `report.md` to be a strict schema. The free-form prose
  carries information audit can't easily verify but humans use; we'd
  lose more than we'd gain.

## What we might do

- (Cheap) Add a techniques-frequency ledger to `format_graph_summary`
  output so the worker sees "blockwise_quant: 9, huffman: 5, ..."
  before deciding direction. → proposal #3.
- (Medium) Add a `--mode=hypothesis-driven` opt-in to iterate that
  swaps in a Stage-A/Stage-B prompt variant, run side-by-side with
  the default for a few tasks, compare novelty rate. → proposal #1.
- (Medium) After enough runs, write `dev/state.md` per task that
  accumulates "structural views explored", "hypotheses ruled out",
  "axes saturated" — separate from the node graph, fed to the worker
  prompt each round. → proposal #7 made concrete.

## Status

Parked. Re-evaluate when:
- We have ≥3 distinct example tasks (not just fp8 KV compression),
  to see whether single-lens decomposition is actually limiting.
- We have a usable novelty metric (currently we measure novelty by
  hand by reading meta.json techniques fields).
- The current diversity-preference + forced-add-paper-period mechanism
  has been observed across ≥30 rounds, enough to see whether it
  produces creative output or also plateaus into grid-search.

---

## PDF redesign (parked)

The current Chinese paper-style PDF builder (`/tmp/build_review_pdf_zh_v2.py`)
fails the "external reader without context" test:

- Heavy use of internal node ids (`w23`, `p13`) that mean nothing to
  outsiders — readers can't tell which method is being discussed
  without flipping to the index.
- Every method should be **self-contained**: explain (a) the problem
  this method tackles, (b) the core idea in plain language, (c) what
  was actually done in the experiment, (d) the result, (e) one
  honest assessment line. No pre-existing knowledge of the graph
  should be required.
- Avoid jargon stacks. Methods named only by the worker's invented
  combo-string ("CacheGen-groupwise blockwise residual") are
  meaningless to a reader who hasn't read CacheGen.
- Numbers must be anchored: "X bpe" alone tells you nothing; "X bpe
  vs the simple-quant baseline of Y" does.

When picking this up, redesign the PDF generator to:

1. Replace every internal id (`w23`) with a human-readable method
   label (e.g. "the per-channel residual variant").
2. Per-method section structure forced by template, not LLM-discretion:
   - 是什么问题 (what problem)
   - 核心思想 (core idea — one paragraph in plain Chinese, no jargon)
   - 怎么做的 (what was actually run)
   - 结果如何 (result, with anchor to baseline)
   - 优缺点 (honest assessment)
3. Include a glossary of any technical term used (FP8, KV cache, etc.)
   so the reader can self-resolve unfamiliar acronyms without a
   web search.
4. The Pareto plot should annotate points with method labels, not
   node ids.

Defer until report.md / notes.md prompt revision (plain-language
rewrite — see iterate_worker.md updates) lands and is observed across
≥1 full task run; if the worker writes legible reports the PDF
generator's job becomes trivial.
