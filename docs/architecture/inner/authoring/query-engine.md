# Field queries in Authoring

[Query Engine #1088](https://github.com/rapiddweller/datamimic/issues/1088)
uses one inspection per request. See the [CLI and MCP example](../../../model-overview.md#trace-a-field-before-changing-it).

```mermaid
flowchart LR
    Client["CLI or MCP"] --> Inspection["ModelInspection"]
    Inspection --> Read["inspect_model and ProjectReader"]
    Read --> XML["StaticDescriptors"]
    XML --> Facts["ModelFacts"]
    Facts --> Lineage["field_lineage finds sources"]
    Facts --> Impact["field_impact finds consumers"]
```

The reader enforces project boundaries and read limits. The requested scope
controls which files it reads. The descriptor parser associates each expression
with its declaration and field path while it still has the XML element.
Two fields can share a line and a leaf name. A line number locates evidence
for a person. It cannot identify a field on its own.

Both projections keep unresolved evidence. A literal file name identifies
a declared source. A property key or a helper definition alone cannot prove
the value selected at runtime. Queries never run scripts or write files.
The edit operation checks the file revision and validates the proposed XML
before it writes. Build checks the result separately.

## Next changes in order

1. **Share expression analysis in `domain/script_semantics.py`.** Impact
   extracts names. Lineage parses the same syntax independently to follow
   scopes. Preserve the receiver and path for `this.city`, `parent.city`
   and `approval.city`. Test literal and computed lookups, loop variables
   and invalid syntax. Both queries must identify the same literal read
   and report uncertain bindings without inventing a source.
2. **Keep the simple lookup for S12.** A local trial indexed all fields and
   scripts by declaration and path. For `positions.company_id` the median
   projection took 1.90 ms without the index and 2.08 ms with it. For a
   90-step chain in a 5,000-field product, it fell from 51.91 to 4.47 ms.
   These medians cover 33 projections of the same facts, including index
   creation and excluding file reads. Revisit this only for real deep
   chains. Keep every candidate, the cycle check and the depth limit.
   Any index must expire with the inspection.
3. **Measure the edit reply separately.** In the S12 trial, the formatted
   edit result alone took about 31 KB. Keep the existing response compatible.
   Test lossless compact JSON first. Preserve the diff, both revisions,
   validation outcome, diagnostics and unresolved evidence.

## Acceptance checks

Run the [field query tests](../../../../tests_ce/unit_tests/test_authoring/test_query_engine_s12.py).
Check nested fields on one line, ambiguous producers, unreadable includes,
dynamic lookups and repeated dependencies. Compare CLI and MCP results.
Check that read-only requests leave every project file unchanged.

Repeat the [S12](../../../../tests_ce/scenarios/s12_personnel_approvals)
edits on separate copies. Trace `positions.seats`, `positions.company_id`
and `policy.max_seats`. Each edit must change only the requested attribute.
Keep comments, escaped text and the seven existing Build diagnostics.
Compare the bytes of both queries, the revision and the edit reply with
the nine model files. Report the JSON format and token estimate separately.
