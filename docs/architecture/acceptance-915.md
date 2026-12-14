# CE 5.0 acceptance · #915 · 14 December 2026

**Keep [#915](https://github.com/rapiddweller/datamimic/issues/915) open.**

## ArchKeel pin review · 14 December 2026

On [development `2f4e7b83`](https://github.com/rapiddweller/datamimic/commit/2f4e7b8354949fbef6a76068254f726e1492fc99)
the new pin **fails the budget**. The built-in `S8-CONFORMITY` rule returns UNKNOWN.
It has no allowance. The 13 December acceptance snapshot below remains historical.

| Same CE source and contracts | Previous pin `e45a30ce` | Parent `7fc10ae6` | New pin `ec9fbf62` |
|---|---:|---:|---:|
| PASS / CONDITIONAL_PASS / FAIL / UNKNOWN | 34 / 1 / 2 / 2 | 34 / 1 / 2 / 3 | 34 / 1 / 2 / 3 |
| CE-REQUIRES violations | 0 | 0 | 0 |
| Covered access rows | 3,305 | 3,305 | 3,256 |
| Undecided access rows | 9,690 | 9,690 | 10,549 |
| Undecided imports included above | 46 | 46 | 46 |
| Modules with incomplete annotation evidence | 320 | 368 | 370 |
| S8 holds | Rule absent | 30 | 368 |
| Contract gaps | 31 | 30 | 30 |
| Open runtime windows / string findings | 1,182 / 29 | 1,182 / 29 | 1,182 / 29 |

- [ArchKeel #2720](https://github.com/rapiddweller/archkeel/pull/2720) accounts for 810 additional undecided rows and 49 previously covered rows at 39 positions that became undecided. Match the multiset of access rows by source path, line, column and consumer. Compare verdicts and bindings at each position. For example, `authoring/adapters/validator.py` line 154 loses coverage for `DescriptorParser.parse_xml`. The net change is 850 unresolved calls and nine unresolved member references. [#2612](https://github.com/rapiddweller/archkeel/issues/2612) remains open.
- Seven modules lose their annotation hold and 57 acquire one compared with the previous pin. [#2648](https://github.com/rapiddweller/archkeel/issues/2648) remains open. A hold identifies missing proof. It does not establish a defect in the Python declaration.
- The generic S8 constant-type gap disappears. Member and signature gaps remain for obligations outside the built-in checks. Among the 368 S8 holds, 68 report missing bindings, 70 report an incomplete signature and 49 report an unmapped annotation. [#2679](https://github.com/rapiddweller/archkeel/issues/2679) tracks binding identity. No declaration, grant or exception changed.
- Lower the window limit from 1,195 to 1,182. The reduction was already present after #1051–#1053 on the previous pin.

To reproduce, use the same CE revision and run `make architecture-check ARCHKEEL_REVISION=<full SHA>`
for each [pin](https://github.com/rapiddweller/archkeel/compare/e45a30cebf4e2b8d4daea28a374c23c42dae4a86...ec9fbf622125116c424cd8094c18e84be5f76bf3)
and the [parent](https://github.com/rapiddweller/archkeel/commit/7fc10ae653ae30d984c2d6aef5d317f43ad478ea).
Save `test-artifacts/architecture/validation.json` after each run. A revision override can fail the pin check after producing the native receipt.
Compare `frame.verification.access_conformance.items` using `frame.locations` and count `frame.rule_holds` by rule.
The parent comparison used the native development build. The budget decision uses the pinned release build.

## Decisions · 13 December snapshot

Candidate: [development `0dd5e2481a70dcbef730188dc6555c456f8b4de1`](https://github.com/rapiddweller/datamimic/commit/0dd5e2481a70dcbef730188dc6555c456f8b4de1).
The architecture budget passed. Native validation failed. Independent review of the integrated candidate is outstanding.

These verdicts cover CE against the [target](inner/target.md#integrated-architecture-acceptance).
PR numbers identify the changes. Test paths start at `tests_ce/unit_tests/` unless stated otherwise.

| WP | Verdict | Evidence and negative control |
|---|---|---|
| 0 · API use | OPEN | #1021, #1045: the [inventory](inner/target.md#member-permission-inventory-915) covers **member permissions** with one witness and a dependency rationale each, separated into production, examples, packaging and scripts. Three stale grants removed. The forbidden import below fails. **Missing for acceptance:** the same evidence for every public grant (types and operations), with input/output and a justification per consumer. Union candidates do not prove receiver identity or EE use. |
| 1 · DSL | ACCEPTED | #918, #989, #991, #994, #1043–1044: DSL interprets targets and sources. `test_mcp/test_model_overview_transport.py` preserves duplicate calls and flags invalid arguments. `test_clear_drop_clients.py` rejects unsupported operations. |
| 2 · Authoring | ACCEPTED | #922, #1005, #1007, #1015: Authoring owns creation and edits. `test_authoring/test_init.py` refuses existing files. `test_mcp/test_descriptor_edit_transport.py` rejects stale revisions. |
| 3 · Factory | CORRECTED, REVIEW PENDING | #920, #984 share `_generate`. The [owner decision](https://github.com/rapiddweller/datamimic/issues/915#issuecomment-7677699536) is covered by the explicit capture checks below. Count validation and overrides remain in Factory. |
| 4 · Inspection | ACCEPTED | #921, #993: Overview and Field References consume shared facts. `test_authoring/test_model_overview.py` restricts reads and retains valid siblings after an include fails. |
| 5 · Acceptance | ACCEPTED | #921, #993: `test_authoring/test_field_references.py` checks both foreign-key endpoints, nested composite IDs and original JSON pointers. Ambiguous definitions select no location. |
| 6 · Runtime and IO | ACCEPTED WITH DOCUMENTED LIMIT | #987, #989, #1003, #1018: IO finalizes before publication. Runtime supplies participation and order. See the script, failure and capture controls below. External services remain unverified locally. |
| 7 · Includes | ACCEPTED WITH DOCUMENTED LIMIT | `test_authoring/test_include_scope.py` and `test_authoring/test_dryrun_includes.py` check caller scope, nested replay and shared limits. Unsafe graphs fail before root execution. The private School Model was unavailable. [Building–Room](inner/target.md#include-identity-and-ownership) is synthetic. Bounded execution still refuses per-row includes. |
| 8 · Core enforcement | OPEN | #1016, #1038–1045: the forbidden import fails, but native coverage and signature checks remain incomplete. See the receipt below. |
| 9 · Extensions and editions | ACCEPTED WITH DOCUMENTED LIMIT | CE only. #1022–1023: `test_docs/test_import_migration_table.py` resolves new imports and rejects old paths. EE compatibility remains open. |
| 10 · Integration | OPEN | #1041–1042: `tests_ce/architecture/test_architecture_budget.py` rejects higher counts and mismatched receipts. Native failures, unknowns, hosted evidence and integrated review remain open. |

The [WP9 owner decision](https://github.com/rapiddweller/datamimic/issues/915#issuecomment-7672048894)
approves the [5.0 breaks and migration](../releases/5.0.md) without legacy import shims.
These include `SetupContext` construction, keyword-only options, script bindings, IO exports and Factory checks.
EE must supply its import and call inventory and installed-wheel results.

## WP6 · trusted scripts and delivery

| Test | What it distinguishes |
|---|---|
| `test_contexts/test_setup_context.py` | Lookup, expressions and script assignments return the same live client. |
| `test_task/test_client_ownership_scopes.py` | A rebound name survives decoding. Failed and successful includes preserve parent clients. Cleanup attempts all owned resources and preserves the original error. |
| `test_contexts/test_worker_client_transfer.py` | Workers restore aliases and retired bindings. Separate graphs can have distinct clients. Partial decode leaves clients available for cleanup. |
| `test_generate_export_lifecycle.py` | Finalization failure publishes nothing. A failed second move reports the published path. A retry excludes unfinished chunks from the same worker. |
| `tests_ce/integration_tests/test_nested_export_order/test_nested_export_order.py` | SQLite triggers check parent-first inserts and child-first deletes. |

**Supplemental test in this PR**, separate from the candidate suite:
`tests_ce/integration_tests/test_execute_inline/test_execute_inline.py` runs `bound_client.xml`.
Trusted Python saves an alias, rebinds `db`, then writes and reads SQLite through the alias.
The declared source still reads ID 7. Replacing `db = None` with `db = alias` changes only `rebound` from true to false.
This exception grants ordinary Core consumers no driver or construction rights.

### Explicit `TestResultExporter`

Before the correction: four constant rows, `pageSize="2"`, Python test mode, no seed.
With `rngSeed="7"`, CE used one process even when the descriptor requested two.

| Target | One process | Two workers |
|---|---|---|
| No explicit exporter | 4 rows; Factory returns 4 | 4 rows; Factory returns 4 |
| `TestResultExporter` | 8 rows; `create_batch(4)` raises `AssertionError` | 4 rows; Factory returns 4 |

**Owner decision (2026-12-13).** Capture each generated row once in 5.0.
Test runs now deliver native rows after worker merge. Explicit test targets skip page delivery.
Ordinary runs retain explicit delivery. Equal rows remain distinct.

`test_runtime_session_captures_explicit_and_lazy_scalar_rows_in_order` checks native `#text` rows and
`tests_ce/integration_tests/test_result_capture/` checks four equal rows across two pages with one
and two requested processes. It reads back every CSV part, checks Factory counts and runs the
single-process model with optimized Python.

## LOCAL VERIFIED

The candidate suite (`pytest -n 3`) took 503.57 seconds. Both failed cases passed on a focused rerun.

| `tests_ce/` lane | Passed | Skipped | Failed on first run |
|---|---:|---:|---:|
| `unit_tests` | 6,754 | 35 | 2 |
| `integration_tests` | 944 | 4 | 0 |
| `functional_tests` | 205 | 0 | 0 |
| `conformance` | 10 | 0 | 0 |
| `scenarios` (includes 75 replays) | 679 | 0 | 0 |
| `architecture` | 228 | 14 | 0 |
| `api_tests` | 384 | 1 | 0 |
| `factory_tests` | 4 | 0 | 0 |
| **Total** | **9,208** | **54** | **2** |

In `test_authoring/test_bounded_side_effect_write_containment.py`, the inside socket reported `AF_UNIX path too long`.
The outside socket lacked the expected diagnostic. Both passed with a short `--basetemp` under `/tmp` and three workers.
The supplemental inline execution file passed 9/9 separately. The table counts only the original eight tests in that file.

- macOS arm64, CPython 3.11.12. Ruff passed. Full mypy passed on 559 files.
- `script/architecture_study/member_inventory.py` found 962 grants: 921 production, 14 examples, four packaging and 23 dynamic extension.
  Its stricter Python 3.12 analysis reported seven diagnostics in untyped bodies or inferred types. It classified 60 sites as union candidates.
  The [guide's snapshot](inner/target.md#member-permission-inventory-915) counts 967 grants at `5c193035`.
  #1043–1044 removed one Authoring and four Runtime grants. Runtime now has 37 `GenerateStatement` grants.
- `uv build --wheel` produced `datamimic_ce-4.3.1.dev397-py3-none-any.whl`.
  `make installed-authoring-check` passed in separate environments on 3.11.12 and 3.14.7.
  Each checked 16 schemas, two rows and a child process. The 3.11 MCP check found 18 tools.
- Comparison baseline: `05c8274a`. Run `tests_ce.scenario_fixtures.run` in each isolated project copy.
  Hash each capture with SHA-256 over `json.dumps(value, sort_keys=True, default=str).encode()`.
  Record `random.Random.randrange` arguments and results in order for immediate `datamimic_ce.*` callers.

| Comparison | Result |
|---|---|
| Capture hashes | 75/75 identical. SHA-256 of the sorted JSON map from directory name to hash: `06d07b84ff7153e378d07660a1ad22957643f91b101c38694f64d5211d12f6ae`. |
| RNG calls and values | 7,909/7,909 identical. SHA-256 of the sorted-key JSON list of `[args, kwargs, result]`: `72ed4645d2e23cc5c1740d1d20d49adfda2832a1d0e546cb394fc3ec6d5e4e28`. |
| `AuthoringSchemaId` | 16 checked, 12 identical. Three Build schemas add optional `target_subject` and `target_field`. Field References adds `parent_field_reference` (#993). |
| `capabilities().to_dict()` | 11 sections checked, nine identical. Source family and suffix entries add weighted `.wgt.ent.csv` consumers (#994). |

### Architecture receipt

`make architecture-check` exited 0 with ArchKeel `e45a30ce`. Native `validate --json` exited 1:
34 PASS, one CONDITIONAL_PASS (`_SeededFaker.__getattr__`), two FAIL and two UNKNOWN.
Receipt: `test-artifacts/architecture/validation.json`. The budget checks regressions, not completeness.

| Rule or limit | Candidate evidence | Follow-up |
|---|---|---|
| FAIL · `WINDOWS-ACCEPTED` | 1,195 runtime sites. #1038 lists **77 inherent candidates** (including three XML codec writes); they are candidates, not approvals. | ArchKeel #2647/#2695 own the detection and approval tooling. CE #1047 prepares the 77 candidates for review. |
| FAIL · `string_literal_compare` | 29 retained sites. | CE #1039 explains 23. The pin in #1042 adds six dictionary-dispatch findings (detector from ArchKeel #2699); CE #1047 owns them. |
| UNKNOWN · `CE-REQUIRES` | Zero violations, 9,735 undecided accesses, including 46 undecided imports. | ArchKeel #2612: resolve receivers and members. |
| UNKNOWN · `NO-OPAQUE-ANNOTATIONS` | Incomplete annotation evidence in 317 modules. | ArchKeel #2648. |
| Signatures and bindings | 112/157 explicit signatures. The receipt has 31 gaps. | ArchKeel #2617/#2679: 45 need grammar or binding support, including a read-only mapping. #1016 leaves `DatasetFrame`, `TextTuple` and `CheckAttachment` planned in IO. |

Count `provides[].operations[]` in the root and component contracts. #1043–1044 added three signed operations before #1045 added 24 signatures.
The count changed from 85/154 to 88/157 to 112/157. A declared signature does not prove that the verifier checks it.

Negative control: in a separate clone, add `from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext`
to a new module under `datamimic_ce/interfaces/cli/`. The same check failed on `INTERFACES-NO-AUTHORING-ADAPTERS`
and changed `CE-REQUIRES` from UNKNOWN to FAIL.

## CI-ONLY

- [Documentation examples](https://github.com/rapiddweller/datamimic/actions/runs/49144493138): `docs` passed.
- [Development CI](https://github.com/rapiddweller/datamimic/actions/runs/49144493154): pending. GitHub returned no jobs at the cutoff.
- PostgreSQL and MongoDB refused connections on the configured local ports. `tests_ce/external_service_tests` did not run locally.
  The `rest` shard in `.github/workflows/main.yml` selects `test_client_process_ownership.py` for both services.
  The earlier SonarCloud dispositions in the WP9 comment do not establish this revision's result.
