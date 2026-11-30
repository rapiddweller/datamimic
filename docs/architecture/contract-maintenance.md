# Architecture contract maintenance

CE persists its architecture in `architecture-contract.json` and the contracts mounted
below `docs/architecture/inner/`. ArchKeel reads those files as declarations; a passing
report is not a verdict, and UNKNOWN stays UNKNOWN. This page is the maintainer entry
point for the generated guide, canonical formatting, public-list agreement and local
Explorer/MCP inspection.

## Generated architecture guide

[The generated guide](generated/architecture-guide.md) is a checked-in Markdown report of
declared components, requirements and gaps. It is produced from the pinned ArchKeel
revision in the `Makefile`:

```sh
make architecture-guide        # regenerate docs/architecture/generated/architecture-guide.md
make architecture-guide-check  # regenerate to a private artifact and compare
```

`make architecture-guide-check` is a prerequisite of `make architecture-check`, so the
`archkeel_check` CI job fails when the checked-in guide drifts from the contracts and
source it describes. `archkeel report` exits 2 for UNKNOWN; the targets accept that
code because the file is still written, then require a non-empty report and an exact
line-by-line comparison. Line endings are normalized, so a CRLF worktree is not drift.
Regeneration itself still needs POSIX directory handles: the pinned ArchKeel refuses safe
report-file output on other platforms. On a native Windows checkout, run the guide targets
in WSL, a container, or CI; the line-ending normalization does not change that requirement.
The check is deterministic for the pinned revision: two consecutive runs produced the
same SHA-256 before the guide was checked in. Its unit test changes one line and
asserts the check fails with a unified diff.

The guide states declared facts, not verdicts. Its gap section is part of the report;
do not delete a gap to make the guide shorter. The authoritative CI receipt remains
`test-artifacts/architecture/ce-recursive-target/validation.json`.

## Canonical contract format

```sh
python script/format_contracts.py           # write all architecture contracts
python script/format_contracts.py --check   # report drift, exit 1
make contracts-format-check                 # the CI entry point
```

The formatter preserves declaration order. It only normalizes indentation to two
spaces, separators, Unicode text and one trailing LF newline; it does not sort arrays
or rewrite meaning. `contract_paths()` discovers the root contract and every
`architecture-contract.json` below `docs/architecture/inner/` in a stable order.
`--check` is idempotent and exits non-zero on any non-canonical file with its path.
The negative-control test writes a compact contract and expects that failure.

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

`tests_ce/architecture/test_contract_public_agreement.py` checks that every root public
entry owned by a mounted component is also published by that mount, and that every
public entry lies inside its declaring component's module scope. The small allowlist
holds reviewed outer-boundary-only publications; add an entry only with a reason in the
test. The negative control removes the descriptor stack from a temporary copy of the
errors mount and asserts the failure names both JSON paths and the symbol.

## Declaration gate

`script/architecture_study/archkeel_status.py ... --gate` fails on a rule FAIL, on any
gap whose subject points into `/declarations/` (including
`trojan_horse_reach.unmatched`, `.ambiguous`, `.repeated`, `.invalid` and future refusal
kinds), and when the applied declaration count differs from the declared count. Each
defect is printed with its declaration id, source file and declared line; the scan's
observed line is shown when the gap supplies it. The badge still reflects rule verdicts,
but the gate no longer treats an unapplied declaration as mere diagnostics.

After #876 and before #877, the gate reports
`CE-RDBMS-TABLE-INSPECTION datamimic_ce/engine/io/clients/rdbms_client.py:717 (scan reports line 744)`
with `20/21 declarations applied` and exits 1. After merging #877, the same receipt
reports `35/35 declarations applied` and exits 0 with the same rule verdicts. The unit
tests use a temporary fixture with a wrong line as the negative control and an applied
declaration as the positive control.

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
