# Modelling patterns: from a requirement to DATAMIMIC elements

Plan before you write XML. List every requirement of the request, pick its element from the table
below, and give it one expectation in `acceptance/build.json`. Read an element's exact attributes with
`datamimic_capability` before you use it. Both example projects in `examples/` build `ready` and are
checked on every CE test run; copy their shape, not their values.

## Requirement → element

| Requirement | Element | Expectation |
|---|---|---|
| N rows of a table | `<generate name count>`; primary key as `<id>` | `exact_count`, `unique` |
| Values from a fixed set, some more frequent | `<key values="('a', 'b')" weights="6, 1">` | `allowed_values` |
| Numbers or dates in a range | `type="int"/"float"` with `min max granularity`; `generator="DateTimeGenerator(min='2024-01-01 00:00:00', max='2024-12-31 00:00:00')"` with `outDateFormat="%Y-%m-%d"` | `range` |
| Patterned text (codes, SKUs) | `pattern="SKU-[0-9]{5}"` or a generator from `datamimic_capabilities` | `unique`, `allowed_values` |
| Realistic people, companies, addresses | an entity or generator from `datamimic_capabilities` (`Person`, `Address`, `GivenNameGenerator`, …) | `field_present` |
| Child rows per parent (1:n) | a `<generate>` nested in the parent's `<generate>`; foreign key `script="parent.<id>"` | `per_parent_count` (min/max), `product_roles` identifier + foreign_key |
| A varying number of children | nested `count="{expression over parent fields}"`, or the length of a planned list: `count="{len(plan)}"`; set top-level `max_count` | `per_parent_count` |
| A value that depends on another field | `<condition><if condition="segment == 'business'">…</if><else>…</else></condition>` | `allowed_values`, `row_condition` |
| An optional field | `<key name="coupon" condition="channel == 'web'" …>`; the field is omitted (not null) when false | `field_present` on the rows that must have it |
| Mapping a code to attributes (branch → region) | `<variable name="branches" source="data/entity/branches.ent.csv" storage="data" distribution="ordered"/>` and `<variable name="b" script="{r.branch_id: r for r in branches}.get(branch)"/>`, then `script="b.region"` | `allowed_values` |
| Reading given data files | `<generate source="data/entity/x.ent.csv" distribution="ordered">` or `<variable source>`; `.ent.csv` is pipe-separated | `exact_count` |
| A status lifecycle (pending → booked/rejected) | `<state-machine id="status" start="pending">` with weighted `<transition from to weight>`, used as `generator="status"` | `allowed_values` |
| Nested documents (JSON) | `<nestedKey name="items" type="list" minCount="1" maxCount="4">` with keys inside; `target="JSON"` | `range` with `list_field` |
| A rule over several rows (balances, limits, allocation) | a pure function in `lib/*.scr.py`, loaded with `<execute uri>`, called from a `<variable>`; children read it via `parent.<variable>` | `running_balance`, `group_sum`, `row_condition` |
| Reproducible data | `rngSeed` on `<setup>`; a lib function seeds its own `random.Random(seed, key)` | `verification.deterministic_replay: true` |
| CSV with commas | `target="CSV(delimiter=',')"` (not `defaultSeparator`, which also changes how sources are read) | — |
| Helper values (counters, lookups) | `<variable>`, never `<key>`: a key is an output column | — |

## Anti-patterns that Build accepts but a reviewer rejects

- Constants for fields that should vary (`amount constant="10.00"`): the data proves nothing. Use ranges, weights and distributions.
- Foreign keys by arithmetic over separate generates (`(account_id - 1) // 2 + 1`): nest the child and copy `parent.<id>`.
- Only `exact_count` in `build.json`: every requirement needs its own expectation (rule R4).
- A copy product or a Python script that produces the data outside the model (rule R3, rule R1).
- A rule kept in module state of a lib file (rule R2): pass the state in, return the result.

## Running a project with a lib file

`datamimic_run_project` reports a project-local `lib/*.scr.py` as an `execute` side effect and does not run
until `allow_side_effects: true`. If the user asked for the generated files and the lib file is your own, inside
the project, that run is the requested delivery: set `allow_side_effects: true` and say so in your report. Ask
first for databases, brokers, or files outside the project.

## Example projects

- `examples/bank-accounts/`: customers → accounts → transactions (CSV). Lookup of a branch file, weighted values,
  a condition by segment, nested children with varying counts, a state machine for the status, and a pure lib
  function that plans signed amounts so each account's running balance stays at or above zero. Twelve expectations
  including `per_parent_count`, `running_balance` and foreign-key roles.
- `examples/orders-json/`: orders as JSON with a nested item list, a key-level condition for an optional field,
  weights and a typed boolean.
