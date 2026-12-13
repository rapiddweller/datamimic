# Scenario corpus

A scenario is a complete project, written the way an agent writes it. The project is the test.
`test_scenario_replays.py` builds and replays each project. `test_scenarios.py` checks variants,
diagnostics and project layout. Both use [the shared fixtures](../scenario_fixtures.py).

## Layout

```text
<id>/datamimic.xml           the entry descriptor
<id>/model/ delivery/ lib/   optional steps and helpers, as the project needs them
<id>/acceptance/build.json   the business rules Build must prove
<id>/scenario.json           what the scenario promises (see below)
```

The id starts with `s`, a two-digit number and a short name, for example `s02_parent_child`.

## `scenario.json`

| Field | Meaning |
|---|---|
| `title` | One short line. |
| `proves` | A list of short sentences. Each sentence is a fact the scenario shows. |
| `products` | Product name to expected row count of a normal run. |
| `exports` | Optional. A list of glob patterns, relative to the project. A normal run must have written a file that matches each one, before Build runs again. |
| `negatives` | A list of `{"name": "<name>", "patch": {"file": "<path>", "old": "<text>", "new": "<text>"}, "diagnostic": "<code>", "expected": "<text>"}`. The patch replaces one text in one file of a copy of the project. The old text must occur exactly once. The file must stay inside the copy. `expected` is optional. Use it when one code covers several rules (for example `row_condition`): it is the `expected` text of the diagnostic, which names the rule. |
| `equivalents` | Optional. A list of `{"name": "<name>", "patch": {...}}` with the same patch rules. Each patch writes one part of the project in a second spelling that must mean the same. |

A negative `diagnostic` identifies a finding, for example `exact_count` in `code` or `DM315` in `rule`.
Build must reject the variant, and the code must be in the list of diagnostics.
A negative can also give `issue`: the catalog code of a runtime refusal, for example `I199`.
Build reports it directly in `code`. Older scenario cases use names such as
`child_execution` to select a class of runtime failures when they do not specify an exact issue.
A negative can also give `remediation`: a text that the remediation of a diagnostic with the code `diagnostic` contains.
Use it when the scenario proves the fix that the agent reads, not only the rejection.
A negative can also give `message`: a text that the message of a diagnostic with the code `diagnostic` contains.
Use it for a runtime refusal that carries its fix in the message, for example a generator argument error.
A negative can also give `run_error`. Then a normal run of the variant must stop with a `TaskConfigError` that contains this text.

## What the test does

For each scenario directory the test:

1. Copies the project to a temporary directory.
2. Builds it and checks that the outcome is `ready`.
3. Runs it and checks the row count of each product in `products`.
4. Runs it a second time and checks that the rows are identical.

For each negative the test copies the project, applies the patch to the copy, Builds it, and checks the rejection and the code.

For each equivalent the test applies the patch to a copy, checks that Build is `ready`, and runs the project and the copy.
The two runs must give identical rows.

## Add a scenario

1. Write the project under `tests_ce/scenarios/<id>/`. Set `rngSeed` on `<setup>`.
2. Write each business rule as an expectation or role in `acceptance/build.json`.
3. Run `datamimic authoring build tests_ce/scenarios/<id>` until the outcome is `ready`.
4. Write `scenario.json`.
5. For each rule, write one patch in `negatives` that breaks that one rule (for example in `datamimic.xml` or `acceptance/build.json`).
6. Run Build on the variant. Copy the code it reports into `negatives`.
7. Run `pytest tests_ce/scenarios -q`.

## Rules

- Use no real data and no customer names.
- Data files, parameters and step names follow the DATAMIMIC skill reference `project-structure.md`. The guard test
  checks the data file names and folders, `*.properties` in `conf/`, the `nn_` step names and the separator.
- Single-file scenarios generate in the entry. The standard puts generation in `model/` steps.
- `s21_assert_gate` has two stated exceptions. It generates in the entry, because `test_assert_gate.py` asserts
  the line of each `<assert>`. It keeps `data/entity/items.json`, because a negative needs the JSON number `1e309`.
- Use only file, SQLite or targetless products here. A scenario that needs a service goes to `external_service_tests`.
- Omit `max_count` when every product has a literal count or reads a memstore back from a literal producer:
  Build derives the limit from the declared total. Set it when a product reads a file source without count, or
  uses a script count or a count range, and all products make more than 10 rows.
- Break one rule in each negative. Then the code in `scenario.json` names the cause.
- A defect that a scenario finds gets its own fix and its own test, or a documented limit.
