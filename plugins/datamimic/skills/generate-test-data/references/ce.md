# Local CE authoring

Connected `datamimic_*` tools: each authoring command below is the tool named after it
(prefix `datamimic_`, underscores for hyphens), with the absolute `project` directory on every project tool.
Without the tools, use Python 3.11+ and the CLI belonging to the user's project
environment. Resolve its actual executable once (for example `.venv/bin/datamimic`)
and use that same binary for every call. Run from the user's project, not the plugin
directory. The commands below use `datamimic` as that resolved executable.

## Preflight

For a missing or incompatible project runtime, complete
[project setup](../../setup-datamimic/SKILL.md) yourself, then continue here.

```bash
datamimic authoring version
datamimic authoring reference --topic assembly --name starter
```

The starter must expose a project: `entry_xml` and an `acceptance` with
`version: "5.0"` and `expectations`. If these commands or that contract are absent, complete
the shared setup before writing the model. Continue only with its verified
project CLI; do not substitute another authoring interface.

Use the returned starter as the first candidate. In an empty project, `datamimic_init`
(`datamimic authoring init <project>`) writes it for you and never overwrites a file;
edit the two files, then Build. Live capabilities, schemas and
references own element/entity purpose, attributes, generators and field types.
Narrow discovery to the missing domain/name; do not copy a DSL catalog into the
skill or substitute an external DSL skill. Query only a specific unknown:

```bash
datamimic authoring capabilities
datamimic authoring capability --domain element --name generate
datamimic authoring capability --domain generator --name IncrementGenerator
datamimic authoring reference --topic expectations
datamimic authoring reference --topic expectations --name exact_count
```

`reference --topic expectations` is a bounded index of kinds; pass `--name` to
read one kind's full schema and example. Generator capabilities carry the
parameter type, default and one-line meaning from the live class, so do not add
a hand-written generator argument table.

Use `datamimic authoring schema --name build_request_v5` when the shape of
`acceptance/build.json` is unclear; it is larger than the focused references.

## Build and repair

Keep the selected project root and descriptor-relative resource paths. Root
`.venv`/`venv` directories are runtime environments excluded from snapshots;
model inputs belong outside them. Do not narrow the workspace to an empty
subdirectory to hide a copying failure.

Write the entry as `datamimic.xml` at the project root and the acceptance as
`acceptance/build.json`, then Build the project directory:

```bash
datamimic authoring build "/absolute/path/to/project"
```

The XML follows registered DSL elements and attributes, not the retired
product/field intent vocabulary; `datamimic authoring compile -` turns a DM JSON
draft into it. Put requirements in `expectations` and identity/lineage in
`product_roles`. Independently owned task
checks can use `acceptance_requirements` entries with `origin: "caller"` and an
`expectation`; discover their current schema rather than guessing fields.

For relationships, Memstore and time series, query the running assembly and
expectation references for supported semantics and lineage declarations. Preserve
the requested complete keys, nested shape, per-parent quantities and readback
requirements; do not replace them with weaker checks to obtain readiness.
When a readback has repeated rows or its order is part of the requirement, set
`comparison` on the producer's `identifier` role to `"multiset"` or `"ordered"`
and map one consumer `foreign_key` role to that field. Give both products the
same top-level fields: Build compares complete rows, not just the anchor, and
does not derive a `unique` expectation for this role.
A `<generate source=...>` copies every file column into the output. `where=` keeps
the file rows for which a row condition is true, and `columns=` lists the output
columns; for both and for the place where `datamimic run` writes a file target, read
`datamimic authoring reference --topic learning --name file_sources`. Project
`.ent.csv` files use `|`; leave `separator` unset. If lint, dry-run or Build reports
warning `DM408` (separator mismatch) on a pipe-separated file, remove that attribute (or the
setup's `defaultSeparator`) instead of weakening the expectation. For capability
inspection, `parameters` stays the name list; rich generator metadata is in
`parameter_details`.
A row of a second file by a key (a join) is a lookup, not a filter: read
`datamimic authoring reference --topic learning --name lookup`.
Write a primary-key field as `<id>` and every other field as `<key>`. A database sink
table comes from `createTable="true"` on its `<generate>` (the `<id>` fields are its primary
key), not from a DDL file: read `datamimic authoring reference --topic learning --name database_sink`.
A rule that must stop `datamimic run` is an `<assert>`; Build checks only `expectations`. Read
`datamimic authoring reference --topic learning --name assert_or_expectation`.

Request smoke through `verification` when required. Build replays every seeded
model under other hash seeds; requesting deterministic replay also fails an
unseeded model. Omit `max_count` when every product has a literal count
or reads a memstore back from a literal producer: Build derives the limit from the
declared total (at most 2000). For a file source without count, a script count or a count range
(`minCount`/`maxCount`), set it to the total rows of all products.
Never inject or change a runtime count just to satisfy the proof budget.

Inspect `outcome`, `phase`, diagnostics and complete acceptance/evidence. A
diagnostic `code` identifies the catalog issue (`Ixxx` or `Wxxx`) or an
uncatalogued failure. `rule` identifies the `DMxxx` lint/check when present.
Follow `location`, `path` and `remediation` to repair the reported defect. On a
rejection, repair its reported path using the code/remediation; preserve the
original requirements and relative resource paths. `outcome: "ready"` is the
stopping condition. `artifact.files` lists every project file the proof read
with its digest; retain the response as the proof. Do not lint/dry-run a
successful Build again.
For `run` and `init`, invalid argument or option values detected before work
exit 2; operation failures such as a missing descriptor, run failure or existing
directory exit 1. Text errors go to stderr.

Build exit code 3 means `ready_with_gaps`: repair the gaps before reporting
success. Build and dry-run JSON can contain sample row values; do not share
transcripts of real data.

The `unread_data_files` gap lists a `.csv`, `.json`, `.jsonl`, `.txt`, `.xlsx` or
`.parquet` file that the run did not read. Read it with a source, move it to `docs/`
or delete it. Build exempts `acceptance/`, `conf/` and `output/` at the project root,
a `docs/` or `lib/` folder at any depth, and a file name that starts with `readme`,
`license`, `notes` or `changelog`. Any other folder, such as `evidence/`, is not exempt.

## Projects with steps

Build proves the entry descriptor together with its literal include graph; follow
[project structure](project-structure.md). Expectations and `product_roles` may
name products of any step. Includes must be literal setup-level workspace paths
(`.xml` or `.properties`), product names unique across files, and clients declared
only in the entry. Hand data between steps through a memstore declared in the entry.

## Semantic rules that cause most authoring failures

1. Scope: inside a nested `<generate>` or `<nestedKey>`, a sibling in the SAME
   scope resolves bare, same as `this.` (`this.account_no` and bare
   `account_no` are equivalent there). An ANCESTOR scope's name still needs
   `this.`/`parent.`/`root.` — it does not resolve bare from a descendant,
   and if a descendant redeclares the same name, the ancestor's own bare
   reference still wins (no silent shadowing). `parent.field` reads the
   enclosing record, `root.field` the outermost.
2. `IncrementGenerator` counts per parent inside a nested `<generate>`, not
   globally. Compose unique child ids from the parent key plus the local
   sequence: `script="parent.customer_id * 10 + this.account_no"`.
3. Every `<key>` takes exactly one value source: `type=` with min/max,
   `generator=`, `values=`, `constant=`, `script=`, `pattern=`, `source=`, or
   `string=`. `weights=` requires `values=`.
4. CSV source columns arrive as strings (cast before arithmetic:
   `script="int(parent.branch_id)"`), and the default field separator is `|`,
   not comma. Project data files are UTF-8 and use the pipe, so write no
   `separator=`. Set `separator=","` only on a source that reads an external
   comma file outside the project.
5. Reading a source without `distribution=` shuffles it (RANDOM is the default).
   Use `distribution="ordered"` for source order; only ordered reads page by
   page instead of loading everything. `where=` (one row, no clock, no random draws) filters a file source and loads its kept rows once per chunk and once per parent invocation in a nested generate; `columns=` selects output columns.
6. No `rngSeed` on `<setup>` means every run differs, by design. Seeded runs
   replay identically and force single-process execution. The seed does not fix
   the iteration order of a set of strings across processes: iterate
   `sorted(...)`, a list or a tuple. Build replays every seeded model under
   three other hash seeds and rejects it when the rows differ. This lowers the
   chance that a set order stays hidden; it is not a proof. About 1 in 8
   two-element sets give the same order under all four seeds.
7. `script=` is python. A `<variable>` row is dot-accessed (`row.field`), the
   documented form; mapping access (`row['field']`, `dict(row)`) also works. Nested
   rows need `row.to_dict()` for `json.dumps`. The `__name__` interpolation form
   belongs only inside `string=` and `pattern=`, never in `script=` or `condition=`.
   Rows stored in a `<variable>` list lose dot access: read them by key (#441).
   A name a library binds replaces the engine's name of the same spelling in every
   expression: after `from datetime import datetime`, `datetime` is the class, not
   the module. Import under another name (`from datetime import datetime as dt`).
   A comprehension, generator expression or lambda sees the record's names
   (`sum(1 for r in rows if r == k)`, `lambda: k`): this works in CE 5.0 only; EE
   alignment is tracked separately. On Python 3.11 a field named like an engine
   name (`max`) read inside a comprehension now fails with a hint; before, the
   comprehension silently used the builtin.

Discover value-source choices and rules from the live model and rule registries
with `datamimic authoring reference --topic overview`, then query a narrow topic.

## Python libraries in Build

Build runs a setup-level `<execute>` that loads Python (`uri="lib/x.scr.py"` or
inline code) when the library passes a static check. Write a library of
functions, classes and constants:
- import only data modules (`random`, `datetime`, `math`, `json`, `collections`,
  `faker`, `numpy`, `pandas`, `datamimic_ce.domains`, ...);
- read no files and build no code (`open`, `eval`, `exec`, `compile`, `__import__`,
  `getattr`, `globals`); call module functions qualified (`re.compile`);
- under `rngSeed`, import at module level, never inside a function or class;
- import a member under another name (`from datetime import datetime as dt`): a
  library name replaces the engine's `datetime`, `random`, `math`, ... in `script=`.

A refusal names the file, line and rule; repair the library, not the model.
SQL, shell, `target=`, `script=` and an `<execute>` inside a record stay outside
bounded proof. Every seeded model replays: each replay must reproduce every row,
which also catches draws the static check cannot see.
Load the library in the entry descriptor; names a step loads stay local to it.
A comprehension, generator expression or lambda in `script=` sees the record's names
(`sum(1 for r in rows if r == k)`, `lambda: k`): this works in CE 5.0 only; EE
alignment is tracked separately.

## A model outside bounded proof

If a preserved requirement needs an operation outside bounded Build, retain the
compiled candidate and exact rejection. Do not remove that operation to obtain
Ready. Use its dedicated normal runtime workflow only when the user requested
that execution and its write scope is known. Verify the complete requirements
with independent checks and readback; report actual runtime evidence separately
from the unavailable bounded certificate. Compilation alone remains syntax proof.

## Existing XML and the real run

Decompile existing XML through `authoring decompile` before editing its DM JSON;
supply its requirements for the new Build. An unsupported decompile leaves the
original file intact. Raw XML inspection uses `authoring lint` then
`authoring dry-run`; normal execution uses `datamimic run model.xml`.
Dry-run does not read `acceptance/build.json`; its `--max-count` defaults to 10.

The connected `datamimic_*` tools run the same operations. Pass arguments directly,
for example `{"topic": "assembly", "name": "starter"}` to `datamimic_reference`.
Pass the absolute `project` directory at the top level on every project tool.
For `datamimic_lint`, pass the project-relative `descriptor_path` with the XML
to locate diagnostics and resolve includes from the descriptor's directory.
The `request` wrapper is deprecated; if an older server advertises it as required, nest the other
arguments inside it. `authoring run-project` builds
the project first and then produces the real data; it refuses external targets
unless `allow_side_effects` is true, which needs the user's confirmation of the
named targets. Local `output/` files can be written without that opt-in.
`run-project` can exit code 0 when `build_outcome` is `ready_with_gaps`; inspect
`action_required` and fix the gaps before reporting a clean proof.
Use `build.files` to identify the Build proof and check `build_file_mismatches`
even when `build_outcome` is `ready`: a listed path failed the digest check before or after execution.
