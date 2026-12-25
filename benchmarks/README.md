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
