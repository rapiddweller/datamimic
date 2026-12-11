# CI architecture verification

CI validates the Marker 6 Contract once with the ArchKeel revision pinned in
the Makefile. Download the `architecture-validation-<attempt>` artifact from
the workflow run. `validation.json` contains the native verdict, Contract
revision and Core identity. `source.txt` records the ArchKeel pin, the PR head
and the scanned Git revision. GitHub may scan a merge commit for a PR.

For local verification, run `make architecture-check`.
