# CE Authoring and Errors migration

This migration replaces CE Intent/Scaffold with the Build contract below. Tracks CE #270.
Baseline: CE `84a9f4657148bcfa0bc560908ed42b1d5fa3efab`;
semantic reference: EE `37d74ddb3553ca23597a1b9264649361fe68a233`.
Python becomes >=3.11, without an added upper bound. CE keeps SCM package versioning;
Build `4.0` is a protocol version. This migration does not authorize merge or release.

## Follow-up corrections

Parser and Execute user failures use catalog exceptions with logical locations.
Missing SQL clients, missing script files and failed Bash now raise `TaskConfigError`;
native causes remain attached where present. Bash emits the shared warning `W007`.
Under `<setup rngSeed>`, a `<execute>` Python script that draws entropy while it loads (a module-level call,
a default argument, an entropy import inside a function or class body) emits the shared warning `W008`
with the script name and line; nothing is rejected, and Build's deterministic replay stays the hard check.
A generator that the script only stores (alone, in a container, in a conditional expression, through a walrus,
or in a lazy wrapper such as `map` or an imported `itertools.islice`) is not reported. A generator default argument
stays reported, as a decorator argument does: a call while the script loads consumes it before the seed applies.
W008 is a static scan, not an execution trace. It can miss a module-level `global islice` in a function later called
at module load, an `it.islice = list` mutation, a star import that replaces a lazy name, dynamic rebinding through
`globals()`, `setattr()` or `exec()`, and a shadowed lazy name called before a later re-import. These are known
limits; seeded Build replay remains the hard check, and authors should avoid rebinding lazy `itertools` names.

File source readers name only the file, never the host path. A file that is not an `.xlsx` workbook fails with
`I197`; a fixed-width (`.fcw`) file without a valid `# name[width],...` first line fails with `I198`. The error
names the file, not its directory. An empty or zero-weight `.wgt.csv` fails with `I102`. A JSON source with `NaN`,
`Infinity`, `-Infinity` or a number above the largest float still reads as a float, as in EE: CE's JSON exporter
writes `NaN`, and CE reads that file back.

Build and raw XML verification reject XML over 1,000,000 characters with a typed
`limit` diagnostic, rather than leaking an internal validation exception. Compile
alone still proves syntax and does not promise bounded execution.

For changes shared with EE, run the paired `test_bounded_descriptor_size.py` cases
and full-capture negatives in both editions. Keep registry/runtime adapters local.
CE roles, derived counts, caller requirements and replay/smoke remain explicit
edition differences; matching protocol labels do not make requests interchangeable.

### Build row limit (#426)

`build_request_v5.max_count` changes from `integer, default 10` to `integer or null,
default null`. The version stays `"5.0"`. Omit the field rather than send `null`:
CE before this change and EE reject `null`. When the field is omitted, Build derives
the limit from the declared total: literal counts, the literal count of a source, and
the producer rows of a memstore readback whose producer has a literal count and
no source; a nested literal count multiplies the bound of its parent (at least 10,
at most 2000). Every `<condition>` branch counts in full,
so the limit can be higher than a run. A product
without such a bound (a file source without count, a script count, a count range)
keeps the limit 10. An explicit `max_count` below the declared total is refused
before execution. Old files stay valid; a file that omitted `max_count` with more
than 10 declared rows was rejected and is now ready. `datamimic run` ignores
`max_count`, and the XML does not change. EE has no Build v5 yet; an EE port must
derive the limit the same way.

### Failed assert (#420)

A failed `<assert>` rejects Build with `I895` at the assert line, keeps the
products that completed before it and lists the other checks as `not_executed`.
`expected` carries only a literal assert message: text without `{`, `}` or `__`, at most
200 characters. It is author text from the descriptor file, never a resolved value.
`datamimic run` uses the same rule (#438). For any other message it prints
"The message of the <assert> at line N is not shown" and the name of the descriptor file.
Before, the run printed the resolved property value. The rule now lives in the engine;
Build calls it (`AssertStatement.literal_message`), so both use the same literal rule.
The `review_artifact` of a stopped run lists each workspace file that the run read
before the assert, with its digest, as a ready Build does. A changed source file
changes the artifact. Every other EVIDENCE rejection of a failed run, for example a
`child_execution` from a condition that raises, lists the read files in the same way (#445).
Before, its artifact listed only the project files. A `<variable source>` of a product after the assert is not read
and not listed. Build counts the rows of a top-level `<generate source>` before the
run, so that file is listed also after the assert. An `<assert>` tag over several
lines reports its last line; the runtime and Build read the same line.
A nested `<generate>` inside an outer `<generate count="0">` is not registered by the
engine, so its checks are listed as `not_executed` even when the outer product
completed before the assert. Build does not rebuild the empty descendants of a stopped
run. The result errs on the side of fewer checks, and Build still rejects.

### File-source row and column selection (#447)

`<generate>` and `<iterate>` accept two new optional attributes on a file source.
Descriptors without them do not change.

| Attribute | Rule |
|---|---|
| `where="<python bool>"` | Keeps the rows for which it is true, in file order, before count, `cyclic`, distribution, paging and worker chunks. Without `count` the count is the number of kept rows. It reads one row: bare column names, `this` and the expression functions; no `parent.`, variables or setup names. Every clock read and every random draw is refused (`I832`, "where reads one row and must not read the clock or draw random values"), also in an unseeded run; `random.Random(<seed>)` stays allowed. A result that is not a bool fails with `I507`. |
| `columns="a, b"` | The source columns that go into the output, in this order. The other columns stay readable as row variables (bare name, `this.<column>`, `parent.<column>` in a child). A key with the name of an unlisted column writes it. `columns=""` copies none. A blank entry or a repeated name is refused by the model. |

| Code | Name | When |
|---|---|---|
| `I199` | `GENERATE_ROW_SELECTION_FILE_ONLY` | `where=` or `columns=` on a memstore or database source (a database filters with `selector=`) |
| `I200` | `GENERATE_ROW_SELECTION_SOURCE_SCRIPTED` | `where=` or `columns=` with `sourceScripted`, also through `<setup defaultSourceScripted>` |
| `I209` | `SOURCE_COLUMN_UNKNOWN` | a `columns=` name that no row of the file has (a file without rows is not checked) |

The model refuses `where`/`columns` without `source` (`DM214`) and `where` with `offset`
(`DM218`); lint, dry-run and Build report these central rules. `I199`, `I200` and `I209` are
runtime refusals. The count and the read share one set of checks (#994), so a read refuses
the same inputs as the length pass; lint does not open the file and does not report them. `datamimic run` reports all three. Dry-run and Build
report `I200` and `I209` directly in `diagnostics[].code` (tested); a
Build of a memstore read needs its producer and consumer roles first, so `I199` is
tested with `datamimic run` only. Build counts the kept rows in its bounded run. A run that keeps more
than `max_count` rows (default 10 for a file source without count) stops with `I800`
instead of a capped capture. An ordered read with `where=` loads the kept rows once
for each worker chunk, not once for each page. A `.wgt.csv` with a header at `<generate>`
is a plain table, so `where=` can read its weight column.

### Natural acceptance spellings

Build accepts `min` and `max` for the `minimum` and `maximum` of a `range`, and
`"result_type": "boolean"` for `"bool"` in a `row_condition`. Build checks and dumps the
canonical names. The published `build_request_v5` schema and `reference --topic expectations`
list both spellings; `min` beside `minimum` is rejected. `minimum` and `maximum` no longer list
`min` and `max` in `x-datamimic-repair-aliases`. EE Build must accept the same spellings before
a CE-ready `build.json` is EE-ready.

`values="LOW,MEDIUM,HIGH"` on a `<key>` or `<variable>` now gives the strings `LOW`, `MEDIUM` and
`HIGH` in Build and in `datamimic run`; before, both rejected it. The rule applies only when every
comma-separated part is a plain ASCII name (letters, digits, underscore) and no part is a Python
keyword. One name alone, a space, a quote or `True` in the list keeps the error. The one parser is
`parse_literal_values`; EE must read the same form before such a descriptor is EE-ready.

### Generator arguments as attributes (#456, #458, #459, #460)

A `<key>` passes `min`, `max` and `granularity` to its generator:
`<key name="age" generator="IntegerGenerator" min="18" max="65"/>` builds
`IntegerGenerator(min=18, max=65)`. The call form stays valid, and both forms give the same rows
for the same `rngSeed` (`tests_ce/scenarios/s26_key_generator_attributes`). Before, the model
refused `min`/`max`/`granularity` next to `generator=` (`DM214`, `DM218`).

- The constructor signature decides what a generator takes. `IntegerGenerator` takes `min`/`max`,
  `FloatGenerator` also `granularity`, `DateTimeGenerator` takes its text bounds as written
  (`min="2026-01-01 00:00:00"`). A numeric parameter reads the attribute as a Python literal.
- `distribution=` next to `generator=` is refused (`DM218`); write it in the call.
  `granularity` alone still needs `min` or `max` (`DM214`).
- `type=` next to the attribute form casts the drawn value. The numeric `type=` gates of `min`,
  `max` and `granularity` (`DM220`) do not apply when `generator=` is present (#458):
  `<key type="string" generator="DateTimeGenerator" min="2026-02-01 00:00:00" .../>` is valid.
- `minLength` and `maxLength` are the `min_len` and `max_len` arguments, as in the
  `type="string"` form (#459): `generator="StringGenerator" minLength="8" maxLength="12"` builds
  `StringGenerator(min_len=8, max_len=12)`. Before, Build was ready and ignored the lengths.
  `minLength`/`maxLength` now need `type=` or `generator=`, refuse the other value sources
  (`DM218`), and without `generator=` need `type="string"` or `"binary"` (`DM220`).
- `<variable>` and `<element>` take the same five attributes (#460,
  `tests_ce/scenarios/s27_variable_generator_attributes`). On `<variable>` each needs
  `generator=` (`DM214`): a variable has no `type=` range. Before, `<variable>` refused them
  (`DM103`), and `<element generator=... min= max=>` was Build ready and ignored the bounds.

| Code | Name | When |
|---|---|---|
| `I438` | `GENERATOR_ARGUMENT_UNKNOWN` | the generator has no parameter of the attribute's name, for example `IncrementGenerator` with `min=` |
| `I439` | `GENERATOR_ARGUMENTS_IN_TWO_FORMS` | `generator=` is a call (also `IntegerGenerator()`) and the element has `min=`, `max=`, `granularity=`, `minLength=` or `maxLength=` |

A bound that is not a literal, or an unknown generator name with these attributes, gives `I436`
(`GENERATOR_CREATE_FAILED`). The messages name the element tag (`<key>`, `<variable>`,
`<element>`), the element name, the generator class and the attribute as written, never the value. These are runtime refusals: `datamimic run` reports them, and Build reports them
in `diagnostics[].code` (tested). Lint does not report them.

### Each included step has its own seeded stream (#463)

This changes the data of seeded projects. Before, each `<include>` restarted `Random(rngSeed)`, so two steps that
drew random values gave equal values: for one seed, step A and step B returned the same list. Now an included
step draws from `Random(k)`, where `k` comes from SHA-256 over the seed and the step key. The step key is the
include path after `posixpath.normpath`, plus how often the including context ran that path before (`#0`, `#1`).
A nested step key starts with the key of its parent step.

- The entry file does not change: it keeps `Random(rngSeed)`, and a step does not advance it. A project without
  `<include>` gives the same rows as before. All 20 scenarios of `tests_ce/scenarios` before #463 give the
  same rows. Their steps draw nothing from the step stream.
- Changed: every seeded draw in an included step, also in a step that an `<include>` inside a `<generate>` runs
  once per row. This includes random keys, `fake.*` and `random.*` in expressions, entity variables, `values=`
  and weighted picks, the row order of a source read with the default `distribution="random"`, a library that
  the step itself loads with `<execute>`, and a library generator that takes `context`.
- Not changed: a function of an `<execute>` library that the entry loads. It keeps one stream for the run, and
  each step that calls it continues that stream. To draw it from the step stream, execute the library inside
  the step.
- Draws on the step stream do not change when other steps move, when a step is added before it, or when the
  project moves to another directory. Entry library functions are the exception: their values follow the call
  order. `./model/a.xml` and `model/a.xml` are the same step. A step that runs twice gets two streams; when the
  two runs swap their places, their rows swap too.
- The step key is the include text, not the file. Renaming a step file, or changing the case of its path,
  changes its rows. Backslashes are not normalized: `model\a.xml` and `model/a.xml` are two steps. Portable
  projects use `/`.
- The Hash converter key and other `RunSeed` keys do not change: equal input hashes equal in every step.
- `rngSeed` on an included `<setup>` still has no effect. Unseeded runs do not change.

Re-capture golden files of seeded projects that draw random values in an included step. The Build replay and the
second run in `tests_ce/scenarios` stay identical. Cases: `tests_ce/scenarios/s29_included_step_streams` (Build) and
`tests_ce/integration_tests/test_included_step_seed` (an include inside a `<generate>` and a step that runs twice,
which Build refuses, and the library cases).

### A source that ends inside a row (#450, #451)

A non-cyclic `<variable source>` or a generator that ends stops the rows without an error. Two cases changed:

- A `<nestedKey type="list">` ends with its last full element. Before, it added an empty or partial element:
  `count="{3}"` over 2 rows gave `[{a}, {b}, {}]`. Now it gives `[{a}, {b}]`. Build reports the product as
  `validation` ("a <nestedKey> list ended before its count"), also for a count expression and a source list.
  A dict nestedKey keeps the keys made so far, as before.
- When the source ends after a child `<generate>` ran in that row, the run drops the child rows with the parent row.
  Before, the capture and a memstore kept them as orphans. File exports were already correct.

Cases: `tests_ce/scenarios/s34_source_end_drops_children`, `tests_ce/scenarios/s35_nested_key_source_ends` and
`tests_ce/integration_tests/test_source_end`.

### An item of a list reads as a row (#441)

An expression reads a dict item of a list by dot and by key, as it reads a source row. This applies to a list that a
script builds, a list of source rows and a list in a list, and also in `where=`. Before, only a list that the
expression reached through `this.`, `parent.`, `root.` or a row field held rows; a bare list held plain dicts, so
`lines[0].qty` failed. `lines[0]['qty']`, `dict(item)`, `str(item)`, `item == {...}` and `{...} in lines` give the
same results as before. Three differences remain:

- An expression reads a copy of the list. `lines.append(x)` in an expression does not change the variable.
- A row has no `items()` or `values()` method, because a field of that name wins. Use `dict(item).items()`.
- A list that an `<execute>` script binds at module level stays the script's own list of plain dicts, because
  script code that gets it as an argument expects dicts.

Case: `tests_ce/scenarios/s36_script_list_rows`.

The same rule covers a `<nestedKey type="list">` that a later script of the record reads by its bare name (#478):
`{b.branch_id: b for b in branches}` and `{b.branch_id: b for b in this.branches}` give the same rows. Before, the
bare name gave plain dicts and `b.branch_id` failed with `I832`. Case: `tests_ce/scenarios/s38_nested_key_list_rows`.

### Malformed weighted sources (#448)

A `.wgt.csv` source that the reader cannot split into a value and a number weight fails with `I102` and the file name.
The message holds no value and no host path. Before, these files gave a raw pandas `ValueError`:

- an empty or non-number weight on a line after the first, such as `A|`;
- a line with three columns, or a file in which no line has a weight column, such as a pipe file read with
  `separator=","`. A file of values without weights is such a file: give each value a weight.

A first line is a header only when its weight is a name, such as `role|weight` (ADR-029). An empty weight is no name.
A headerless file is the standard form, so a first line `A|` is data and fails with `I102`, as on a later line.
Before, the reader took that line for a header and dropped the value `A` without an error. A line without a separator
(`A`) still gets the weight 1 when another line has a weight. Case: `tests_ce/scenarios/s37_weighted_source_inputs`.

### `distribution` on a weighted entity variable (#452)

A `<variable>` over a `*.wgt.ent.csv` file draws one row by its weight column. Such a variable
with `distribution="ordered"` (or any other value but `random`) now fails with `I830`. Before, the attribute had no
effect and the draws did not follow the file order. Remove `distribution`, or read the file as an `.ent.csv` to get
the file order.

### `<generate source="*.wgt.ent.csv">` draws by weight (#452)

A `<generate>` over a `*.wgt.ent.csv` file now draws `count` rows by the weights of its `weightColumn`, with
replacement, as EE does. Before, it read the file as a plain CSV: every row once, in file order, with the weight
column as data. The output rows now have no weight column. The statement needs `weightColumn` and an explicit
`count`, and refuses `distribution` other than `random`, `unique`, `cyclic`, `offset`, `where`, `columns` and
`sourceScripted` with `I983`. A file without that column, without rows or without a weight above 0 fails with
`I865`, `I867` or `I868`. `weightColumn` on another `<generate>` source fails with `I983`. To keep the old result,
rename the file to `.ent.csv`. Case: `tests_ce/scenarios/s46_weighted_entity_generate`.

### One product name at every depth (#442 T4)

The run capture (`DataMimicTest.capture_result()`) and the Build evidence name each product by its own `name`.
Before, a product nested two or more levels deep kept its parent name: `stores|shelves` for
`regions > stores > shelves`. Expectations and roles already used `shelves`. A test that reads
`result["stores|shelves"]` must read `result["shelves"]`. Two nested products with the same name share one
capture key, as at the second level before; Build refuses such a model. Case: `tests_ce/scenarios/s36_three_level_names`.

### A child key that reads a parent variable (#442 T1)

A child `<key script="parent.zone">` that reads a `<variable>` of the parent is ready. Before, Build rejected it
with `input` "Parent reference names an unknown field", while the run worked. The variable is no output field, so it
joins nothing; a key copy such as `parent.depot_id` groups the child rows. A name that is no key, no `columns=`
column and no variable of the parent (for example a source column that nothing declares) stays rejected, and the
remediation now names both working forms. The per-parent remediation says that a variable copy does not group, and
that a child with several parent copies needs a `foreign_key` role. Case: `tests_ce/scenarios/s37_parent_variable_reference`.
An expectation or role on an undeclared field ("Expectation references an unknown field") now also says, for a product that reads a file
source, that `columns=` declares a column of that source (#479). A generated product keeps the text without it.

### A setup-level variable with storage= (#442 T3)

`lint`, `dry-run` and Build reject a `<variable storage=...>` directly under `<setup>` with `DM102`. The remediation
says to move the variable into the `<generate>` that reads it and shows the file lookup. Before, only the bounded run
failed, with `child_execution` (`I830`) and the generic text "Use a supported source or adjust the configuration".
`datamimic run` still fails with `I830`. Case: the negative `the_lookup_variable_goes_inside_the_generate` of
`tests_ce/scenarios/s31_file_lookup`.

### Engine warnings as authoring diagnostics (#404)

`dry-run`, `run` and Build now show the catalog warnings `W007` (Bash execution) and `W008` (a seeded script draws
while it loads) in `code`, with `severity: "warning"` and `phase: "evidence"`. For `W008`,
`location.script_file` and `location.script_line` carry the position, and `path` is
`["script", "<file>", "line", <n>]`. The remediation is the catalog resolution.
A warning never rejects. Build shows `W008` next to the failed replay gate.
`W002` (`<echo>`) is not shown, because its text can hold a property value. The bounded child collects the
warnings with `collect_task_warnings` (`datamimic_ce.errors`); the log keeps one line for each message, as before.
Cases: the negative `draw_while_loading` of `tests_ce/scenarios/s14_seeded_library_random` and
`tests_ce/unit_tests/test_authoring/test_load_time_entropy_build.py`.

### One literal rule for fixed_value and allowed_values (#476)

`fixed_value` now matches a captured date or datetime by the ISO literal rule of `allowed_values`. Before, a date
capture `2026-03-01` failed `"value": "2026-03-01"` and passed `"values": ["2026-03-01"]`. A date matches
`YYYY-MM-DD`; a datetime matches `YYYY-MM-DD` with `T` or a space and `HH:MM:SS`, with a fraction of 1 to 6 digits.
An offset, `Z`, minute precision and a compact form never match. Every other value compares by type and value, so
the literal `1` does not match a `True` capture. Case: `tests_ce/scenarios/s38_temporal_literal_match`.

### An `.upsert` or `.update` target is a declared sink

A target such as `ledger.upsert` or `ledger.update` now counts as a declared database or MongoDB sink, the same as a
plain `ledger` target. Before, Build looked up the whole text `ledger.upsert` in the client declarations and found no
sink. A project that already writes with `.upsert` or `.update` and has no expectation on that sink now gets the coverage
gap `unchecked_declared_sinks` and the outcome `ready_with_gaps` (exit code 3 on the CLI). Fix: add an `exact_count`
expectation with a `declared_sink` subject for the client and entity, as in `tests_ce/scenarios/s60_update_sink`.
A `.delete` target is still not a sink.

### createTable creates the sink table (P10)

`<generate createTable="true">` creates its database table when the table is missing. Each direct-child `<id>` is a
primary-key column (several make a composite key); every other field stays a `<key>`. Without `createTable`, `<id>`
is a plain alias of `<key>` as before. DM JSON now keeps the kind `id` (decompile and compile no longer turn it into
`key`). Before, a database target
failed with `table_not_found` until a hand-written DDL script ran outside the proof. The run creates the table once,
before the first row, with SQLAlchemy for the client's dbms. It never alters or drops a table.

- `I984` (`OPERATION_CREATE_TABLE_INVALID`): no `<id>` element, no database (RDBMS) target, a dbms
  other than `sqlite` or `postgresql` (their inferred TEXT keys and NUMERIC columns are invalid or rounded
  elsewhere), an `.update` or `.delete` target, a nested generate, or a column without a type (only null values, mixed value types such as `10` and `10.5`, or a value type other than `str`, `int`, `float`, `bool`,
  `Decimal`, `date`, `datetime`). Fix: write the primary-key field as `<id>`, add the database target, or set
  `type=` on the key. A `createTable` value other than `true` or `false` fails as a model error; `createTable` on `clear` or `drop` fails with `I928`.
- `I985` (`OPERATION_TABLE_DRIFT`): the table exists without a column that the generate writes, or with another primary
  key. The message lists the missing columns and both primary keys. Names are compared exactly. Extra columns
  are allowed, and column types are not compared. A later page that writes a
  field the created table lacks fails too, instead of losing the field. Change the model, or migrate
  the table outside DATAMIMIC.

Build stays read-only and shows the planned statement in `planned_operations` (`client`, `entity`, `ddl`). `run-project` lists the new side-effect kind `schema` with the name
`<client>.<entity>`. Case: `tests_ce/scenarios/s59_create_table`.

## Public contract

Persist XML as the executable project. `DmJsonDocumentV1` is an in-memory agent
representation of one XML file. Expectations and roles live in the project's
`acceptance/build.json`, beside the XML they prove. `ce_version` identifies the installed CE version.
The diagnostic envelope uses `code` for the catalog issue, `rule` for the DM check,
and `location` for the position; it has no `ce_error` field.

| Old entry | Replacement / consumer | Verification to retain |
|---|---|---|
| `AuthoringSpecV1`, `authoring.spec`, `ScaffoldRequest/Result` | Project XML + `acceptance/build.json` (`BuildRequestV5`), discriminated Ready/Rejected | Counts, roles, nested FK, memstore readback, time series, decimal/constraints |
| Root `scaffold`, `authoring.api.scaffold` | `create_authoring_application().build` | Full capture acceptance; explicit caller requirements with origin |
| `api.check`, `api.run` | Application-owned lint and bounded execution through CE ports | Parser diagnostics, per-generate caps, timeout/cleanup |
| `api.capabilities`, `api.reference` | Application capabilities, typed lookup, reference, schema, document_schema | CE registry projections and exact running DTO schemas |
| CLI `scaffold`, top-level authoring commands | `datamimic authoring {version,schema,capabilities,capability,reference,compile,decompile,build,lint,dry-run,run,export-contract}` | File/stdin/JSON, exit codes and bounded limits |
| MCP scaffold/discovery/check/bounded-run tools | Build, Compile/Decompile and discovery over the same application DTOs | Optional installation, stdio purity and transport parity |
| `datamimic run`, Domain/demo/Python runtime API | Existing owner and command retained | Seeded output, resources and normal runtime behavior |
| `DomainError`, `InvalidLocaleError`, `DomainErrorCode` | Same CE identities plus portable catalog/factories | ValueError ancestry where present, to_dict/path/hash/hint/details/locale and pickle |

The Python facade publishes the application and factory; typed requests and results
live under `authoring.domain` and discovery methods belong to the application. CE Build adds typed `product_roles`,
origin-tagged `acceptance_requirements`, and `verification` options for smoke/replay.
Roles are proof input, never runtime XML attributes or a second stored model.

CE proof DTOs live in `authoring.domain`:
- `ProductRoleDeclaration(product, field, list_field, role)` carries discriminated
  identifier/FK/timestamp/value roles; FK retains parent product/field identity.
- `AcceptanceRequirement(expectation, origin)` carries model/caller/derived origin.
  Legacy derived count/range/allowed-values, per-parent and nested-list checks are
  exported explicitly, then checked against new projection; none may disappear.
- `BuildVerificationOptions(smoke_export=False, deterministic_replay=False)` and
  `BuildVerificationEvidence` retain distinct `not_requested`, `not_applicable`,
  `blocked`, `failed`, `passed` outcomes for each gate.
- Legacy `product + list_field + field` subjects map to explicit nested-list
  subjects; per-parent checks keep their root-row boundary and parent field.

Build rejects unknown role subjects, conflicting requirements and missing
mandatory count/relationship/readback proof. Optional fields cannot weaken those
checks. Decompile returns syntax only; it cannot invent the omitted role facts. It does not publish concrete adapters or
copy all EE exports. Ports are Codec, Catalog, Validator, BoundedPolicy, Executor;
bootstrap chooses implementations. Application never imports adapters. Domain and
Projection perform no filesystem or Runtime operations. Existing CE parser,
Runtime session and IO owners keep their paths.

## Transfer matrix

| Reference part | Decision | CE owner / reason |
|---|---|---|
| Authoring `__init__`, `bootstrap`, `application/{app,use_cases}`, `ports` | CE-adapt | Runtime-free facade, injected ports, CE composition |
| `domain/{common,dm_json,requests,diagnostics,document_identity,validation}` | CE-adapt | Typed CE identity and CE proof extensions; supported Pydantic APIs |
| `domain/{expectations,acceptance,acceptance_evaluation,acceptance_projection,row_conditions,parent_references}` | CE-adapt | Shared subjects plus retained nested-list/count/role/relationship protection |
| `domain/{capabilities,reference,rules}` and pure projections | CE-adapt | CE registry facts, diagnostics and discovery; no EE capability inventory |
| `domain/{environments,environment_bindings}` | CE-adapt | Existing CE connection profiles; only CE-supported clients |
| `domain/{spec,fields,products,sources,targets,plan,usage_examples}`, teaching model adapter | CE-adapt where needed | Internal teaching only; never restore a second public intent compiler |
| `adapters/dm_json_codec` | CE-adapt | CE model registry supplies kinds, aliases, properties, content and children |
| `adapters/{catalog,teaching_specs}` and teaching resources | CE-adapt | Curated CE examples only; codec compiles requested examples lazily |
| `adapters/{workspace,validator}` | CE-adapt | Symlink containment and in-memory CE parser; logical descriptor identity |
| Bounded policy/preflight/executor/runtime/child/diagnostic adapters | CE-adapt | CE session, memstore, profiles, exporters and process cleanup; preserve CE bounds |
| `local.py` | Obsolete for transfer | CE composition has one facade; no additional local API wrapper |
| Portable Errors base/context/contracts, codes, definitions, guidance, formatting/factories | CE-adapt | Preserve CE domain types; stable shared code numbers; logical locations |
| Parser/include/task/source/exporter/generator/condition/state-machine/operation warning catalogs | Adopt relevant entries | Only entries integrated into reachable CE paths; no unused catalog completion claim |
| Client/vendor fallbacks and expression diagnostics | CE-adapt relevant entries | Backend classification stays in IO; explicit portable facts enter Errors |
| Error docs generator | Obsolete for transfer | No new documentation framework; maintained CE migration/usage docs suffice |
| Redis/Rust/ML/Kafka/RabbitMQ-specific types, settings, teaching examples and catalogs | EE-only | No runtime import, published CE capability or blanket relicensing |
| Old CE compiler/spec/scaffold transports and repair guidance | Retire at cutover | One-time migration first; no runtime shim or second active compiler |

Copyright stays with Rapiddweller. Only the explicitly transferred scope receives
CE MIT wording. Other EE packages and data are not relicensed.

## Proof and bounded semantics

| Operation / fact | Meaning |
|---|---|
| Compile/decompile | Lossless supported syntax, deterministic normalization; no execution claim |
| Raw XML bounded run | Keep CE per-generate-instance capping, including nested/dynamic/ranged counts |
| Build | No Ready without required complete capture and acceptance, even with no explicit expectations |
| Samples | Bounded display only; sample length is not total count |
| Smoke requested | Same first full capture as acceptance; exercise actual CE exporter dialect/encoding/chunks/final counts |
| Replay requested | Exactly one additional complete capture; explicit seed; compare all rows/order/counts/products |
| Replay omitted | `not_requested`; never `passed` |
| Isolated external target | Captured evidence only; no external DB/write/readback or sandbox claim |
| Missing/mixed/scalar rows, bad count/provenance/completeness | Reject at child boundary before all consumers; do not filter rows |
| Timeout/crash/bad reply/cleanup failure | Separate typed failed evidence; terminate/reap descendants |

Read-only policy and target isolation apply recursively to loaded/includes too.
Fail closed when completeness or bounded eligibility is unproved. Never inject a
count into persisted XML just to obtain Ready. A passing smoke/replay cannot erase
another failed gate. CE before/after compares CE data semantics; CE/EE compares
shared language/contract semantics, without requiring identical random values.

CE and EE codecs preserve decoded Unicode and whitespace-only leaf text. CE raw
XML strings are Unicode; EE raw XML retains its established byte/declaration
contract. Shared issue codes remain stable; CE I825 omits generated values from
public error text.

Portable runtime diagnostics retain codes, logical descriptor identity and repair guidance.
They omit evaluated expressions, constructor arguments and automatic record dumps.
Explicit descriptor output and Python exception causes retain their contracts.

A constructor returning a non-Converter now raises `TaskConfigError` (`E013/I840`).
Callers that caught `TypeError` must catch the portable type. Native construction
failures remain available as causes.

Bounded resources use contained opened handles, including properties substitution
and cached file reads. Installed Domain datasets are read through their own loader;
custom `DATAMIMIC_DOMAIN_DATA`/`DATAMIMIC_ROOT` overrides reject bounded execution.
Connection profiles are workspace-local. Build and dry-run prove a project: the entry
descriptor plus its literal, setup-level include graph (`.xml` steps and `.properties`),
read from the workspace. Expectations and product roles address products of every file;
product names stay unique per project, clients belong to the entry, and memstore
producer facts span the whole graph. Property-expanded sources can still
hit the pre-existing static unknown-source lint rule; executor support alone does
not prove public Build eligibility.

Bounded SQL sources use a conservative query subset and backend read-only transactions
(PostgreSQL, MySQL, Oracle, SQLite); SQL Server reads reject. MongoDB blocks parsed
write/script operations. These controls do not sandbox arbitrary Python or privileged
backend extensions. A setup-level Python library in `<execute>` is admitted after a
static check (data-module imports only, no file or dynamic-code builtins, and under
`rngSeed` no imports inside a body). That check is no sandbox either; a seeded model
that loads Python always runs deterministic replay. Float-backed decimal ranges retain the former 15-place proof
limit. Compile support, bounded proof and real target delivery remain separate.

## Legacy intent models

There is no automated migration from the retired intent compiler. Re-author each
model as a project: write its XML as `datamimic.xml`, declare its expectations and
roles in `acceptance/build.json`, and run `datamimic authoring build <project>`.
Only `outcome: "ready"` establishes readiness. Keep the original until its data
matches the new project's output.

## Destructive database operations (BC-4.0-016)

CE 5.0 adds `clientId.clear` (every RDBMS row or Mongo document) and `clientId.drop` (Mongo collection); see I928
for the shape rules. A `delete` that reads a database `source` now needs a `selector`. Without one, the delete would
remove everything the source returns, so it fails with `I928` before any database access. Migrate each such model:

| Before | After |
|---|---|
| `<generate type="users" source="mongodb" target="mongodb.delete"/>` | `<generate targetEntity="users" target="mongodb.clear"/>` |
| `<generate source="db" sourceEntity="t" targetEntity="t" target="db.delete"/>` | `<generate targetEntity="t" target="db.clear"/>` |

A `delete` on generated rows (no `source`) or on a file source is unchanged: it deletes by the row keys. A selector
with an empty Mongo filter (`filter: {}`) still works as a delete; prefer `mongodb.clear` for that intent.

A blank `selector` or `iterationSelector` (empty or whitespace only) on a database source holds no query. It fails
with `I196` before any database access: remove the attribute, or give a query. A blank selector on a `delete` still
fails with `I928`. A read of a `<generate>` source enforces `I196` as the count does (#994).

## Offset on a memstore or a database client (#994)

`offset` applies to file sources only. A `<generate>` that sets `offset` on a memstore fails with `I912`
(`GENERATE_OFFSET_UNSUPPORTED_MEMSTORE`). On a database client it fails with `I913`
(`GENERATE_OFFSET_UNSUPPORTED_DATABASE_CLIENT`). A nonzero `offset` fails before either count or read. `offset="0"` stays valid.
Before, only the read made the check. An `offset` at or beyond the row count gave a count of 0, so the read never
ran and the model passed. It now fails. Migrate: remove `offset`; for a database use a `selector` with an SQL or
Mongo skip.

## Candidate validation and relationships (#993, #1005, #1007)

These operations help an agent change a project in several files. They are static: none of them runs the model.

| Operation | CLI / MCP | Writes files | Notes |
|---|---|---|---|
| `inspect_relationships` | `authoring model-relationships` / `datamimic_model_relationships` | No | Five evidence flags that do not exclude each other: `declared`, `resolved`, `required`, `observed` (always `false`), `unresolved` (reasons). Mechanism: `exact_parent_copy`, `declared_foreign_key` or `lexical_nesting`. `--product` keeps the relationships of one product as child or parent. `--identify` adds revision-bound IDs. |
| `validate_candidate` | `authoring validate-candidate` / `datamimic_validate_candidate` | No | Overlays a JSON list of `path`, `content` and optional `expected_revision` on the project in memory. Returns the files checked, diagnostics and the relationships. |
| `apply_candidate` | Python only | One file after another, POSIX only | Needs `expected_revision` on every edit. Validates first; writes only on `ready`. Not atomic: `partial_failure` lists `files_written`. |

`expected_revision` is the SHA-256 (hex) of the current file. A stale value, a duplicate or non-portable path, a file
that the project does not include, or an oversized file is `rejected`. A `ready` validation is not a Build proof:
it creates no rows and checks no seeded replay or data expectation. Run `datamimic authoring build` after the edits.

```bash
datamimic authoring model-relationships ./my-project --product rooms
datamimic authoring validate-candidate ./my-project edits.json
```

## Memstore read and write entities (#422)

In CE, `type` never sets the memstore entity that a product writes. On a `<generate>` that reads `source="mem"`,
`type` names only the entity it reads. The entity a product writes is `targetEntity`, else the product name.
Before CE 5.0, `type` also set the written entity, so a step that read one
entity and wrote the store appended its rows to the entity it read. A read of an entity that no product wrote now
fails with `MissingMemstoreProductError` instead of a log line and zero rows. `mem.entityCount` stays lenient.

| Before | After |
|---|---|
| `<generate name="slots" source="mem" type="demand" target="mem">` wrote `demand` | it writes `slots` |
| to keep the old routing | add `targetEntity="demand"` |

EE differs: it still writes `targetEntity`, then `type`, then the product name (see
[edition alignment](../architecture/inner/edition-alignment.md)). For a project that runs in both editions, read with
`sourceEntity`, write with the product name or `targetEntity`, and do not put `type=` on a memstore source. Build
names the cause when no product, or more than one product, writes the entity a memstore source reads.

## Enforcement and closure

Use the current upstream ArchKeel 3.0.1 pin with Python 3.11.12, as approved in
the [independent reader review](../architecture/refactoring-study/experiment-2/archkeel-3.0.1-review.md).
The adoption phase
[Amendment 214](../architecture/refactoring-study/experiment-2/amendment-214-ce-authoring-measurements.md)
and its 2.0.0 observations remain historical. Current-base integration requires fresh
3.0.1 baseline and merged-source evidence plus independent review; do not relabel
old measurements or receipts. [Amendment 215](../architecture/refactoring-study/experiment-2/amendment-215-current-base-reader.md)
records the reviewed first-merge measurements and strict controls.
[Amendment 216](../architecture/refactoring-study/experiment-2/amendment-216-windows-snapshot.md)
binds the Windows snapshot correction and tightened current ceiling. Existing public entries stay only until their
consumers migrate; future APIs are `planned`.
Promote them when implemented and remove retired entries with their callers.
Module declarations/layouts track real implementations when introduced, without
placeholder source modules. The stricter Application-to-Adapters target may expose
existing violations until the port migration; these are not accepted new grants.

Complete assignment/requires/interfaces and forbidden dependencies cover structural
boundaries. Runtime purity, row completeness, format semantics, factory integration
and serialization require behavior tests and independent review; structural PASS
alone cannot prove them. Check positive, forbidden-crossing and missing/empty scan
controls with the same pin. Keep existing architecture evaluators until equivalent
replacement evidence exists.

Closure requires focused and broad CE checks, baseline-bound output comparisons,
installed-wheel Python 3.11/current and lowest-Pydantic checks, true spawn and MCP
profiles, independent target/integration review and full CI on the final PR head.
Missing mandatory evidence keeps the work open. Raw private evidence stays outside
Git. Current guides/fixtures/repair text migrate with Python/CLI/MCP consumers.
