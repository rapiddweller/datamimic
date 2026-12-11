# Architecture contract maintenance

The root `.archkeel.json` and the component `.archkeel.json` files in
`datamimic_ce/` define architecture intent. A child contract owns its directory.
Declare cross-component access at the owning port and grant only the members or
operations the consumer uses.

Use the revision printed by `make architecture-revision` for Studio and MCP.
See the [ArchKeel setup and authorization instructions](https://github.com/rapiddweller/archkeel/tree/release/5.0)
and the [CI receipt guide](ci-reports.md). Review source and contract evidence
together. A stale snapshot requires a new scan before it can verify a change.
