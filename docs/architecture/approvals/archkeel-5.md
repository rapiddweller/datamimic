# DATAMIMIC CE — ArchKeel 5.0 approval register

Prepared 2026-12-01 for independent review. **No approvals issued.** The date on each
record is the evidence date; record the actual review date when signing. The risks
below are what the reviewer would accept by signing.

ArchKeel's [AD-2030 release condition A](https://github.com/rapiddweller/archkeel/pull/2421)
requires zero failed rules and refusals, every door rule decided, every open window
visible with a diagnosis, no new open window pair against the trusted base, and the
independent approvals. An open window by itself does not block release. See the
[ArchKeel lead's decision](https://github.com/rapiddweller/datamimic/issues/787#issuecomment-7300622788)
and [handover instructions](https://github.com/rapiddweller/datamimic/issues/787#issuecomment-7300713863).

## RDBMS table inspection

- **Requirement ID:** `ce/claim//declared_reach/CE-RDBMS-TABLE-INSPECTION`
- **Status:** awaiting candidate evidence and independent review.
- **Claim:** For the reviewed installation, the table-name lookup reaches SQLAlchemy
  and only the shipped SQLite (`sqlite3`), MySQL (`mysql.connector`), Oracle
  (`oracledb`), PostgreSQL (`psycopg2`) and SQL Server (`pymssql`, `pyodbc`) drivers.
- **Author:** `ce-approval-register-agent`
- **Reviewer:** `ce-manager-agent` (delegated CE architect; pending)
- **decided_by:** `agent`
- **Date:** 2026-12-01
- **digest:** to be filled against the release candidate

**Evidence.** [The inspection site](../../../datamimic_ce/engine/io/clients/rdbms_client.py#L757-L772)
checks the exact bind type and [six exact dialect classes](../../../datamimic_ce/engine/io/clients/rdbms_client.py#L73-L80)
before calling `inspect`. Matching the name and driver alone would accept a subclass
with different behavior. The direct lookup can use [a cached or injected engine](../../../datamimic_ce/engine/io/clients/rdbms_client.py#L165-L192)
or [build an engine from a fixed scheme](../../../datamimic_ce/engine/io/clients/rdbms_client.py#L208-L293).
The shipped caller of the engine setter only
[clears a disposed engine](../../../datamimic_ce/engine/io/clients/operations.py#L169-L172).
Only `driver="pymssql"` switches SQL Server from pyodbc. Other generic schemes come
from [the DBMS mapping](../../../datamimic_ce/engine/io/clients/rdbms_client.py#L437-L451);
the engine options are [allowlisted](../../../datamimic_ce/engine/io/clients/rdbms_client.py#L83-L99).
The transaction path calls the same engine factory and yields the
[live Connection](../../../datamimic_ce/engine/io/clients/rdbms_client.py#L733-L745);
both paths meet at the same check. [Wheel pins](../../../pyproject.toml#L23-L38)
identify the reviewed dependencies. [The inspection tests](../../../tests_ce/unit_tests/test_clients/test_rdbms_client_engine.py#L113-L153)
exercise both paths with real SQLite and reject an unlisted registered dialect with
the same name and driver. The other driver tests verify scheme selection without
claiming a live database connection.

SQLAlchemy 2.0.37 registers its [Engine and Connection inspectors](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_37/lib/sqlalchemy/engine/reflection.py#L311-L317)
and delegates [table name retrieval](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_0_37/lib/sqlalchemy/engine/reflection.py#L377-L408)
to the bind's dialect.

**Accepted risk.** The check bounds this inspection call. SQLAlchemy may resolve a
registration during engine construction, and a transaction may connect before the
inspection check. The claim relies on the candidate's unmodified SQLAlchemy, standard
DBAPI modules and normal engine hooks. An embedder that substitutes DBAPI objects,
pool creators, listeners or methods needs its own review. Keep the runtime dispatch
window in the candidate report.

## Python standard-library bindings

- **Requirement ID:** `ce/claim//premise/CE-STANDARD-LIBRARY-UNCHANGED`
- **Status:** awaiting candidate launch evidence and independent review.
- **Claim:** On the reviewed Python installation and launches, external startup code
  leaves the standard-library bindings used by CE’s type and authoring rules intact.
- **Author:** `ce-approval-register-agent`
- **Reviewer:** `ce-manager-agent` (delegated CE architect; pending)
- **decided_by:** `agent`
- **Date:** 2026-12-01
- **digest:** to be filled against the release candidate

**Evidence.** [The wheel declares both wrappers](../../../pyproject.toml#L63-L65).
Use fresh wheel installations (base and `[mcp]`), an approved CPython installation
and dependency set, and a work directory outside the checkouts. Record the executable,
interpreter version, wheel hash, dependency set, safe-path flags and package origins.
Check the environment for `PYTHONPATH`, `PYTHONHOME` and other Python launch overrides;
review the venv's `.pth` files, custom loaders/finders, startup files and trace/profile
settings before running the probe. The host controls those inputs.

[The installed-wheel probe](../../../script/check_installed_authoring.py#L27-L42)
checks sampled stdlib module origins, the builtin type/import bindings and the live
trace/profile and customization state before CE imports. It compares
[`-I` and `-P` with a project shadow module](../../../script/check_installed_authoring.py#L244-L251);
[the negative control](../../../tests_ce/unit_tests/test_installed_authoring_probe.py#L25-L34)
loads the shadow when the safe-path flag is absent. The probe exercises the real
[`datamimic` lint wrapper](../../../script/check_installed_authoring.py#L373-L381)
through DM314's guarded `__import__` token branch and the
[`datamimic-mcp` wrapper over stdio](../../../script/check_installed_authoring.py#L125-L146).
The [bounded executor](../../../datamimic_ce/authoring/adapters/bounded_executor.py#L810-L831)
and [project runner](../../../datamimic_ce/authoring/adapters/project_runner.py#L136-L157)
use the same interpreter with `-P`, no shell and a project working directory. The
wheel probe exercises both with a checkout-shadow package present. For bounded
execution [the environment includes the replay seed override](../../../datamimic_ce/authoring/adapters/bounded_executor.py#L724-L729);
project execution [inherits or overlays the parent environment](../../../datamimic_ce/authoring/adapters/project_runner.py#L106-L110).

The local WSL wheel check passed on CPython 3.11.12 for both the base install and
the MCP extra. Both runs reported the same stdlib modules and safe-path flag;
the MCP run also exercised bounded execution and `run_project` over stdio. The
test environment had no `.pth` files in its site-packages.

**Accepted risk.** `-P` excludes the implicit working-directory lookup; it does not
disable `.pth` execution, startup hooks or Python environment overrides. The probe
samples visible bindings; it cannot detect every transient startup write or prove
every production host matches the reviewed launch. The premise does not establish
which metadata provider, resource loader or optional MCP finder runs. CE’s
in-process Python extensions execute with the permissions of that process; arbitrary
extensions and an IDE host with custom hooks need separate evidence.

## Scan scope

- **Requirement ID:** `ce/scope`
- **Status:** held until a complete scope receipt and independent review.
- **Claim:** Code outside the `datamimic_ce` scan root, including test code,
  hands in no CE module object and writes no binding of a CE module or class.
  The gate must produce a complete scope receipt before this claim can be signed.
- **Author:** `ce-approval-register-agent`
- **Reviewer:** `ce-manager-agent` (delegated CE architect; pending)
- **decided_by:** `agent`
- **Date:** 2026-12-01
- **digest:** to be filled against the release candidate

**Evidence and limit.** [ArchKeel scans `datamimic_ce`](../../../archkeel.toml#L1-L4).
Start with the installed launch and subprocess evidence above. In #895 the
[isolated probe child](../../../script/check_installed_authoring.py#L44-L62) captures
plain path strings before CE imports. The parent
[checks those strings and installed package origin](../../../script/check_installed_authoring.py#L207-L226).
[The negative control](../../../tests_ce/unit_tests/test_installed_authoring_probe.py#L19-L23)
still rejects checkout paths. The [wheel check and pytest start as separate
commands](../../../.github/workflows/main.yml#L446-L466). Pytest really inserts the
checkout into `sys.path`, and its fixture
[patches `CeBoundedExecutor.execute` and calls the original](../../../tests_ce/conftest.py#L11-L27).
Those writes occur in the pytest process, outside the installed launches. The patch
contradicts the premise if applied to the test process. It must remain visible in
the evidence where ArchKeel scans the source of the tests.

**Accepted risk.** Process separation explains why pytest's writes do not reach
the wheel launch; it does not override ArchKeel's receipt. In shipped execution
[script plugins receive live base classes through a shallow namespace copy](../../../datamimic_ce/engine/runtime/contexts/context.py#L485-L526),
and [workers reconstruct executable graphs](../../../datamimic_ce/engine/runtime/tasks/generate/workers/generate_worker.py#L186-L227).
The wheel smoke alone cannot prove outside writers absent on these paths. Keep
these limits visible and the record unsigned if the candidate receipt is incomplete
or a supported launch contradicts the premise.

## Rehearse, review and hand over

From the ArchKeel checkout at the pinned revision, use its
[`tools.release_system gate`](https://github.com/rapiddweller/archkeel/blob/a68a5cc5d4ce7641d73deb6f644a50c55256ad59/tools/release_system.py#L434-L471)
command. Use the actual candidate Linux wheel (`AK_WHEEL`), its published
`AK_WHEEL_SHA256`, the clean CE checkout (`CE_ROOT`), both frozen commits
(`AK_COMMIT`, `CE_COMMIT`), and the approved trusted bases. For a rehearsal with
a locally built wheel, compute its hash with `sha256sum`. For inventory,
`APPROVALS` names a file containing `{}` outside **both** checkouts; `EVIDENCE`
names a new or empty directory outside them. Use the same toolchain settings as
the release run; the rehearsal below used CPython 3.11.12.

```sh
PYTHONPATH="$PWD/src:$PWD" python -m tools.release_system gate \
  "$AK_WHEEL" "$AK_COMMIT" --wheel-sha256 "$AK_WHEEL_SHA256" \
  --self-root "$PWD" --trusted-base 2b508086bbf89b3d965c7a282975298325b8b399 \
  --ce-root "$CE_ROOT" --ce-commit "$CE_COMMIT" \
  --ce-trusted-base 0da999a4e8a2b1ceeee99320d41054505661033d \
  --approvals "$APPROVALS" --output "$EVIDENCE"

jq -r '.approval_requirements[] | [.id, .digest] | @tsv' "$EVIDENCE/ce.json"
```

An unsigned rehearsal can exit 2 with readable evidence. Inspect `ce.json` for
the scope and exact requirement IDs and `backlog.json` for blockers. Copy each
full `approval_requirements[].id` and that same row's `digest`; keep both slashes
in the root claim IDs. Reconcile any additional rows the fresh gate reports with
the release authority. No row is covered by approving a different ID.

**WSL rehearsal, 2026-12-01.** A locally built ArchKeel Linux x86-64 wheel at
`a68a5cc5d` scanned CE `origin/development` at `2e29b137` with the bases above
and empty approvals. CE reported 256 PASS, 22 UNKNOWN, zero FAIL and zero
refusals. The scope was incomplete: 63 gaps, including the pytest outside-file
window `UNKNOWN-cc5663c4cfaf837a`, which withholds symbol records for eight CE
modules. The gate also reported 21 undecided CE door rules, marked 15 distinct
CE windows new relative to the trusted base, and refused the ArchKeel
self-frame's incomplete `WINDOWS-ACCEPTED/core` inventory. No scope receipt is
available to sign from this run.

The three register IDs above appeared among **83** emitted CE requirements. The
gate also emitted a separate observed rule-premise ID for table inspection:

```text
ce/premise/trojan_horse_reach/CE-RDBMS-TABLE-INSPECTION (datamimic_ce.engine.io.clients.rdbms_client:744 sqlalchemy.inspect)/82d2289290086de4e1be93cf9cad694c2abc40e160c90827430c54b323620520
```

The hash at the end of that historical ID identifies the premise row; it is
not the release approval digest. The source position and premise ID can change.
Use the fresh candidate inventory to resolve the extra rows with the release
authority before signing. This rehearsal supplies no candidate approval values.

1. Freeze the candidate before review. Verify both frames, the complete scope
   receipt, the wheel launch and the claim evidence. Confirm that the reviewers
   are independent; the gate treats identities as equal after trimming whitespace
   and ignoring case. Review scope last. Record the reviewed revision, actual
   identities, role, decision role and date.
2. Create the JSON object outside both checkouts. Each exact requirement ID maps
   to an object containing only `digest`, `author` and `reviewer`. The digest
   binds the claim or premise to the CE candidate commit, configuration, contract,
   scan scope, launch and toolchain. A new candidate commit, including a docs
   change, requires fresh digests. Keep candidate signatures in the release evidence
   for that frozen revision.
3. Give the reviewed JSON and register reference to the ArchKeel release authority
   over a protected channel. That authority verifies identities and delegation,
   combines the CE and ArchKeel self-frame records, and sets the ArchKeel repository
   Actions secret `ARCHKEEL_5_APPROVALS`.
4. Verify locally with the same wheel, pins and toolchain: rerun
   `tools.release_system gate` with `--approvals` pointing to the reviewed JSON
   outside both checkouts and a fresh `--output` directory. Check `backlog.json`
   for missing or stale CE approvals. The final gate requires the combined
   two-frame input and must report `READY`.
