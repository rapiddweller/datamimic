# Architecture contract maintenance

CE persists its architecture in `architecture-contract.json` and the contracts mounted
below `docs/architecture/inner/`. ArchKeel reads those files as declarations; a passing
report is not a verdict, and UNKNOWN stays UNKNOWN. This page is the maintainer entry
point for public-list agreement and local
Explorer/MCP inspection.

## Root and mount public lists

ArchKeel does not merge the public list of a mounted contract into its parent. A rule
reads the list in the contract where the rule is declared:

- Root-level rules such as `INTERFACES-ONLY` (`interface_boundary`) read
  `architecture-contract.json:components[COMP-*].public`.
- Rules inside a mount read that mount's `components[*].public`. Those entries govern
  sibling-facing publication inside the child domain.
- A symbol that must satisfy both boundaries is declared in both lists. The descriptor
  stack in `COMP-ERRORS.public` and `ERRORS-CONTEXT.public` is the checked example:
  declaring it only in the mount left the root boundary unsatisfied (#858).

The separate public-list agreement check has been removed. The pinned ArchKeel
version does not verify agreement between root and mounted public lists.

The native validation exit code also covers unapplied or invalid declarations
only as reported by ArchKeel; the removed declaration gate checked them
separately. Review the native diagnostics and see
[ArchKeel #2560](https://github.com/rapiddweller/archkeel/issues/2560)
for the CI exit-code limitation.

## Studio and Explorer

Use the pinned revision printed by `make architecture-revision`. Studio binds only to
127.0.0.1 and reads a snapshot; it does not write a contract or turn UNKNOWN into PASS.

```sh
REVISION=$(make --no-print-directory --silent architecture-revision)
uvx --python 3.11.12 --from "git+https://github.com/rapiddweller/archkeel@$REVISION" \
  archkeel studio --no-open --json --root .
```

The JSON line contains the local `url` and the SQLite `snapshot` path. Keep the terminal
open while using the browser; Ctrl-C stops the server. `--no-open` is the headless form.
Without a contract the Explorer shows observed groups only; with this repository it also
shows the mounted contract topology. See the pinned
[Explorer documentation](https://github.com/rapiddweller/archkeel/blob/7eda4d8221bac9ea8d33c69babbb350c14d74c10/docs/explorer.md).

## MCP registration

The same snapshot can be served over MCP stdio. The MCP extra supplies `fastmcp==4.2.0`;
pass the snapshot path printed by Studio and the absolute repository root:

```sh
uvx --python 3.11.12 \
  --from "git+https://github.com/rapiddweller/archkeel@$REVISION" \
  --with "fastmcp==4.2.0" \
  archkeel-mcp --snapshot /absolute/path/to/snapshot.sqlite3 --root /absolute/path/to/repository
```

The server exposes overview, children, search, relations, evidence, source and story,
plus `verdict`, `findings` and `unknowns` from the frame in the snapshot. Check
`freshness`: a changed scanned file makes an answer stale. Scan again before trusting
it. `archkeel validate --json` remains the CI truth; MCP answers are at most 16 KiB and
text from the repository is marked untrusted.
