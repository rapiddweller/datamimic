# Readback row comparison

A `<generate source>` readback normally proves that every producer identity
appears exactly once. That is too weak for a trace whose rows may repeat, and
too weak when the sequence is the fact.

Set `comparison` on the producer's identifier role to either `multiset` or
`ordered`. The producer and consumer must expose the same top-level field
names. Build then compares complete rows instead of only the identifier field:

- `multiset` counts duplicates and ignores order.
- `ordered` compares row `n` with row `n`.

The identifier field is still the anchor for one consumer `foreign_key` role,
but it no longer derives a `unique` expectation. `events` holds two identical
rows on purpose; `steps` holds a sequence. The negatives remove a row, sample
one extra row with replacement, shuffle the sequence, and show that the
original identity comparison rejects the duplicate rows.

The tests live in `tests_ce/scenarios/test_scenarios.py` and
`tests_ce/scenarios/test_scenario_replays.py`. They Build, run and replay the
project, and Build each negative.
