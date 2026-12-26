# Authoring evaluation

See the [cases and evaluation protocol](authoring_eval/README.md).

The runner and oracle require POSIX process groups. They refuse to start a
child on Windows. Cleanup cannot reach descendants that start a new session.
If the group signal fails, cleanup is unconfirmed.

`make test-benchmarks` runs the oracle tests in
`tests_ce/nightly_tests/test_benchmarks`. The [dedicated workflow](../.github/workflows/benchmarks.yml)
runs them on Ubuntu nightly and on request. The [main workflow](../.github/workflows/main.yml)
also includes them in non-PR test jobs.

The fast unit suite checks both entry points on Windows and POSIX in
`tests_ce/unit_tests/test_benchmarks/test_process_group_guard.py`.

## Generation speed baseline

Repeatable, seeded generation benchmarks live in [`generation/`](generation/).
Run `make perf-baseline` (pass extra flags via `PERF_ARGS`, e.g. `--check-budget`)
to measure throughput, peak Python memory, and cross-iteration digest determinism.

Compare the same workload selection and scale across two checkouts with the same
Python and dependency versions. Save reports outside the checkout when switching branches.

```sh
# On the reference revision
make perf-baseline PERF_ARGS="--output /tmp/reference.json"
# On the candidate revision
make perf-baseline PERF_ARGS="--compare-output /tmp/reference.json --output /tmp/current.json"
```

The comparison fails on missing or added workloads, different row counts or changed
SHA-256 digests. A single measured iteration produces a digest but cannot demonstrate
repeatability. The table shows `n/a` in that case. The existing JSON field
`digest_match` only describes agreement within a run. Timings and peak memory are
excluded from output comparison.

The [generation workflow](../.github/workflows/generation-baseline.yml) runs on
Ubuntu 22.04 for changes to this benchmark and its functional fixtures. It compares
the PR merge result with the base and uploads both reports, including on mismatch.
Manual runs collect the selected revision alone. The provisional speed limits remain
informational until calibrated. Use `--check-budget` to enforce them explicitly.
