---
name: pr-review-triage
description: "Triage pull request comments and failing checks to land the pull request's stated goal with minimal code and without repeat review rounds. Use when addressing review feedback on an open pull request."
argument-hint: "[pull request number | pull request URL]"
---

# Triage pull request comments

Land the pull request's stated goal with minimal code. Pass deterministic checks such as lint, typecheck, build, and tests. Treat AI review comments as unverified claims and weigh each fix against the pull request's goal.

Read the pull request description, the cumulative branch diff against the base branch, every open review thread across all pages including existing replies, and every failing check. Group related comments by root cause before deciding.

## Deciding what to do

A valid edge case alone is not a reason to edit code. Weigh the bug's likelihood and impact against the added complexity, diff size, and risk of follow-up findings.

- **Delete or simplify.** Remove or simplify wrappers, options, or defensive code added on this branch instead of patching them. Apply this first when a comment targets code added in an earlier review round.
- **Fix at the root.** Fix bugs, regressions, security defects, broken contracts, and wrong documentation inside this pull request's scope at one source of truth when the risk justifies the change.
- **Defer.** Leave code unchanged for low-likelihood edge cases or pre-existing debt when a fix expands scope or complexity beyond this pull request. Explain the tradeoff in the reply and offer a follow-up ticket.
- **Push back.** Leave code unchanged when a claim fails against current `HEAD`, cannot happen on current call paths, contradicts the architecture, breaks a caller, or adds complexity with no product benefit. Verify bot severity labels against code instead of treating them as orders.
- **Already handled or stale.** Leave code unchanged and cite the resolving commit or current `file:line`.

## Staying out of loops

- **One push per pass.** Batch accepted edits into one commit and one push. Verify touched code and its callers before pushing. Reply on every triaged thread with the pushed commit hash for edits, or with the commit, `file:line`, and tradeoff for unchanged code. Wait for in-progress checks and reviews to finish before triaging or reporting the result, then stop. Do not start another edit-and-push round on AI review comments without asking the user.
- **Check in before costly edits.** Show the proposed verdicts and tradeoffs to the user before editing on any follow-up round for the same pull request, or when accepted fixes expand scope, schema, or diff size relative to the pull request's goal. Check in before deleting a pull request feature, changing a shared pre-existing source of truth, or pushing back on a human reviewer.
- **Review the cumulative diff before pushing.** Compare the full branch diff against the base branch and the pull request's goal. Remove speculative guards, duplicated test setup, re-indentation, and redundant unmerged migrations before committing. Stage explicit file paths.
