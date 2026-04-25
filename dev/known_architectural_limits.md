# Known architectural limits

A place to record limits that are **architectural** (require system
restructure to fix) rather than tunable (prompt / parameter changes
suffice). The intent is so that, when autor plateaus on some ceiling
in the future, we can quickly tell whether to (a) tune prompts,
(b) change task, or (c) accept that we've hit a structural wall and
either restructure or stop.

## L1 — Closed-loop epistemic lock

### What it is

autor's decision loop is essentially closed:

```
worker (LLM) proposes idea
worker (LLM) writes code
LLM-written code emits metric
reviewer (LLM) judges plausibility
audit (LLM-derived rules) checks contract
next worker (LLM) reads graph state, proposes next
```

The only thing in this loop that is not LLM-output is the metric
number itself. But that number lives inside a coordinate system the
LLM defined (via spec.md), measures something the LLM decided to
measure (via metric formulas in run.py), on data the LLM may have
chosen (via bootstrap data-prep). Even when the number is "objective"
in a literal sense, **its interpretation is fully LLM-mediated**.

### What it locks (and what it doesn't)

Three nested ceilings — only the outermost is fully locked:

- **Ceiling A — Pareto improvement on the declared task.** Mostly NOT
  locked. The metric is grounded enough that obvious bugs surface as
  reversed signs / NaNs / values inconsistent across implementations.
  But: there is a sub-lock: the system cannot detect when its
  declared task drifts from the user's real intent. We hit this in
  run-1: the spec generator interpreted "compare to original FP8" as
  comparing FP8 element values, when the user wanted FP32-domain
  comparison. The closed-loop ran 11 rounds in the wrong direction
  before user (out-of-loop) caught it. Mitigation: spec sanity gates,
  explicit user review of spec.md before bootstrap.

- **Ceiling B — reach external SOTA on the declared task.** Partially
  locked. The lock comes from the system not knowing where SOTA is.
  Once external baselines are pinned to the dashboard (as work nodes
  with provenance="published_baseline_port"), the lock is largely
  released — SOTA's metric values become a hard external constraint
  the LLM cannot hallucinate around.

- **Ceiling C — produce genuinely valuable new methods.** Essentially
  locked. "Valuable" requires signals that cannot enter from inside
  the loop: generalization to other settings, follow-up impact,
  whether the method reveals a previously-unrecognized phenomenon.
  None of these can be measured by an LLM judging another LLM's output
  on a bench the LLM helped design.

### Why C is locked

The mechanism is not "LLMs are bad at judgment" — it's **same training
distribution → correlated bias**. When LLM-A produces an idea and
LLM-B judges it, A's output distribution and B's judgment distribution
are not independent samples — they're sampled from one underlying
prior. So:

- ideas A is likely to produce, B is likely to consider plausible
- ideas A would never produce, B is unlikely to consider valid even if
  they are
- A and B's blind spots overlap heavily

The information value of "5 LLM reviewers all approved this idea" is
much lower than naïve aggregation suggests, because the reviewers'
errors are positively correlated.

### Partial mitigations (cheap, available now)

These narrow the lock without restructuring the system. Listed in
order of expected leverage:

1. **Cross-backend diversity** — claude / codex / open models have
   different RLHF objectives and finetuning data. Already in use.
   Diversity is non-zero but still bounded by shared pretraining.
2. **Adversarial role prompting** — same model, different role
   (skeptical reviewer / devil's advocate / champion). Elicits
   different parts of the same model's knowledge. Reduces but does
   not remove correlation.
3. **Literature anchoring** — force every "this idea is good" judgment
   to cite a specific paper or known result. Pushes plausibility into
   verifiable territory. Limited by what is in pretraining cut-off.
4. **Sampled real-world evaluation gate** — every K rounds (or for
   top-N candidates by internal score), run an out-of-loop eval that
   the LLM cannot fabricate (e.g., plug the codec into a real
   transformer's KV path, measure perplexity on a held-out corpus).
   This is the only mitigation that injects truly external signal.
   Cost: hours per gate; mitigated by amortising across many rounds.

### Full mitigation (expensive, not now)

Genuine ground-truth signal must enter from outside the LLM substrate.
For autor on KV-cache compression, that means: every accepted node's
codec is plugged into a real LLM's inference, and downstream task
quality (PPL, MMLU, GSM8K, ...) is measured. This breaks the 5-10
minute round structure (each gate is hours). It also requires
reproducing a real evaluation harness, which is non-trivial.

### Decision rule for when to revisit

- Don't restructure for L1 while autor is still below ceiling B. The
  cost of restructuring is high; the value of breaking L1 only shows
  up at C.
- Apply mitigations 1-3 opportunistically as they fit. They're cheap.
- Apply mitigation 4 (sampled real-eval gate) once autor demonstrably
  approaches ceiling B — i.e., when the dashboard shows autor's
  Pareto-best within ~10% of the published baselines envelope. At
  that point, the false-positive rate of internal judgments matters
  enough to pay the eval cost.
- If autor reliably crosses ceiling B and starts producing nodes that
  the framework labels as Pareto-improving but mitigation 4 reveals
  to be regressions on real downstream tasks → that's the signal that
  closed-loop is now blocking ceiling C, and full restructure is
  warranted.

## L2 — First-answer bias in single-LLM-turn judgments

### What it is

When an LLM is asked to make a judgment in a single turn, its first
answer is systematically weaker than its post-challenge answer. The
mechanism is in the literature (Park et al. on self-refine, multiple
ablations on CoT length, etc.). In our specific autor context, this
shows up in three places:

- worker's `propose` decision (which direction to take this round)
- reviewer's `PASS / RETRY` decision
- audit's correctness judgment for non-trivial contract clauses

### What it costs

Every wrong PASS pollutes the graph. Every weak propose burns a round
on a near-duplicate. The system has no mechanism to catch
first-answer errors short of human intervention.

### Cheap mitigation (not yet applied)

In each of the three positions above, add a forced self-critique
turn within the same session:

- worker: after drafting node files, prompt "play skeptical reviewer
  against your own draft; identify the weakest claim; rewrite if it
  matters". Then commit.
- reviewer: after initial verdict, prompt "play devil's advocate;
  find the strongest reason your verdict could be wrong; if it holds,
  flip the verdict". Then commit.
- spec generator: after writing spec.md, prompt "what is the most
  plausible misreading of this spec? rewrite to eliminate it".

Cost: ~2x LLM turns at each gate. Acceptable below ceiling B; revisit
above.

### Why this is L2 not L1

Unlike L1 (closed-loop), L2 is local — it's a property of single-turn
prompting that can be fixed without restructuring the system. L1 is
about correlated bias across the whole substrate; L2 is about within-
substrate adversarial structuring being absent.

## How to use this document

When autor hits a wall:

1. Determine which ceiling (A, B, C) the wall is on.
2. Determine whether the relevant L? limit applies.
3. Pick the cheapest mitigation that addresses it. Don't restructure
   unless there's no cheaper option.

This is a living document. Add new limits when found.
