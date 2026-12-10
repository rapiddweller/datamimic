# IO boundary refactor review

The implementation follows the DATAMIMIC CE IO target accepted at Contract revision `16db31fd` on CE `1153ee7f`. The current recursive architecture Contract remains the enforcement source. The root IO facade drops 39 previous names and adds 31 names for the actual operations and exchanged types. The packaged dataset facade trades access to its scope, reader and cache for eight typed reads.

## Independent review

A read-only review of the export and packaged dataset slices found two issues. The implementation and tests were corrected for both.

- Export registration follows the accepted positional order, including execution ID before product name. Prepared pages retain their exact registration, and the negative control refuses a page from another session before dispatch.
- The headered CSV cache includes the separator in its read variant. Existing preloaded cache entries and repeated reads with the same separator retain their behavior.

A separate read-only review of source ownership, include and worker handoffs, and SQL and sequence commands found no additional actionable defect in the inspected paths. It exercised 44 focused checks. The review traced in-graph aliases, retired descriptor references, borrowed include clients and partial acquisition or decode failures against the prior behavior.

## Compatibility decisions

- Source counts and reads defer selector rendering and seed or RNG acquisition until the previous execution point. The named source interface keeps that timing inside the backend selection. An invocation with a row-dependent selector counts its own results in one query.
- Count requests carry optional facts for blank selectors, scripted sources and required selector counts. Generate row requests carry a diagnostic name when it differs from the name used for entity fallback. Nested CSV reads preserve the native typed string-valued records. These refinements differ from the literal draft type shapes.
- The IO exporter registry validates configured names when Setup queues declarations. A reserved ID remains an early error even when the descriptor ends before the pending clients would be bound. SourceScope owns construction and cleanup at the binding barrier.
- The existing workflow and rule definitions remain the active architecture gate. Contract data now reflects the reviewed module ownership, public names and exact native row allowances.

## Verification scope

Local controls include positive and negative SQLite cases, single- and multi-process file delivery, same-name branches, include ownership, selected datasets and the CE scenario suite. Live PostgreSQL and MongoDB drivers, the hosted pipeline and EE integration require their respective environments.

## Memstore ownership follow-up

Runtime keeps the store name registry and binds the same native store object into the descriptor script namespace. IO owns store allocation and readback. Runtime calls `create_memstore()` and `read_memstore_rows(store, entity)` through the IO facade. Readback returns `None` for an absent store, an empty list for an unwritten entity, and the live rows for a written entity. Strict source reads retain their missing-product error. The native store class keeps its module identity for script and worker compatibility.

An independent Q01–Q24 review traced the registry, script binding, Include and worker transfer, and the readback paths. Focused tests cover these paths and the existing IO publication assertions. The recursive CI gate remains on its existing pin and reports 254 PASS, 24 UNKNOWN, 0 FAIL, and 38/38 declarations applied.

The separately measured marker-6 target starts at owner-approved revision `16db31fd`. The MCP writer recorded the two approved Memstore operations and four approved request fields at revision `73467ed9`. With ArchKeel release/5.0 at `d7d4c984`, the target reports 1,098 `CE-REQUIRES` findings (baseline 1,112), 1,292 `WINDOWS-ACCEPTED` findings, and one `FIXED-RUNTIME-LOAD` UNKNOWN. These are repository-wide counts. Runtime no longer constructs the native store or invokes its raw readback member. The resolved `ExportSession.create_tables` call remains flagged despite its declared member grant. Member and signature limits still need separate evidence rather than grant expansion.

The Runtime → IO dependency still reports 11 uncovered accesses in this comparison. Four are resolved `ExportSession` member routes that require collector/evaluator reconciliation. Other findings include early client-ID validation and concrete configuration construction in Setup, plus request or settings types whose literal shapes still differ from the target. Those remaining accesses need ownership or shape decisions and focused controls. The IO-scoped runtime-window group also remains open. Its observed effects were not added to the Contract as approvals.
