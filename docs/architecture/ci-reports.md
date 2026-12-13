# CI architecture verification

CI validates the Marker 6 Contract once with the ArchKeel revision pinned in
the Makefile. Download the `architecture-validation-<attempt>` artifact from
the workflow run. `validation.json` contains the native verdict, Contract
revision and Core identity. `source.txt` records the ArchKeel pin, the PR head
and the scanned Git revision. GitHub may scan a merge commit for a PR.

For local verification, run `make architecture-check`.

The native exit code and verdict are in the JSON. Make propagates failure
without rewriting the receipt. After a successful process exit, the target
checks that the validation receipt reports success for the same frame and
contains a contract digest, Core digest and rule results. A missing, malformed
or contradictory receipt fails the job. The upload step keeps available
diagnostics on failure. An empty output cannot identify a verified revision.

Read the rule verdicts and measurement gaps separately. A gap can remain
even when no rule reports UNKNOWN. Compare revisions using the same verifier
and contract format.

## Architecture budget

`make architecture-check` passes when nothing is worse than `architecture-budget.json`.
The full ArchKeel receipt stays in `validation.json` and in the CI evidence.

The budget lists each rule that is not PASS. Each entry has the allowed status and a `reason`.
A FAIL entry also has `counted` (`details` for findings, `windows` for windows) and `max_count`.
The budget also pins the ArchKeel revision and the core `code_digest` of the receipt.

The check fails in these cases:

1. The receipt is incomplete, or the validate exit code is not 0, 1 or 3.
2. The core `code_digest` differs from the pin. Review the budget, then update both pins.
3. A rule that is not in the budget is not PASS or CONDITIONAL_PASS.
4. A budgeted rule has a worse status than the budget allows (for example UNKNOWN becomes FAIL).
5. A count is above `max_count`.

When a count or status is better than the budget, the check passes and prints a line.
Lower the budget in the same PR. The budget may only go down.
To raise a value, state the owner reason in the PR text.
