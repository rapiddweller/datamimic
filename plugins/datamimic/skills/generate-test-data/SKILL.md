---
name: generate-test-data
description: Use this skill first, before writing any generator script, whenever the user asks to create test data, synthetic data, sample or example datasets, fixtures, seed data, mock data, CSV/JSON test files with related tables, or anonymized data, even if DATAMIMIC is not named. DATAMIMIC builds a reproducible, proven model of the data with keys, relationships, conditions, lookups, state machines and value ranges; rules over several rows are pure lib functions the model calls.
---

# DATAMIMIC test data

Tool names below (`datamimic_init`, `datamimic_build`, …) are the DATAMIMIC server's tools. Call them as your
host exposes them: directly, or through a code-execution tool as `tools.datamimic.<name>({...})`.

Use these tools for any request to create test data, sample datasets, fixtures, seed or mock data, instead of writing a generator script. For a known product, focus the overview. For an unknown product in a large model, start with a paginated overview. Use the reported location to read the authored expression when descriptor inspection is enabled. Look up a capability only when its semantics are needed to resolve a remaining question. When designing a model, map each requirement to an element and an expectation. For a new project, use datamimic_init, edit the model and acceptance checks, then use datamimic_build and repair until outcome is ready. Execute only when requested with datamimic_run_project. Obtain approval before setting allow_side_effects: true for declared external effects; a project-local lib/*.scr.py you wrote for requested files is not such an effect: rerun with allow_side_effects: true and report it. Build, datamimic_dry_run and datamimic_run provide bounded evidence, not proof of external delivery. Bounded runs with side effects enabled can have persistent external effects; read the effect guarantees before allowing them.

Turn the user's data requirements into an executable model and evidence that
checks those requirements. Keep their requested outputs, relationships and scale.

## Choose the project

- When `datamimic_*` tools from the server `datamimic` are connected, use them and
  follow the instructions that server provides. Do not run the `datamimic` CLI for
  steps those tools cover. Every project tool takes the absolute `project`
  directory. Read [CE authoring](references/ce.md) for the project layout and
  repair rules.
- Without those tools, use the project CLI as described in [CE authoring](references/ce.md).
  If the tools are missing because the server did not start, run the
  [setup](../setup-datamimic/SKILL.md) skill.
- For a connected DATAMIMIC Platform project, use [Platform authoring](references/platform.md).
  Its project-scoped MCP server owns the workflow and remote files.
- If both are available and the destination is unclear, clarify the destination
  before changing files or configuring a connection.

Generating files inside the project needs nothing beyond this skill: Build, run-project and
`output/` are local, and this section is the complete rule set for them. Do not stop because a link
below cannot be fetched. Before an operation that reaches outside the project (a database, a broker,
a file outside the project), the full matrix is the
[CE effect guarantees](https://github.com/rapiddweller/datamimic/blob/development/docs/mcp_quickstart.md#offline-and-external-effect-guarantees)
(background reading; the summary here is binding): with side effects allowed
project-relative file targets are deleted with the private copy, outside file
targets are refused with a located `I605`, including SQLite database files.
Network database, MongoDB and Kafka-like effects persist. The guards are not a sandbox.
The boundary covers declared targets and project resources, including includes,
properties and profiles; engine SQLite and standard `sqlite3.connect` and
`sqlite3.Connection` opens, including `ATTACH` and `VACUUM INTO`; and
Python-level file opens. It is not a sandbox against deliberate circumvention
through ctypes, native extensions, subprocesses or another SQLite build. The
user-code premise requires trusted code; the bounded Python checker applies in
the stricter mode without side effects.

The plugin owns the workflow and human review. Discover purpose, vocabulary,
attributes, generators, field types and schemas from the selected runtime,
using focused queries. Do not duplicate DSL knowledge in the plugin or load a
separate DSL skill. CE and EE capabilities are not interchangeable.

## Preserve the task

Record the requested row counts, child counts, relationships, allowed values,
ranges, time windows and delivery destination before building. Convert each into
an explicit acceptance check. Check the result against that original list so an
omitted requirement cannot disappear behind a successful Build.

## Plan the model before writing it

1. Write a table: each requirement, the DATAMIMIC element that produces it, and its expectation. Use
   [modelling patterns](references/patterns.md): nested `<generate>` for parent/child, `weights` for
   frequencies, `<condition>` with `<if>`/`<else-if>`/`<else>` when one decision sets several fields (also
   inside a `<nestedKey>`), a key `condition` for a single optional field (`<while>` is not provable by Build), a `storage="data"` variable
   for code-to-attribute mappings, `<state-machine>` for status lifecycles, `<nestedKey>` for nested
   documents, and a pure `lib/` function for rules over several rows.
2. Confirm each element with `datamimic_capability` (exact attributes); do not guess attribute names.
3. Write the model and one expectation per requirement, then Build and repair until `ready`.
4. Values that should vary must vary: no constants for amounts, dates or statuses, and no
   `id % n` arithmetic for shares, assignments or counts (use `weights`, ranges, `minCount`/`maxCount`).
   Build accepts both; a reviewer rejects them.
5. Start from the closest Build-checked example in `examples/` (`bank-accounts` for related tables with
   balances, `orders-json` for nested documents, `order-lifecycle` for status-dependent fields,
   `insurance-claims` for product-dependent fields and status histories): copy its files into the project, then change names,
   counts, values and expectations. Do not start from the empty `datamimic_init` starter when an example fits.
6. Keep going until Build is `ready`. Write the complete model first, then repair one diagnostic at a
   time. Report a requirement as blocked only after a complete model and at least three Build repairs,
   with the last diagnostic quoted; keep every other requirement modelled. A blocked part never turns
   the project into a generator script.
7. A project-local `lib/*.scr.py` that you wrote is reported by `datamimic_run_project` as an `execute`
   side effect (`side_effects_not_allowed`). When the user asked for the generated files, that run is the
   requested delivery: call it again with `allow_side_effects: true` and say so in your report. Never
   remove a lib function to avoid this. Ask first only for databases, brokers or files outside the project.

XML is the persisted executable model. Expectations and identifier/FK declarations
live in the project's `acceptance/build.json`, so they survive edits to the XML.
DM JSON is a transient agent view of one XML file.

Use diagnostic `code` for the catalog issue (`Ixxx` or `Wxxx`) or an uncatalogued
failure, and `rule` for any `DMxxx` lint/check ID. Read `severity` first: repair
`error`; `warning` and `info` (for example `DM315`) are advisory, so filter the
list by `severity`. Read `location` for the file
position or include chain, then use `path` and `remediation` to repair and retry with a
changed candidate. If the requested behavior is unsupported or a failure repeats
without a justified repair, report the blocker with the diagnostic and preserve
the user's requirements.

## Build a project people can understand

<!-- BEGIN GENERATED: model-rules -->

- **R1** Express native relationships and simple expressions in the XML. Put your own business calculation over several rows or products into a named function in lib/*.scr.py. A complex single-row algorithm may go there when its contract makes the rule easier to check.
- **R2** Every function in lib/ is pure: typed, complete inputs and outputs; inputs are not mutated; no observable side effects and no hidden dependencies (module state, clocks, randomness, I/O). Report a missing prerequisite explicitly.
- **R3** Do not add a redundant copy product. If an unchanged copy is the requested output or is needed for delivery or readback, state that purpose. Never replace a requested transformation with a copy.
- **R4** Map every requested business rule to the step that executes it and to its proof. Report requirements without proof separately, even when the build is ready.

Details and examples: [model rules](references/model-rules.md).

<!-- END GENERATED: model-rules -->

Lay out every local project as in [project structure](references/project-structure.md).
The executable XML and its supporting files are the human review surface. The rules
for Python functions are R1 and R2 above; the rules for copies are R3.
Use native field operations, sources, types, relationships, conditions, checks
and projections wherever they express the intent clearly. Give each file a
named activity and each extra field a real consumer. Keep shared rule parameters
in one place; distinguish rules, demand and source data. Readback comparison
rules are in [CE reference](references/ce.md).
Expose execution order in the entry model. Validate the complete planned output
before cleanup or external writes. Preserve separate outcomes for a solution,
proven infeasibility and an exhausted search budget.

## Report the actual proof

A ready compile proves syntax. A ready Build additionally proves its declared
acceptance against a complete bounded capture. Sample rows are not total counts.
Smoke passes only when requested and reported as passed. Build replays every
seeded model under other hash seeds; a passed replay lowers, but does not
remove, the chance of a hidden set order. Target-isolated
capture does not prove delivery to an external database or file destination.
A bounded `datamimic_run` with `allow_side_effects: true` keeps declared project-relative file targets in a private copy that is
deleted, refuses an outside file target with a located `I605` (basename only), and writes declared network database,
MongoDB and Kafka-like targets. SQLite database files follow the file-target rule. Use `datamimic_run_project`
when the user wants real file output.

Follow [the model review contract](references/review.md). Return a readable model
outline and a requirement-to-evidence table with the XML and raw proof. A ready
receipt cannot replace this review or independent checks for requirements the
runtime cannot express. Execute the real descriptor only when the user requested
execution, using the selected project's execution interface.
When Build cannot prove a persistent operation, do not silently bypass it.
Ask the user to approve the unverified run and its effects. Only then call
`datamimic_run_project_unverified` with both confirmations. Report that Build
did not verify the run, and check its effects independently.
