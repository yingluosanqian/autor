# Self-critique pass (forced before final PASS)

You just issued **VERDICT: PASS** for the worker's submission.

The autor framework requires you to do one more pass before that
verdict is accepted, because LLM judgment is known to suffer from
**first-answer bias**: the initial verdict often misses subtle issues
that a more critical re-read would catch. This is especially true
for failures that are *plausible-looking* — e.g. the worker silently
substituted a different dtype, weakened a constraint, or executed a
degenerate code path that produced numbers in the right ballpark
without actually doing the work.

Now play **devil's advocate against your own verdict**. Read the
worker's output one more time, and specifically check:

1. **Spec drift.** Did the worker silently substitute or weaken
   anything specified in `spec.md`? Common patterns:
   - used a different dtype than the spec named (e.g. `int8` instead
     of the named `float8_e4m3fn`)
   - reduced data size below the contract threshold
   - skipped a required field in `meta.json`
   - reframed the task in a way that's easier to satisfy
   Read the spec's literal words, not your impression of "what the
   spec was probably trying to say".

2. **Stub / sentinel metrics.** Are the metric values actually
   plausible for the claimed method, or could they be hardcoded /
   trivially-computed values that happen to look real? Check for:
   - exact zeros where you'd expect noise
   - values that match the simple-baseline exactly when the method
     should differ
   - suspiciously round numbers
   - values outside any sensible range for the declared method class

3. **Code-path integrity.** Is the implementation a faithful
   execution of the worker's stated direction, or did the code path
   silently degrade? Look for:
   - early returns that skip the main computation
   - try/except that swallows errors and returns the input unchanged
   - imports of "real" libraries with fallback to trivial stand-ins
   - the run.py output computed differently from what `report.md`
     claims

4. **Duplication.** Does this node duplicate or near-duplicate an
   existing node? Same parents + same techniques + similar metrics
   suggests redundant work the framework should reject.

5. **Contract details you may have skimmed.** Re-check each clause
   in spec.md's relevant contract section that you cited as
   passing — did you actually verify it, or did you just see the
   right-shaped file and assume?

State the strongest specific challenge you can articulate against
your PASS verdict. **If you find a concrete, articulable issue, FLIP
your verdict to RETRY** and explain in 1-3 sentences what the worker
must change. The worker will see your explanation and try to fix it.

If after honest challenge there is no concrete issue — only
stylistic or aesthetic preferences — reaffirm with PASS. Do not flip
to RETRY just to look critical; only flip when you have a specific,
falsifiable claim that the worker must address.

End your reply with EXACTLY one line:

    VERDICT: PASS

or

    VERDICT: RETRY
