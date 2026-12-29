---
name: pr-review-triage
description: "Triage pull request comments without repeat review rounds. Cluster related comments by root cause, choose to delete unneeded code, apply one root fix, or push back with evidence, and batch verified edits into one push. Use when addressing review feedback on an open pull request."
argument-hint: "[pull request number | pull request URL]"
---

# Triage pull request comments

Read the pull request description, every open review thread across all pages, including existing replies, and every failing check first. Group related comments across files by root cause before editing, then assign one verdict to each cluster.

## Verdicts

1. **Delete unneeded code.** Check the pull request description, cumulative branch diff, and real callers. If this pull request added the flagged wrapper, policy, import, or configuration option without a clear need, or if an optional helper keeps drawing edge-case comments across rounds, delete or simplify it instead of patching it.
2. **Apply one root fix.** Fix real bugs, regressions against base branch parity, security defects, and inaccurate documentation at one source of truth, even when the root cause sits in pre-existing code on this change's path. Reject narrow workarounds, extra state machines, or guards that cause follow-up comments.
3. **Push back with evidence.** Verify the claimed failure path against current `HEAD` and treat bot severity labels as unverified claims, not orders. Leave code unchanged if the comment flags unrelated pre-existing debt outside this pull request's scope, contradicts the architecture, cannot happen with current wiring, adds complexity with no product benefit, or breaks another caller, lifecycle hook, or isolation boundary.
4. **Already handled or stale.** Verify comments targeting deleted or older code against current `HEAD`. Leave code unchanged and reply with the resolving commit hash or current `file:line` showing why the comment no longer applies.

## Guardrails

- Batch every accepted fix into one commit and one push. Pushing per comment triggers review bots again and wastes rounds.
- Before pushing, run targeted checks covering touched code and its callers or module wiring, inspect the cumulative branch diff against the base branch for scope growth or regressions, and stage explicit paths. If you use an independent fresh-context reviewer, restrict it to regressions, broken callers, and unintended diff bloat rather than style nits or speculative guards.
- Show the triage table to the user before pushing or posting public replies when deleting a pull request feature, editing a pre-existing source of truth that affects other callers, or pushing back on a human reviewer.
- Stop after three automated fix rounds on the same pull request, when a round adds only minor or style bot comments, or when a reviewer disputes product scope or public interface design. Report the open comments and tradeoffs to the user.
- Reply on every triaged thread after pushing, or without pushing when no code changes are needed. Cite the pushed short commit hash and change for fixes or deletions, or cite the resolving commit or exact `file:line` paths for pushbacks and stale threads.
