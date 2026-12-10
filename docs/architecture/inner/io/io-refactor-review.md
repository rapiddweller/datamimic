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
