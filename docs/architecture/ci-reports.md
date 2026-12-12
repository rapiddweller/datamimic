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
