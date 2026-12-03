# Agentic model engineering benchmark

Run the replay from the CE checkout against a private copy of the converted
school project. Keep the model revision and database snapshot fixed when
comparing server commits. The replay does not run the real project or apply
edits. Build can perform bounded verification when a contract exists.

```sh
.venv/bin/python script/model_engineering/replay.py --project /absolute/private/school --saved-lint
```

Omit `--saved-lint` when measuring a server that requires supplied XML.
For each replay the report records the server version, elapsed time, individual
tool call lengths and outcomes. Request sizes measure serialized argument
bytes. Response sizes measure UTF-8 bytes of the tool's text result. These are
payload measures, and exclude protocol framing. The replay uses no model
tokens. For independent agent trials, record provider usage when available,
otherwise mark it unmeasured. Include failed attempts, tool discovery,
environment intervention and any filesystem fallback in the trial log. Record
wall-clock and MCP tool time separately.

## Independent tasks

Give each agent a fresh context with the task, project locator, and tool access.
Keep answer keys and other agents' transcripts outside the context. Grade
against an independently reviewed model revision and stable acceptance evidence.

| Task | Evidence required |
| --- | --- |
| Discover the model | Identify product declarations, distinguish repeated names, and locate a requested field. |
| Analyze relationships | Locate supported incoming and outgoing references. Identify unresolved inputs and distinguish absent evidence from a confirmed absence. |
| Diagnose a fault | Reproduce it, distinguish inspection from execution evidence, and identify the earliest confirmed blocker. |
| Modify a field and its relationship | Operate on a fresh isolated copy. Show the minimal change and its affected declarations or acceptance assertions. |
| Verify the modification | Reinspect the persisted model, run Build, execute in test mode and compare the results with the independent oracle. |

Record which tasks completed with MCP alone. A synthetic fixture can isolate a
tool limitation. It cannot establish the real project's business behavior.

## First school baseline

Against server commit `b6dc52ccb6c9ce901c2888cb8797face097e0e4b`, the
14-call replay took 2.69 seconds, returned 128,874 bytes of tool text, discovered
470 declarations and located the requested field. Build rejected the project at
its missing acceptance input. This is a fixed tool replay, with agent trials
measured separately.

The restoration and the migrated project need a compatible database schema and
an independently reviewed business acceptance contract. PostgreSQL returned
`42P01` during the sequence update. The archive inventory omits a table and
sequence required by that script. A legacy selector also refers to a school
form outside its established scope. These block a school end-to-end pass.
Use only aggregate evidence from the private school project in shared reports.

Two blind school trials independently located a field and diagnosed the missing
acceptance input. The discovery trial reported 470 declarations and 61 distinct
names. The troubleshooting trial kept partial static evidence separate from
execution. Both needed a local stdio retry after sandboxed initialization stalled.

In a separate blind synthetic trial, the agent located a room field but could
not inspect the opaque parent expression or persist a rename through MCP
alone. With a filesystem fallback on the disposable project, it preserved the
parent link, passed five Build checks and executed with exit code zero.
This demonstrates the verification loop after an edit and exposes a gap in
the MCP-only edit workflow.
