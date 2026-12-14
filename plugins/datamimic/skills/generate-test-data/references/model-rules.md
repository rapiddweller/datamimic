# Modelling rules

<!-- Generated from model-rules.json by script/render_model_rules.py. Edit the JSON source. -->

The rule summary in SKILL.md is generated from the same source.

## R1

Express native relationships and simple expressions in the XML. Put your own business calculation over several rows or products into a named function in lib/*.scr.py. A complex single-row algorithm may go there when its contract makes the rule easier to check.

- Why: The XML shows the data flow; the function encapsulates the calculation.
- Positive example: A daily limit over ordered authorizations, computed in decide_batch in lib/.
- Negative example: Fetching earlier bookings with a hidden inline script inside a field.

## R2

Every function in lib/ is pure: typed, complete inputs and outputs; inputs are not mutated; no observable side effects and no hidden dependencies (module state, clocks, randomness, I/O). Report a missing prerequisite explicitly.

- Why: Repeatability and testability stay visible.
- Positive example: Cards, exchange rates and ordered authorizations in; decisions with their reasons out.
- Negative example: A module-level reference store, or a database access inside decide().

## R3

Do not add a redundant copy product. If an unchanged copy is the requested output or is needed for delivery or readback, state that purpose. Never replace a requested transformation with a copy.

- Why: Identical rows prove no second business step.
- Positive example: An explicit CSV export of a checked product to the requested target.
- Negative example: A mirror of the feed, with the real processing done outside the build.

## R4

Map every requested business rule to the step that executes it and to its proof. Report requirements without proof separately, even when the build is ready.

- Why: The scope of the proof and the delivered result stay distinguishable.
- Positive example: A daily limit checked with an independent negative control, named as its own proof.
- Negative example: Row count and uniqueness cited as proof of the daily limit.
