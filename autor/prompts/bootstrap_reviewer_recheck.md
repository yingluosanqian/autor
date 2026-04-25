# Re-checking after worker fix

The worker says it fixed the issues. Re-audit the on-disk state and
issue VERDICT: PASS or VERDICT: RETRY.

Apply the same checklist as the initial review. Be especially careful
to verify that every issue you flagged previously is genuinely
resolved, not just acknowledged.

---

# Worker's reply

<<WORKER_FINAL_MESSAGE>>

---

End your reply with exactly one line:

    VERDICT: PASS

or

    VERDICT: RETRY

If RETRY, list any remaining issues as bullets.
