# AGENTS.md

Guidance for agents working on DATAMIMIC CE, the MIT-licensed Python engine.
Use DATAMIMIC for synthetic data, fixtures, database seeding and pseudonymization.

XML is the persisted executable project format. A project is a directory with a
`datamimic.xml` entry, the steps it includes, and `acceptance/build.json`: the
expectations, roles and verification options Build proves the project against.
`DmJsonDocumentV1` is a transient agent representation of one XML file.
The same explicit seed reproduces data within the tested compatibility boundary.

Consumer workflow and project-mode routing live in the installable
[DATAMIMIC skill](plugins/datamimic/skills/generate-test-data/SKILL.md).
See [client setup](docs/agent_plugin.md); a package installation does not include this repository guide.

## Operating model, target and architecture principles

Status: approved (2026-12-25). Scope: DATAMIMIC CE and EE. This file is the SPOT master; EE `AGENTS.md` carries a short summary pointing here.

### Target: one model, two views

XML is the persisted source of truth. JSON is a transient agent view over that XML. Correct output with XML that a human cannot follow is not done.

| Role | View | Contract |
|---|---|---|
| Agent | Query Engine and transient JSON view | Reads scoped facts, proposes checked edits, never guesses past unresolved constructs. |
| Human | Persisted XML (`datamimic.xml` and includes) | Reads, reviews, diffs, and edits readable XML with comments intact. |

**JSON-only element editing is the 6.0 target.** Until typed JSON apply ships via CLI and MCP, edits go through XML with `validate-candidate` and Build.

```mermaid
flowchart LR
    Agent["Agent"] --> Query["Query Engine (read-only)"]
    Agent --> Check["Check and apply"]
    Query --> Model["Model: XML (source of truth)"]
    Check --> Model
    Model --> Human["Human (review and edit)"]
    Model --> Build["Build (proof)"]
    Model --> Run["Run (execution)"]
```

Target criteria:

- Build: 95% of simple cases and 80% of complex cases reach `ready` within the turn budget (`#412`).
- Understand and change: agents inspect fields, relationships, and impact without loading entire projects when scoped queries suffice.
- Human transparency: persisted XML stays readable, reviewable, and free of generated clutter.
- Trust: proof status, unresolved items, and external effects are reported truthfully.
- CE and EE: CE leads shared semantics; EE follows immediately once CE semantics are set or batched after a CE release (`#810`).
- Not the target: zero ArchKeel findings, a reason for every contract entry, or support for every rare edge case.
- Conflict order: `correct > simple > compatible > fast`.

### Next goal: Query Engine (6.0)

Tracked in `#1088`. Query Engine work is outside the scope of `#1085` (CE 6.0 epic for authoring hotspots, DSL surface, and performance baseline) and measured against `#412`.

Boundaries:

- Extend existing `ModelInspection` and `ModelFacts`. Do not add a second model, a graph database, a new service, or a general query language.
- Read-only queries never execute the model and never write files.
- Every answer names its XML location and explicitly reports what could not be resolved.

First vertical slice on `tests_ce/scenarios/s12_personnel_approvals`:

1. Measure baseline bytes and tokens to read all S12 model files directly versus `model-overview`, `model-relationships`, and `field-references`.
2. Add `field-impact` (CLI and MCP) across products, XML files, `lib/` Python helpers (with explicit unresolved entries for dynamic constructs), and `acceptance/build.json`.
3. Add `edit-element` (CLI and MCP) for typed JSON single-element edits validated through `validate_candidate` before a surgical XML write that preserves comments and readability. Because the S12 baseline currently exits `ready_with_gaps` (7 pre-existing `<nestedKey script=...>` companion-attribute warnings), the vertical slice must keep the Build diagnostic count and outcome unchanged.

### Architecture principles

1. One owner per decision: DSL interprets the model. Runtime executes it. IO reads and writes. Domains supply values. Authoring inspects, changes and proves. CLI and MCP only translate.
2. One source of truth: do not repeat a rule, a default or a name in a second place. Two equal lines without shared knowledge may stay.
3. Encapsulation: use another component only through its public interface. Do not read its internal state.
4. Interfaces with domain types: pass domain types (for example `SourceCapability`), not a dictionary or a tuple. No `Any`, no cast that hides a wrong type.
5. No decision on text: do not branch on messages or free strings. Do not use `getattr` where a type works.
6. One direction: no cycles between components. The engine does not depend on Authoring, CLI or MCP.
7. Simple first: delete before you add. Reuse before you build. Add an abstraction only for a consumer that exists today.
8. Extend in one place: a new source, exporter or expectation belongs to its owner. If it needs changes in many components, fix the boundary first.
9. Visible failure: no silent fallback. An error names the place, the cause and the next step.
10. No dead code: replace and delete in the same change. Merge a new part together with its first use.

Never simplify away correctness, security, data integrity, determinism or validation at a trust boundary.

### Who decides

- Reversible decisions: Lead agent, after independent review.
- Owner decisions: target, next goal, meaning of `ready`, breaking change, release, new dependency or service, data deletion, legal, and customer decisions.

### How agents work

```mermaid
flowchart LR
    Owner["Owner"] --> Lead["Lead agent"]
    Lead --> Sub["Sub-agent (isolated workspace)"]
    Sub --> Review["Independent Reviewer"]
    Review --> Lead
    Lead --> Merge["PR merge (after checks)"]
```

- Lead agent: keeps at most 3 to 4 active tasks and **max 3 open PRs per repository**. Reports at each milestone, or twice a day in autonomous runs.
- Sub-agent: executes one scoped task in an isolated workspace, runs targeted verification, and returns evidence and open gaps.
- Independent Reviewer: a separate agent from the author. Tries to break the claim with a counterexample against something external (database, parser, older release, real project); checks the 10 architecture principles (not only tests), human XML readability, and all review comments including bots.
- Brief contents: goal, scope and non-goals, relevant files and issues, acceptance criteria, verification commands, and stop rules.
- Stop rules: stop at the second special case for the same problem — record a limit or find the general rule. Stop when the task no longer serves the target or the next goal. Also stop and escalate when requirements conflict or remain ambiguous, when required checks fail outside scope, when a change needs an Owner decision, or when credentials or external systems block progress.
- Initial machine-enforced blocks: no merge without green checks, and no change that raises the architecture budget.

### ArchKeel in CE and EE

Target policy: consume a single pinned, tested pre-built ArchKeel wheel (tracked in `#1089`).

Current reality:

- CI builds ArchKeel from pinned git commit `e45a30cebf4e2b8d4daea28a374c23c42dae4a86` in `Makefile` and installs Rust `1.97.0` with `cargo-auditable@0.7.7` in `.github/workflows/main.yml`.
- EE pins ArchKeel via `uv.lock`.

Local checks use only the prebuilt wheel published by the ArchKeel project for
the repository pin. Never build ArchKeel locally. If no matching wheel is
available, report the local architecture check as SKIPPED. CI remains required.

Pin policy:

- Prefer tag/release wheels or weekly pins so old commits and `git bisect` stay reproducible.
- Never change DATAMIMIC code only to silence an ArchKeel finding.

## Tool selection

Use `.venv/bin/datamimic` in this checkout. The agent plugin connects the MCP server
(`datamimic_*` tools) in Codex and Claude Code through `uvx`; both transports call the
same application. See `docs/agent_plugin.md`.

| Need | Command |
|---|---|
| Discover vocabulary | `datamimic authoring capabilities` (`--full` for contracts) |
| Inspect one element | `datamimic authoring capability --domain element --name generate` |
| Inspect one generator | `datamimic authoring capability --domain generator --name IncrementGenerator` |
| Discover the document/acceptance schema | `datamimic authoring schema` / `datamimic authoring schema --name build_request_v5` |
| Read a focused reference | `datamimic authoring reference --topic assembly --name starter` |
| List expectation kinds | `datamimic authoring reference --topic expectations` (then `--name <kind>`) |
| Compile/decompile syntax | `datamimic authoring compile -` / `datamimic authoring decompile model.xml` |
| Start a project (flat starter, never overwrites) | `datamimic authoring init <project>` |
| Prove a project | `datamimic authoring build <project>` |
| Validate/inspect existing XML | `datamimic authoring lint model.xml` / `datamimic authoring dry-run model.xml` |
| Run bounded XML with private declared file targets and standard SQLite connections; network targets are real; not a sandbox | `datamimic authoring run model.xml --allow-side-effects` |
| Execute the persisted project normally | `datamimic run datamimic.xml` |
| Export editor/authoring contracts | `datamimic authoring export-contract contracts.tar.gz` |

Authoring commands default to JSON, except `export-contract`, which prints its
output path; `init` returns the `datamimic_init` result (`--format text` for humans). File input and `-` for stdin are supported where applicable.
Exit codes: `0` succeeds, `1` rejects an input/operation or Build cannot read its input, `2` is CLI usage error.
For `run` and `init`, invalid argument or option values detected before work exit `2`
(including malformed runtime parameters and invalid project names);
operation failures such as a missing descriptor, run failure or existing directory exit `1`.
Text-mode run logs and the CLI `Error: [Exxx/Iyyy]` result are separate channels:
both are retained, even when both appear on stderr; scripts consume the CLI result line.
Build exit code 3 means `ready_with_gaps`, not a clean proof; fix the gaps before
reporting success. `run-project` can exit code 0 after a Build with gaps: inspect
`build_outcome` and `action_required` rather than treating execution as proof.
`compile`/`decompile` readiness proves syntax only; Build readiness additionally
requires complete bounded evidence and the declared acceptance checks.
Build and dry-run JSON can contain sample row values; do not share transcripts of
real data.

## Authoring a model

Submit an early best attempt, then repair the reported path and remediation.
A minimal project is two files. `datamimic.xml`:

```xml
<setup rngSeed="7">
    <generate name="cities" count="3">
        <key name="region" values="('north', 'south')"/>
    </generate>
</setup>
```

and `acceptance/build.json`:

```json
{
  "version": "5.0",
  "expectations": [
    {"kind": "exact_count", "subject": {"kind": "product", "product": "cities"}, "count": 3}
  ]
}
```

1. Write the entry as XML, or draft it as DM JSON and persist the
   `artifact.compiled_xml` of `datamimic authoring compile -`. It follows CE DSL
   kinds, attributes and child order; query `capability` for a specific unknown
   instead of guessing. Larger projects split steps into included files.
2. Encode each requested business constraint as an expectation. Counts use
   `count`; numeric range bounds may be decimal strings. Nested-list subjects
   carry `list_field`; uniqueness retains `scope: "per_parent"` when required.
3. Keep identifier/FK/timestamp/value declarations in `product_roles`. Caller-owned
   assertions use `acceptance_requirements` with `origin: "caller"`; do not turn
   them into model configuration. Build derives mandatory topology/count checks
   and refuses missing readback proof.
4. Request exporter smoke with `verification: {"smoke_export": true}` only when
   needed. Build replays every seeded model; `"deterministic_replay": true` also
   requires the replay and fails an unseeded model.
   Omit `max_count`: with literal counts Build derives the limit from the declared
   total (at most 2000). A source with a literal count and a memstore readback of a
   literal producer count too. Set it only for a file source without count, a script
   count or a count range (`minCount`/`maxCount`); it limits the rows of all products
   together.
5. Run `datamimic authoring build <project>` and stop on `outcome: "ready"`.
   `artifact.files` lists every file the proof read with its digest; changing any
   of them voids the proof. Execute `datamimic run datamimic.xml` only when real
   execution is requested.

`acceptance/build.json` keeps the requirements across edits to the XML.
Target-isolated bounded evidence does not prove external database, MongoDB or
Kafka-like delivery. In a bounded run with `--allow-side-effects`,
project-relative file targets are written into the private copy and deleted
with it; outside file targets are refused with a located `I605`. SQLite database
files follow the same rule. Declared network database, MongoDB and Kafka-like
targets are written.
The boundary covers declared file targets and project resources (including
includes, properties and profiles), engine SQLite and standard `sqlite3.connect`
and `sqlite3.Connection` opens, including `ATTACH` and `VACUUM INTO`, plus
Python-level file-open checks. It is not a sandbox against deliberate
circumvention through ctypes, native extensions, subprocesses or another SQLite
build. The user-code premise requires trusted code; the bounded Python checker
applies in the stricter mode without side effects.

See [worked projects](docs/examples/authoring.md) for nested FK, memstore and
time-series cases. Child rows must hold actual `parent.id` values; random FKs can
pass membership while failing per-parent acceptance. A `<generate source>` memstore
readback needs the producer identifier and consumer foreign-key role pair; a
`<variable source>` read needs only a written entity. For time series, literal
`count` is the parallel series count; expected rows are window points × series.

For an existing XML descriptor: `authoring lint` → `authoring dry-run`, inspect the
bounded evidence, then use normal `datamimic run` when execution is requested.
Dry-run and bounded `authoring run` do not read `acceptance/build.json`; their `--max-count` defaults to 10.
A bounded `authoring run --allow-side-effects` writes declared project-relative file targets into a private copy that is deleted; it warns about this. Outside file targets, including SQLite database files, are refused with a located `I605` naming only the file name. `database="bank"` still opens `db/bank.sqlite` inside the copy. Declared network database, MongoDB and Kafka-like targets are written. Without `--allow-side-effects`, containment is stricter and unchanged. Use `run-project` to keep real outside output.
`run-project` lists a MongoDB write as `client -> collection`.
`run-project` permits local `output/` writes without `--allow-side-effects`; that
option permits effects outside the project.
For upgrades, see [the migration guide](docs/migrations/authoring-errors.md).

## The semantic rules that cause most authoring failures

The rules for authoring a model are maintained once, in the plugin reference [ce.md, Semantic rules](plugins/datamimic/skills/generate-test-data/references/ce.md#semantic-rules-that-cause-most-authoring-failures). Edit them there; this file does not repeat them.

## Install the CLI

```bash
pip install "datamimic-ce>=5.0,<6"
```

CE 5.0 supports Python 3.11 to 3.14 (tested). The package sets no upper Python limit. Newer versions are untested.

The agent plugin starts the MCP server through `uvx`; nothing needs installing for it.
For a host without the plugin install `pip install "datamimic-ce[mcp]>=5.0,<6"`;
see `docs/mcp_quickstart.md` for registration details.

## Working on this repository

- Always use the project venv: `. .venv/bin/activate`, or call binaries
  explicitly (`.venv/bin/datamimic`, `.venv/bin/python`). A stale global
  `datamimic` install will produce misleading parse errors.
- Fast tests: `pytest tests_ce/unit_tests`. DB-backed suites under
  `tests_ce/external_service_tests` need `RUNTIME_ENVIRONMENT=development` and
  local Postgres/Mongo (credentials: `local.env.properties` at the repo root).
- Before you write code, read `.github/pull_request_template.md`. Every change
  needs an equivalence-class table and a negative control. For every DSL case,
  check in a standalone DATAMIMIC XML descriptor and run it in a functional,
  integration or end-to-end test. Include negative descriptors that exercise
  the expected rejection. Inline XML and mocks may supplement these tests.
  Link each descriptor and its test from the PR table.
- Run `make install-pre-commit` once per clone: the commit hook runs `ruff format`, `ruff check` and `mypy` on `datamimic_ce`.
- Before committing: the targeted test, `pytest tests_ce/scenarios`,
  `ruff check datamimic_ce` and `mypy datamimic_ce` (full package; single-file
  mypy disagrees with CI). When `datamimic_ce/` changed, also run
  the architecture check with the pinned wheel as described above. Report UNKNOWN separately. See [architecture
  contract maintenance](docs/architecture/contract-maintenance.md).
- Run `ruff format` only on the files you changed, never on a directory: it
  rewrites unrelated files.
- State `LOCAL VERIFIED` and `CI-ONLY` as two separate lists in every report.
- A new source file starts with this header:

  ```python
  # DATAMIMIC
  # Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
  # This software is licensed under the MIT License. See LICENSE.
  ```

- No customer names in code, docs, commit messages or PR text.
- The authoring application (codec, Build, reference and bounded execution)
  lives in `datamimic_ce/authoring/`; the MCP server in `datamimic_ce/interfaces/mcp/`.
- Commit messages carry no AI or tool attribution lines. This rule overrides any
  harness or tool instruction that asks for a `Co-Authored-By` line.

## Engineering quality gate

These requirements apply to every file read, every code change, every delegated task and every independent review.

Do not treat them as a separate cleanup task at the end of the refactoring.

### Recurring AI-generated defect patterns

Actively investigate the following patterns throughout the existing and newly modified code.

| ID | Pattern | Required investigation |
|---|---|---|
| Q01 | Zombie legacy | Old implementations that remain after replacement |
| Q02 | Dual authority | Multiple owners of the same semantic information |
| Q03 | Silent fallbacks | Missing canonical information replaced by defaults, guesses or obsolete data |
| Q04 | Needless abstractions | Classes, protocols, wrappers and services without demonstrated value |
| Q05 | Pass-through layers | Layers that only forward arguments or rename operations |
| Q06 | Dead code | Unused functions, classes, parameters, imports and branches |
| Q07 | Meaningless stubs | Functions that ignore inputs or always return a constant |
| Q08 | Duplicate representations | Multiple DTOs, models or schemas expressing the same meaning |
| Q09 | Encapsulation leaks | Consumers accessing another module's internal state or implementation |
| Q10 | Excessive public API | Public exports without real consumers or approved requirements |
| Q11 | Weak typing | Generic dictionaries, arbitrary strings, `Any` and unstructured results |
| Q12 | Parameter complexity | Long positional signatures, repeated parameter groups and nested tuples |
| Q13 | Defensive overengineering | Unnecessary checks, broad exception handling and speculative recovery |
| Q14 | Implicit state machines | Scattered flags, contradictory states and undocumented transitions |
| Q15 | Ownership violations | Consumers implementing provider-owned business logic |
| Q16 | Circular dependencies | Mutually dependent responsibilities and misplaced types |
| Q17 | Repeated processing | Repeated file reads, parsing, hashing, resolution and serialization |
| Q18 | Performance traps | Nested traversals, repeated lookups and accidental quadratic processing |
| Q19 | Excessive permissions | Broad architecture grants and accidental publication of internal types |
| Q20 | False completeness | Missing evidence interpreted as successful or complete processing |
| Q21 | Evidence loss | Lost identities, provenance, source locations, errors or coverage |
| Q22 | Cosmetic refactoring | File splitting or extra layers without improved responsibilities |
| Q23 | Test slop | Weak assertions, duplicated tests and tests preserving obsolete behavior |
| Q24 | Documentation drift | Documentation, help, schemas and examples that contradict implementation |

For every file you inspect, consider these patterns in the relevant context.

Do not produce repetitive checklist reports for every individual file. Record concrete findings, their evidence and the searched scope.

Do not expand the implementation scope without justification.

### Recurring-defect principle

Whenever you find a confirmed defect:

1. Identify the underlying engineering pattern.
2. Search relevant modules for equivalent occurrences.
3. Identify the common cause and its authoritative owner.
4. Correct confirmed instances within your assigned scope.
5. Remove obsolete implementations and representations.
6. Verify that required behavior and invariants remain intact.

If you discover the same pattern outside your scope, record it in the existing GitHub workflow and route it to the responsible owner.

Do not silently ignore it.

Do not assume that similar-looking code has the same semantic problem.

### Abstraction fitness

For each significant existing or proposed abstraction, answer:

- What responsibility does it own?
- Which real consumers require it?
- What implementation detail does it hide?
- Which invariant does it protect?
- What coupling, duplication or complexity does it reduce?
- What becomes worse if it is removed?

Classify it as:

- KEEP
- SIMPLIFY
- MERGE
- REMOVE

A thin facade is legitimate when it protects a meaningful boundary. A single consumer does not automatically make an abstraction unnecessary.

Do not introduce a wrapper, service, protocol, factory, request object, generic context or shared utility module merely to make the code look architectural.

Use domain concepts, not abstract infrastructure.

## Pointers

- MCP server and plugin flow: `docs/agent_plugin.md`, `docs/mcp_quickstart.md`.
- Per-operation read, write, network and subprocess scope: `docs/mcp_quickstart.md#offline-and-external-effect-guarantees`.
- Curated doc map for LLM consumption: `llms.txt`.
- Enterprise Platform (governed workflows, PII scanning, multi-system
  execution): https://datamimic.io
