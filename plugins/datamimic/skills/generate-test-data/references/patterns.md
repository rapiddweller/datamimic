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
| Several cases decide which fields a row has (status → fields) | one `<condition>` with `<if>`, any number of `<else-if>` and one `<else>`; each branch holds its own `<key>`s and `<variable>`s. Use it instead of several key conditions when one decision sets several fields | `allowed_values` on the deciding field |
| Rules inside a nested list item | `<condition>`/`<if>`/`<else>` inside `<nestedKey>` (it reads the item's own keys) | `allowed_values`/`range` with `list_field` |
| An optional field | `<key name="coupon" condition="channel == 'web'" …>`; the field is omitted (not null) when false | `field_present` on the rows that must have it |
| A date after another date (delivery after order) | generate the base date as a `<variable>` (a datetime), then each output key from it: `script="ordered"` and `script="ordered + datetime.timedelta(days=days)"`, each with `outDateFormat`. `outDateFormat` turns a key into text at once, so never add days to a formatted key | — |
| Repeating until a condition holds | not provable: `<while>` is refused by Build (`unsupported_bounded_operation`). Use a count, a `<state-machine>`, or a pure `lib/` function that returns the finished list | — |
| Mapping a code to attributes (branch → region) | `<variable name="branches" source="data/entity/branches.ent.csv" storage="data" distribution="ordered"/>` and `<variable name="b" script="{r.branch_id: r for r in branches}.get(branch)"/>`, then `script="b.region"` | `allowed_values` |
| Reading given data files | `<generate source="data/entity/x.ent.csv" distribution="ordered">` or `<variable source>`; `.ent.csv` is pipe-separated | `exact_count` |
| A status history with fixed end states (an event log: reported → assessed → paid/rejected) | draw the end state with `values`/`weights`, derive its path as a list in a `<variable>`, and write the events as a nested `<generate count="{len(steps)}">` whose `status` is `parent.steps[event_no - 1]`. Every history is then valid and ends where the request allows | `per_parent_count`, `allowed_values` |
| A random status walk without required end states (a value that changes row by row) | `<state-machine id="status" start="pending">` with weighted `<transition from to weight>`, used as `generator="status"`. It does not guarantee that a walk ends in a terminal state | `allowed_values` |
| Nested documents (JSON) | `<nestedKey name="items" type="list" minCount="1" maxCount="4">` with keys inside; `target="JSON"` | `range` with `list_field` |
| A rule over several rows (balances, limits, allocation) | a pure function in `lib/*.scr.py`, loaded with `<execute uri>`, called from a `<variable>`; children read it via `parent.<variable>` | `running_balance`, `group_sum`, `row_condition` |
| Reproducible data | `rngSeed` on `<setup>`; a lib function seeds its own `random.Random(seed, key)` | `verification.deterministic_replay: true` |
| CSV with commas | `target="CSV(delimiter=',')"` (not `defaultSeparator`, which also changes how sources are read) | — |
| Helper values (counters, lookups) | `<variable>`, never `<key>`: a key is an output column | — |

## Anti-patterns that Build accepts but a reviewer rejects

- Distributions, assignments or counts computed from the id (`'gold' if customer_id % 5 == 0`, `regions[(id - 1) % n]`,
  `count="{policy_id % 4}"`): the quota holds, but the data is a pattern. Use `values` with `weights`, `type="int"` with
  `min`/`max`, `minCount`/`maxCount`, or a random pick from the lookup list. A share like "one in five" is a weight
  (`weights="1, 4"`), not a modulo.
- Two or more keys with the same `condition`: one decision sets several fields, so write one `<condition>` with
  `<if>`/`<else-if>`/`<else>` and put the keys into their branch.
- Dates of consecutive events exactly one day apart: add a random gap (`IntegerGenerator`) to each step.
- A case decision written as weighted end values only, when the request names per-case fields: model the cases with
  `<condition>`/`<if>`/`<else-if>`/`<else>` so each case's fields are visible in the XML.
- Values a given data file already holds typed into the model (`values="('P01', …)"`): read the file and draw from it.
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
- `examples/insurance-claims/`: four levels (holders → policies → claims → claim events). A `<condition>` block
  per product sets that product's fields and premium; a region lookup gives the risk factor; a share of young holders
  as a weight; a claim's status history from a weighted end state and its path; event dates with random gaps.
  Ten expectations and six key roles.
- `examples/order-lifecycle/`: an order status decides the fields of the row through `<condition>` with `<if>`,
  two `<else-if>` and `<else>`; a delivery date after the order date; a condition inside a `<nestedKey>` list item.
