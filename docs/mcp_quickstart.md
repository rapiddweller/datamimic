# MCP server

The [agent plugin](agent_plugin.md) starts this server for you in Codex and Claude
Code: install the plugin and the `datamimic_*` tools appear. Use this page for a host
without the plugin, or to run the server yourself. The CLI works without it.
The server sends short onboarding instructions in its MCP initialization result:
init, Build until `ready`, then execute only when requested. They distinguish
bounded evidence from real execution; see the effect guarantees below before writes.

CE 5.0 supports Python 3.11 to 3.14 (tested). The package sets no upper Python limit. Newer versions are untested.
Install CE with the MCP extra:

```bash
python -m pip install "datamimic-ce[mcp]>=5.0,<6"
datamimic-mcp --transport stdio
```

Without a local environment, `uvx` runs the same command in an isolated one:

```bash
uvx --python ">=3.11,<3.15" --from "datamimic-ce[mcp]>=5.0,<6" datamimic-mcp --transport stdio
```

Both transports use the same typed Authoring application. Every tool that works on
a project takes the required `project` argument: the absolute path of the directory
that holds `datamimic.xml`. A relative, missing or unusable path returns an `input`
diagnostic, not a tool error. `datamimic-mcp --workspace-root <dir>` only restricts
which projects a call may name; without it any project can be named. A project's
`.env` is read for that call only. `version`, `schema`, `capabilities`,
`capability` and `reference` need no project.

Pass tool arguments directly, for example
`{"project": "/absolute/project", "xml": "<setup/>"}` for `datamimic_lint`.
For one transition release, `reference`, `compile`, `decompile`, `lint`,
`dry_run` and `run` also accept the old `request` wrapper, which is deprecated. Keep `project` at
the top level: `{"project": "/absolute/project", "request": {"xml": "<setup/>"}}`.
Use one form per call. With an older server, follow its advertised input schema.
MCP argument schemas come from `tools/list`; `datamimic authoring export-contract`
exports the live DSL and Authoring contracts.

For `datamimic_lint`, pass `descriptor_path` as a project-relative POSIX path
alongside `xml` to identify the file in diagnostics and resolve its literal
includes relative to that file. Omit it to retain the `model.xml` default.
Absolute paths and paths outside the project are refused. The request schema is
also available through `datamimic authoring schema --name lint_request`.

MCP and CLI JSON use the same diagnostics. `code` is an `Ixxx` error or `Wxxx`
warning when the defect is catalogued. Uncatalogued failures use a transport or
authoring code such as `child_execution` or `validation`. When a lint/check rule
finds a defect, `rule` carries its `DMxxx` ID; otherwise it is null or omitted.
Lint and Build share one `location` shape for the file position and include chain;
`datamimic authoring schema --name diagnostic` defines its coordinate bases.
Use `remediation` for the repair. Do not parse positions from `message`.

| MCP tool | CLI equivalent |
|---|---|
| `datamimic_version` | `datamimic authoring version` |
| `datamimic_schema` | `datamimic authoring schema --name <name>` |
| `datamimic_capabilities` | `datamimic authoring capabilities` |
| `datamimic_capability` | `datamimic authoring capability --domain <domain> --name <name>` |
| `datamimic_reference` | `datamimic authoring reference --topic <topic> [--name <name>]` |
| `datamimic_compile` | `datamimic authoring compile -` |
| `datamimic_decompile` | `datamimic authoring decompile -` |
| `datamimic_init` | `datamimic authoring init <project> [--pattern flat]` |
| `datamimic_build` | `datamimic authoring build <project>` |
| `datamimic_model_overview` | `datamimic authoring model-overview <project> [--product <name> \| --limit <count> [--offset <index>] \| --topology]` |
| `datamimic_field_references` | `datamimic authoring field-references <project> --product <name> --field-path <segment>` |
| `datamimic_field_impact` | `datamimic authoring field-impact <project> --product <name> [--field-path <segment>]` |
| `datamimic_field_lineage` | `datamimic authoring field-lineage <project> --product <name> --field-path <segment>` |
| `datamimic_model_relationships` | `datamimic authoring model-relationships <project> [--product <name>] [--identify]` |
| `datamimic_validate_candidate` | `datamimic authoring validate-candidate <project> <edits.json \| -> [--product <name>] [--identify]` |
| `datamimic_edit_element` (stdio, when descriptor editing is enabled) | `datamimic authoring edit-element <project> --file <path> --expected-revision <sha256> --line <n> --tag <tag> [--name <name>] [--set KEY=VALUE ...] [--remove ATTR ...] [--dry-run]` |
| `datamimic_lint` | `datamimic authoring lint -` |
| `datamimic_dry_run` | `datamimic authoring dry-run -` |
| `datamimic_run` | `datamimic authoring run -` |
| `datamimic_run_project` | `datamimic authoring run-project <project>` |
| `datamimic_run_project_unverified` | `datamimic run datamimic.xml` from the project directory |

`datamimic_version` returns `ce_version`, `python_version`, `build_protocol` and `commit`. The commit is
read from a PEP 610 git install or from an editable checkout's git metadata, and is `null` when no install
record names one. Build artifacts (`build`, `compile`, `decompile`) and the `run-project` run record carry
the same `python_version` and `commit`; `5.0` is the Build contract this documentation describes. Persist XML. `datamimic_init` writes the flat starter
(`datamimic.xml` and `acceptance/build.json`) that Build proves as `ready`; it creates a
missing project directory, never overwrites a file, and refuses a symlink or a path
outside the project with `outcome: not_written` and an `input` diagnostic. The flow
for a new project is `datamimic_init`, `datamimic_build`, `datamimic_run_project`.
A data file that the run does not read gives the `unread_data_files` gap; move notes
and evidence to `docs/`. Build exempts `acceptance/`, `conf/` and `output/` at the project
root, a `docs/` or `lib/` folder at any depth, and a file name that starts with `readme`,
`license`, `notes` or `changelog`.
`datamimic_build` proves a project: its
`datamimic.xml` against `acceptance/build.json`, which holds expectations,
`product_roles`, origin-tagged `acceptance_requirements` and smoke/replay options.
Use the [model overview](model-overview.md) to inspect published declarations and
locate products or fields without executing the model, including before Build.
For a question about a known product, request that product in the overview before
paging through the whole model. When the question concerns an authored expression
or source, use the overview location to read the relevant descriptor excerpt;
catalog capabilities and general reference topics describe vocabulary and do not
establish what the project authored. Consult them when their documentation is needed.
`datamimic_run_project` builds first and then produces the real data; it refuses a
project that reaches a database, MongoDB, a queue, object storage or `<execute>`
unless `allow_side_effects` is true. Compile/decompile readiness proves syntax; a
ready Build also carries bounded acceptance evidence. Target isolation does not prove
delivery to an external sink. `datamimic_run` with `allow_side_effects: true` writes project-relative files into a
private copy that is deleted, refuses an outside file target with a located `I605` that shows only the file name,
and still writes declared database, MongoDB and Kafka-like targets; `datamimic_run_project` keeps real output.
A result over 60 000 characters is refused with a hint
that names the narrowing argument (for example `datamimic_capability` instead of the
full capability list). `datamimic_reference(topic="expectations")` returns a
bounded index of kinds and one-line summaries; use `name` for the full kind
schema. Generator capabilities keep `parameters` as name strings and add
`parameter_details` for type/default/summary. No schema resources or MCP-only
compiler are registered.

For an explicitly authorized persistent operation that Build cannot prove, the
separate stdio-only `datamimic_run_project_unverified` tool runs the project without Build or
acceptance checks. It is not an automatic fallback for a rejected Build. Ask the
user to approve the unverified run and its persistent effects before setting both
`confirm_unverified` and `allow_side_effects` to `true`. This includes changes
inside the project and changes to external systems. A `completed` result means
only that the process exited successfully. Its `verification` is always
`not_verified`. Check the actual effects independently.
Failed or timed-out runs can leave partial effects. The execution log can contain
project data; share it only with authorized recipients.
A refused unverified run returns `outcome` `not_run` with the closed `not_run_reason`
`confirmation_required` (`confirm_unverified` is not `true`), `side_effects_not_allowed`
(`allow_side_effects` is not `true`) or `input` (invalid project or options), plus a
human `message`; `not_run_reason` is `null` after a run.
If the result is too large, `details_truncated` is true and log lines and artifact
paths are omitted. The outcome and artifact count remain in the result.

## Offline and external-effect guarantees

This table covers the authoring operations above. "None" means the operation
itself makes no network connection, reads no file, or writes no file after
dispatch; the filesystem-read column excludes configuration loaded before it.
The installed `datamimic` entry point loads the current working directory's
`.env` with `override=False` before every CLI command, including catalog
commands, and loaded values can reach execution through the inherited
environment. MCP calls that open an existing project additionally read
`<project>/.env` into that call; `datamimic_init` and MCP catalog tools do not
read a project `.env`.
Bounded operations copy the XML and its project resources into a private
temporary workspace. Project-relative file targets are written into that copy
and deleted with it; outside file targets are refused with a located `I605`
that names only the file. This includes SQLite database files. Declared network
database, MongoDB and Kafka-like targets are real effects. The bounded child checks
Python-level outside file writes and outside filesystem socket binds. It blocks process starts
by default, but it does not block `socket.connect`; `allow_side_effects` keeps these file guards and
permits process starts and client connections. The file-write guard applies to
the bounded Python child. The boundary covers declared file targets and project
resources, including includes, properties and profiles; engine SQLite and
standard `sqlite3.connect` and `sqlite3.Connection` opens, including `ATTACH`
and `VACUUM INTO`; and Python-level file opens. It is not a sandbox against
deliberate circumvention through ctypes, native extensions, subprocesses or
another SQLite build. The user-code premise requires trusted code; the bounded
Python checker applies in the stricter mode without side effects.
Guarded SQLite connections use in-memory temporary storage and refuse empty-name
temporary database attachments. No process-wide temporary-directory
confinement is promised for other libraries.
Bounded dry-run, `run` and Build refuse an outside `source`
with a located `I605` before the file is read: the parent preflight refuses
host-syntax or resolved-outside values in the entry before the child starts,
and the child's bounded reader scope refuses drive-relative values and sources
in included steps at read time. Normal `datamimic run`, the Python API and the
real run behind `run-project` keep their filesystem behavior. The
`run-project` guard is a static classification of declared statements, not
runtime containment. On
Windows, `run-project` starts the CE child with kill-on-close, so killing the
backend during an active run ends the child tree; after a normal end the flag
is cleared and background children survive. CE has no separate Kafka client:
a Kafka-like target name is an external target, not proof of delivery.

| CLI / MCP operation | Network | Filesystem reads | Filesystem writes | Database / MongoDB / Kafka | Subprocesses | Reads `acceptance/build.json`? |
|---|---|---|---|---|---|---|
| `authoring version` / `datamimic_version` | None | Installed package metadata; for an editable install, bounded git HEAD/refs reads. No project files. | None | None | None | No |
| `authoring schema`, `authoring capabilities`, `authoring capability`, `authoring reference` / `datamimic_schema`, `datamimic_capabilities`, `datamimic_capability`, `datamimic_reference` | None | Live catalog, schema and reference models from the running package. No project. | None | None | None | No |
| `authoring compile -` / `datamimic_compile` | None | DM JSON input; contained project resources used for validation (literal includes, properties, connection profiles); install metadata for the artifact. MCP also reads `<project>/.env`. | None | None | None | No |
| `authoring decompile -` / `datamimic_decompile` | None | XML input; the same contained validation resources and install metadata. MCP also reads `<project>/.env`. | None | None | None | No |
| `authoring init <project>` / `datamimic_init` | None | The catalog's starter contract. No existing project is required. | New `datamimic.xml` and `acceptance/build.json` under the given directory; never overwrites, and refuses symlinks or paths outside it. | None | None | No; it writes it |
| `authoring model-overview <project>` / `datamimic_model_overview` | None | Contained descriptor XML, literal XML includes, optional acceptance. | None | None | None | Yes, if present |
| `authoring field-references <project>` / `datamimic_field_references` | None | Contained descriptor XML, literal XML includes, optional acceptance. | None | None | None | Yes, if present |
| `authoring field-impact <project>` / `datamimic_field_impact` | None | Contained descriptor XML, literal XML includes, contained `<execute uri="...">` Python files, optional acceptance. | None | None | None | Yes, if present |
| `authoring field-lineage <project>` / `datamimic_field_lineage` | None | Contained descriptor XML, literal XML and properties includes, contained `<execute uri="...">` Python files, optional acceptance. | None | None | None | Yes, if present |
| `authoring model-relationships <project>` / `datamimic_model_relationships` | None | Contained descriptor XML, literal XML includes, optional acceptance. | None | None | None | Yes, if present |
| `authoring validate-candidate <project>` / `datamimic_validate_candidate` | None | Contained descriptor XML, literal XML includes, optional acceptance, overlaid in memory with the proposed edits. | None | None | None | Yes, if present or proposed |
| `authoring read-descriptor <project>` / `datamimic_read_descriptor` | None | The selected contained XML or canonical acceptance file, without following an alias. MCP reads the project `.env` for application setup. | None | None | None | Only when selected |
| `authoring read-run-output <project>` / `datamimic_read_run_output` | None | A bounded CSV listed in a completed run record and verified against its digest. MCP reads the project `.env` for application setup. | None | None | None | No |
| `authoring edit-descriptor <project>` / `datamimic_edit_descriptor` | None | The same selected file and contained XML validation resources. MCP reads the project `.env` for application setup. | Atomically replaces one existing selected file on POSIX after revision and validation checks. | None | None | Only when selected |
| `authoring edit-element <project>` / `datamimic_edit_element` | None | The selected contained XML descriptor and contained validation resources (literal XML includes and optional acceptance via `validate-candidate`). MCP reads the project `.env` for application setup. | Atomically replaces one existing XML file on POSIX after revision and validation checks (none when `--dry-run` / `dry_run=true`). | None | None | Yes, if present |
| `datamimic_create_descriptor` | None | Contained XML validation resources and project `.env` for MCP application setup. | Creates one absent XML descriptor on POSIX. May create parent directories. Never replaces an existing target. | None | None | Only when selected |
| `authoring lint -` / `datamimic_lint` | None | XML input; contained project resources used for validation (literal includes, properties, connection profiles). MCP also reads `<project>/.env`. | None | None | None | No |
| `authoring dry-run -` / `datamimic_dry_run` | No network call in the authoring layer; declared clients may connect, and `socket.connect` is not blocked. | XML input and contained project resources; a private workspace copy when resource dependencies cannot be inferred. An outside `source` gets a located `I605` before the read: parent preflight for host-syntax or resolved-outside entry values, child reader scope for drive-relative values and included steps. | Private copy, request/reply and logs only, all deleted afterwards. | No writes: file targets are stripped, operations are skipped, DB/Mongo statements are forced read-only or use a private SQLite proof database, and unbounded Python or unknown targets are refused. | One bounded child process; it starts no further process. | No |
| `authoring run -` / `datamimic_run` (default) | Same as `dry-run`. | Same as `dry-run`. | Same as `dry-run`. | Same as `dry-run`. | One bounded child; it starts no further process. | No |
| `authoring run - --allow-side-effects` / `datamimic_run` with `allow_side_effects: true` | Declared clients may connect; there is no network block. | Same private workspace copy as the default bounded run, with the same outside-source `I605` checks: parent preflight for the entry, child reader scope for drive-relative values and included steps. | Project-relative file targets are written into the private copy and deleted with it; outside file targets are refused with a located `I605` (basename only). This includes SQLite database files. | Declared network database, MongoDB and Kafka-like targets may write; lint-unknown targets are refused before execution, while declared external targets that CE has no built-in exporter for are passed through. No network target isolation. | One bounded child; process starts are allowed and the file guards are not a subprocess or native-code sandbox. | No |
| `authoring build <project>` / `datamimic_build` | Declared clients may connect; `socket.connect` is not blocked. | `datamimic.xml`, `acceptance/build.json`, the literal include graph, connection profiles and project data files; private copies for replay. An outside `source` gets a located `I605` before the read from the parent preflight (entry) or the child reader scope (drive-relative values and included steps). MCP also reads `<project>/.env`. | No project files: bounded captures and requested smoke exports write to temporary directories that are deleted. | No external writes in the bounded replay; DB/Mongo sources may be read, file targets are stripped and unbounded Python is refused. | One bounded child for the first capture, plus up to three replay children for a seeded project. | Yes |
| `authoring run-project <project>` / `datamimic_run_project` (default) | Declared clients may connect; `socket.connect` is not blocked. A static guard refuses declared effects outside the project unless allowed. | The whole project tree is walked and stat'ed before and after execution; Build-proof files, `datamimic.xml`, the include graph, connection profiles and changed files are read/hashed for the run record; the captured system log is read for the tail and record. MCP also reads `<project>/.env`. | Project-local `output/<task id or exportUri>/` and `docs/runs/<UTC>_<task id>/` (`run.json`, `run.log`); one temporary system log is created and deleted; declared external effects are refused before execution. | Refused before execution: DB/Mongo clients, `<execute>`, external or unresolved targets (including Kafka-like names) and schema effects. | One normal CE process; if no external effect was declared, the guard does not impose a runtime sandbox. | Yes, through Build |
| `authoring run-project <project> --allow-side-effects` / `datamimic_run_project` with `allow_side_effects: true` | Declared clients may connect; no network block. | Same whole-project walk, Build reads, file hashes and temporary log as the default. | The same project-local writes and temporary log as the default, plus whatever the project's declared clients and Python code write. | Declared DB/Mongo/Kafka-like targets and Python code may write; the Build proof does not prove delivery. | One normal CE process; it may start further processes. | Yes, through Build |
| `datamimic_run_project_unverified` (MCP only; CLI equivalent is `datamimic run datamimic.xml` from the project) | Allows declared clients when both confirmations are set; no network block. | Project files as named by the caller, including the whole-tree walk and file hashes of the executed project; no Build proof read. | Project-local and external writes from the executed project, plus the same temporary log handling as `run-project`. | Declared DB/Mongo/Kafka-like targets and Python code may write; partial effects are possible on failure. | One normal CE process; it may start further processes. | No |
| `authoring export-contract <output>` (no MCP tool) | None | Installed package version metadata and the live catalog, schema and reference models. | The requested `.tar.gz` path and its parent directories. | None | None | No |

An option only changes what the operation is allowed to attempt. "Unknown
target" means a target that lint refuses (DM401), not a declared client or
external target that CE passes through when side effects are allowed. A ready
Build does not prove that an external sink received data, and `ok` from a
bounded `run` does not guarantee retained project-relative files: the private
copy is deleted in all cases. Use `run-project` when project-local output must
persist. Read the actual target state, generated files and run record when
execution matters.

## Codex

Add a stdio entry to Codex's MCP configuration:

```toml
[mcp_servers.datamimic_ce]
command = "/absolute/path/to/project/.venv/bin/datamimic-mcp"
args = ["--transport", "stdio"]
```

Run `codex mcp get datamimic_ce` and start a new session in that project.

## Claude Code

```bash
claude mcp add --transport stdio --scope local datamimic_ce -- \
  /absolute/path/to/project/.venv/bin/datamimic-mcp --transport stdio
claude mcp get datamimic_ce
```

In either client, list tools and call `datamimic_reference` with
`{"topic": "assembly", "name": "starter"}` before authoring. `{"topic": "expectations"}`
returns a bounded index of expectation kinds; request one `{ "topic": "expectations",
"name": "exact_count" }` for its full schema and example. `datamimic_capability`
with `{"domain": "generator", "name": "IncrementGenerator"}` shows each parameter's
type, default and one-line meaning. For a remote Platform project use its
[HTTP/OAuth guide](https://docs.datamimic.io/advanced/connect-mcp-client/).

## SSE

```bash
datamimic-mcp --transport sse --host 127.0.0.1 --port 8765
```

`DATAMIMIC_MCP_API_KEY` enables `Authorization: Bearer <key>` or `X-API-Key: <key>`
for SSE. Stdio uses its owning process's access controls.

A `datamimic_run_project` result keeps `outcome` and reports why no execution
occurred in `not_run_reason` (`input`, `build_rejected`, or
`side_effects_not_allowed`; `null` after a run; the unverified tool adds
`confirmation_required`). Build warning diagnostics remain
in the result after execution. Like the [CLI result](api/cli.md#authoring-run-project---prove-then-run-a-project),
it gives the Build outcome and input digests, output SHA-256 digests, and any
Build file mismatches.

Every execution of the project entry also leaves an audit record beside the project:
`docs/runs/<UTC start>_<task id>/` holds `run.json` (task id, actor, UTC start and end,
CE and Python version, parameter names without their values, the Build proof digests of
a verified run in `proof.files`, `build_outcome`, `build_file_mismatches`, execution
outcome, exit code, written files) and `run.log` (the full log, not only
`log_tail`). The result names that folder in `record_path`; the task id is also the name
of the `output/<task id>/` folder. `docs/` is no Build input, so a record never opens a
coverage gap. `run.log` is the raw log, not redacted: an error message can quote a parameter value, so the file is created with mode 0600 and a project should not commit `docs/runs/`. When the record cannot be written, the run still ends normally, `record_path`
is `null` and a warning says so.

To lint a saved project entry without copying XML into the request, call
`datamimic_lint` with `project`. Set `descriptor_path` to lint a saved step.
Lint reports findings from the entry and the reachable literal steps it can inspect,
even when another step fails. A lint response with `include_analysis_complete: false` leaves part of the
include graph unchecked even when `ok` is true. Inspect
`include_analysis_diagnostics` for the reason and any available location.

Build reports independent acceptance-file, entry XML, and reachable include errors together before
starting bounded execution. When a dry run fails, its report also includes independently detectable
include errors. A failed runtime execution still stops at the engine error and supplies no evidence
for subsequent operations. If a Build report exceeds the MCP response limit, use
`datamimic authoring build` for the complete report.
Use Build for project evidence.

### Inspect and edit a saved descriptor locally

Start a local stdio server with an explicit project boundary and editing
enabled.

```sh
datamimic-mcp --transport stdio --workspace-root /absolute/test-workspace --enable-descriptor-editing
```

Use a model overview or field reference location as the input to
`datamimic_read_descriptor`. Supply the project, `descriptor_path` and
`start_line`. The result contains authored text and a revision of the entire
file. Use `acceptance/build.json` as the path for the saved acceptance contract.
Use `next_offset` to continue reading, and compare the returned revision
before combining excerpts. Excerpts can contain literals from the descriptor.
Enable the tools for projects the agent may inspect and change.

Pass the revision and the exact `before` and `after` text under `request` to
`datamimic_edit_descriptor`. An edit replaces one unique match in one existing
XML descriptor or the canonical acceptance contract. The candidate is checked
with the descriptor validator or the Build request schema before saving. Reread
on conflict. Build the saved project after related edits, then run only when the test
environment and execution effects are authorized. Edits do not automatically
rewrite related declarations or acceptance assertions.

For a new module, call `datamimic_create_descriptor` with the project,
a project-relative XML path such as `steps/catalog.xml`, and the complete XML
in `text`. It validates the descriptor and publishes it only if the path is
absent. A repeated create returns a conflict. After creating the module, read
and edit the entry descriptor to add a literal include, then Build the project.

CLI equivalents for reads and edits are `datamimic authoring read-descriptor` and
`datamimic authoring edit-descriptor`. Atomic persistence currently uses POSIX
directory handles and locking. Concurrent DATAMIMIC edits are serialized.
The lock only coordinates participating editors. The no-follow directory
walk prevents symlink traversal during lookup. A process with permission to
move an already opened directory can move it while an operation is in
progress. Use an isolated workspace whose directory tree cannot be moved
by another actor during editing.

Each edit checks the selected file's revision independently. Several edits
are separate commits to the filesystem. Refresh declaration IDs after any
descriptor or acceptance change, use each file's own revision when editing,
and Build after saving the coordinated changes. Descriptor reads, edits and creation are available in the opted-in stdio session.

To inspect CSV output from a completed run over MCP, enable
`--enable-output-reading` alongside `--transport stdio --workspace-root`.
Call `datamimic_read_run_output` with the run's `record_path` and an
`artifact_path` listed in its artifacts. The tool reads only CSV under
`output/`, verifies its digest against `run.json`, and returns bounded text.
Output can contain private data. Repeated calls use `next_offset`; each call
checks the current digest. The run record is workspace-local evidence and is
not a signed attestation. Enable output access for a trusted workspace.
The CLI equivalent is `authoring read-run-output`.

A run refusal describes the external connection separately from write targets,
schema operations and scripts. Its `declared_read_only` field reports the
resolved database client setting. It does not attest server privileges or
session configuration and does not change whether a run requires approval.
Project-local output files use the existing artifact policy.
