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

## Client preparation and source selection follow-up

Baseline: `ebf49d2c`. Client preparation and exchange-shape updates are refactoring. The iterator and count/read changes intentionally correct product behavior.

| Decision | Consumers and preserved behavior |
| --- | --- |
| KEEP `SourceScope` | Runtime owns preparation and binding checkpoints. IO owns live-client lookup, transfer and disposal. Internal reads and exporters query by name instead of reading or mutating the registry. The existing script namespace receives its detached mapping. |
| SIMPLIFY client preparation | DatabaseTask and MongoDBTask pass their existing typed DSL models to one IO operation. It normalizes the configuration, preserves read restrictions and descriptor location, and rejects reserved exporter names before binding. Driver acquisition stays at the original checkpoint. The IO facade changes from 66 to 63 exports: four removed and one added. The exporter registry supplies name membership without importing connection configuration. |
| SIMPLIFY delivery and count requests | Runtime uses the producer slot to select the correct rows and preserves producer order. The IO delivery item carries entity, targets and rows. The unused slot and full name are gone from the crossing. CountSourceRequest carries one diagnostic name. Runtime retains its private cache identity. |
| MERGE dataset aliases and source priority | Domains uses the six canonical CSV and weighted-result aliases from the IO dataset module. Count and read use the same source-selection decision for each element. Generate still prefers the memstore over a same-named client, while Variable prefers the client. A selector routes Variable to its database except for its weighted-file cases. |
| KEEP ordered and random selection | Unpaged one-shot inputs are consumed once. Cyclic list output retains deep-copy semantics; iterators repeat their selected page in order. Seed and RNG acquisition remain deferred where the selected source requires it. |
| REMOVE obsolete routes | The exporter registry no longer validates connector declarations. The specialized Mongo collection counter and direct cross-module access to the live-client dictionary are removed. A missing measurement returns None; a measured empty source returns zero. SQLite name fallback measures the same table as the read. |

The marker-6 Writer candidate is `cb5a8a3d`. The four previously open source/settings exchange-type findings are gone from Runtime → IO. The remaining four findings reproduce only when Eval follows an authorized facade method to its implementation. Direct binding controls distinguish allowed (PASS), forbidden (FAIL) and computed (UNKNOWN) for each of the four members. The [ArchKeel issue](https://github.com/rapiddweller/archkeel/issues/2532) carries the exact finding IDs and reproduction.

With ArchKeel `d7d4c984` on both sides, the repository-wide target counts are 1,096 `CE-REQUIRES` findings (baseline 1,098), 1,292 `WINDOWS-ACCEPTED` findings and one `FIXED-RUNTIME-LOAD` UNKNOWN. These are not clean target verdicts. The new shared router introduces exact uses of existing DSL constants and SourceFileFormat members whose declared routes are incomplete in marker-6. The collector also attributes the existing read-restriction write to IO after preparation moved there. Those findings remain visible. No broad grants were added to cover them.

## IO closure delta

Baseline: `e1bc6efd` and marker-6 `cb5a8a3d`. Variable and Key declaration models each require a string name. The two Variable read paths pass the required model name, and the weighted-key path supplies a string label. The request keeps `name: str`, marker-6 declares `text`, and a boundary test checks agreement with both models. No JSON-template behavior changed.

The hosted runtime shard exposed a missing `KeyError` cause on SQL target lookup and stale test doubles that still exposed the registry. Missing targets again preserve the portable cause while SQL interpolation runs before lookup. The Domains dataset loader now imports its named operations and exchange types. It no longer requests the whole IO module as an object. Marker-6 revision `ba93c0d8` binds the already-declared JsonValue, NamedQuery and NamedTable types without additional grants.

| Classification | Evidence and remaining scope |
| --- | --- |
| Product defects | SQL error cause and the Domains module-object access above are corrected. The four authorized Runtime-to-IO ExportSession calls remain unchanged. |
| Contract defects | Marker bindings for the three exchanged types are corrected. The remaining IO outbound findings are 115 occurrences against Errors (37 IDs) and 63 against DSL (45 IDs). Most Errors rows use named IssueCode members; DSL rows include member routes and exact vocabulary references. A missing declaration and an incorrect Eval route require different fixes. No new permission was inferred from an observation. |
| ArchKeel defects | Four facade-member cases independently fail for authorized calls while direct controls distinguish PASS, FAIL and UNKNOWN. The upstream reproduction is in [ArchKeel #2532](https://github.com/rapiddweller/archkeel/issues/2532). The collector also labels a written pickle import, two UnpicklingError references and an imported SQLAlchemy inspect call as dynamic imports. |
| Missing evidence | The 104 IO-assigned runtime windows include 100 writer holds: 73 own-state ownership holds, 23 module-namespace holds and four reflection holds. Examples include ordinary instance initialization and actual reassignment with unproved reach. The inventory is incomplete. Keep unresolved writes and incomplete scope visible. The exact hosted service and EE results are tracked in the PR verification notes. |
