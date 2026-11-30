# Amendment 217 — remaining IO boundary types

2026-11-30. [Owner decision for #779][decision] on the pinned ArchKeel main
`7eda4d8221bac9ea8d33c69babbb350c14d74c10`. Base `b1860fc5`.

- `MemstoreRow: TypeAlias = dict[str, object]` in `engine/io/contracts.py`
  describes a mutable row with DSL-defined columns and native cell values.
  The two concrete `Memstore` getters and both `MemstoreSource` getters return
  `list[MemstoreRow]`. The list is live when returned and may be replaced by a
  write or reconciliation; surviving row objects are retained.
- `RdbmsConnectionValues: TypeAlias = dict[str, object]` is the return type of
  `RdbmsConnectionConfig.get_connection_config`. It describes the full
  normalized connection dump, including user-supplied engine options. The
  RDBMS client keeps filtering those options through `_ENGINE_KWARGS`.
- `ColumnRow: TypeAlias = tuple[object, ...]` and
  `RandomRowsByColumnsClient` type the client column read that
  `Memstore.removeNotExistingIds` performs. The protocol is CE-only, has one
  positional-only method, and is exported from `engine/io/api.py` and declared
  public in the root and inner IO contracts. EE keeps
  `get_ordered_rows_by_columns` and needs no protocol.

The Runtime readback annotation changes from `list[object] | None` to
`Sequence[object] | None`. `list` is invariant: a returned `list[MemstoreRow]`
is a `Sequence[object]` but not a `list[object]`. No readback behavior changes.

`Statement.get_parent_full_name` was annotated separately in #788; that
position of the original report is already decided.

Use exact `IO-API-TYPES` selectors on the `datamimic_ce.engine.io.api.` facade.
Each row has one selector for the complete written annotation and one for the
native cells at the given `container_depth`; `position` is `"return"` and
`field_path` is `""`.

| Qualified suffix | Complete annotation | Cell `container_depth` |
| --- | --- | --- |
| `Memstore.get_all_data_by_type` | `list[MemstoreRow]` | `2` |
| `Memstore.get_data_by_type` | `list[MemstoreRow]` | `2` |
| `MemstoreSource.get_all_data_by_type` | `list[MemstoreRow]` | `2` |
| `MemstoreSource.get_data_by_type` | `list[MemstoreRow]` | `2` |
| `RdbmsConnectionConfig.get_connection_config` | `RdbmsConnectionValues` | `1` |
| `RandomRowsByColumnsClient.get_random_rows_by_columns` | `list[ColumnRow]` | `2` |

This supersedes Amendment 181's statement that the concrete Memstore getters
remain unannotated. The `object` cells and open maps are intentional at these
exact positions; the selectors do not authorize them elsewhere.

[decision]: https://github.com/rapiddweller/datamimic/issues/779#issuecomment-7234033354
