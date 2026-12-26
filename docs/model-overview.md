# Inspect a project model without executing it

The model overview is a read-only Authoring projection. It lets an editor or
agent find the products, sources, targets, field declarations and acceptance
rules in a project before asking Build to prove anything.

```sh
datamimic authoring model-overview /absolute/project
datamimic authoring model-overview /absolute/project --product orders
datamimic authoring model-overview /absolute/project --topology
datamimic authoring schema --name model_overview_result_v1
```

In CE MCP, call `datamimic_model_overview` with
`{"project": "/absolute/project", "product": "orders"}`. Omit `product` for the
summary. For a large project, start with `{"project": "/absolute/project", "limit": 50}`
and pass each returned `next_offset` as `offset` for the next page. In the CLI use
`--limit 50` and `--offset`. A limit of 1 to 100 selects products in declaration
order. Use the same model revision while paging. A product focus is a separate
request and returns the matching declarations and their incident relationships.
For a compact whole-model view, use `--topology` or MCP argument `"topology": true`.
It counts all inspected `generate` and `iterate` declarations, including unnamed
ones, and reports named declaration and distinct literal product counts. Source
categories count declarations; target categories count explicit comma-separated
targets (so a declaration without a target contributes no target). The first 20
foreign-key roles declared in acceptance are included, with an omitted count.
The first 20 distinct nearest named XML parent/child product pairs are reported as
`lexical_nesting`, with occurrence counts, the first child location and an omitted
pair count. A pair uses the immediate enclosing product declaration: if that
product is unnamed, no pair is inferred through it. Links and pairs with any
label over 128 UTF-8 bytes are omitted and included in the respective omitted
count. These are static XML containment only, not foreign keys, cardinality
or runtime execution relationships. Diagnostics are limited to 100 with an omitted count. This view cannot be combined
with a product focus or pagination. It is a static declaration inventory, not a
runtime graph: expressions, implicit dependencies, dynamic includes
and runtime behavior are not inferred. Missing or unreadable files and acceptance
metadata can make the inventory incomplete; check `outcome` and `diagnostics`.

Each request inspects the project once. The overview, topology and field
reference views use the same declaration and Acceptance rules. A page limit
only limits the displayed products. It cannot remove a candidate from a
reference lookup. Field details are collected for the requested product.
A later request reads the current files again. If an included descriptor or
the Acceptance document changes, repeat the identified lookup before using
a declaration ID.

CLI and MCP call the same application method. The type is also
published as `model_overview_result_v1` in the Authoring schema bundle.

Try the checked-in sample from the repository root.

```sh
datamimic authoring model-overview tests_ce/unit_tests/test_authoring/fixtures/model_overview --product customers
```

## Result version 1

| Field | Meaning |
|---|---|
| `schema_version` | `"1"`. Use the version to select a compatible consumer. |
| `outcome` | `ready` means the supported declarations were inspected. `partial` means usable facts remain and one or more declarations could not be inspected. `rejected` means the entry or project was unavailable. |
| `entry`, `files` | Project-relative entry and successfully inspected descriptor files. |
| `products` | Named `generate` and `iterate` declarations in the selected view. Each has its XML location, its declared source and targets, and associated acceptance check kinds. `fields` is populated for the requested product. |
| `diagnostics_omitted` | Number of diagnostics beyond the first 100 in a paged, focused or topology response. The unpaged summary includes all diagnostics. |
| `topology` | Aggregate declaration counts, endpoint categories and bounded acceptance-declared foreign-key links when requested; null otherwise. |
| `next_offset` | Offset of the next summary page, or null when the response has no next page. |
| `relationships` | Foreign-key pairs declared in `acceptance/build.json`. Paged summaries leave this list empty. Product and field references are declarations; Build evaluates them. |
| `diagnostics` | Structured codes and available project-relative locations. A partial response can include healthy products next to an unresolved include. |

Locations use project-relative POSIX filenames and 1-based lines. Field paths
start with the product name and list any nested output keys. Focused detail
includes named `id`, `key`, `attribute`, `reference`, `nestedKey`, `array` and `list`
declarations and explicit file-source `columns`. Reference mappings with
`<field target="…">` appear at the containing field path and point to the mapping
line. A nested `generate` or `iterate` appears
as its own product. Implicit source columns require a separate check. The
product list is a reproducible inventory grouped by discovered file. The
descriptor defines runtime sequencing.

Source and target endpoints carry a kind and a safe declaration value when
available. A file name describes the declared locator. Existence, content,
implicit columns and connection state require a separate check. Dynamic or
unknown endpoints have no value. SQL selectors, script expressions, credentials,
sample values and external locators are outside the projection. Dependencies
hidden inside expressions or helpers require a separate review.

## Find references to a field

Use the field query before changing a field in an existing project. It returns
the XML declaration and explicit references in the acceptance contract, with
JSON Pointers for the contract locations. Foreign-key roles can be found from
either endpoint. The query also reports check fields such as grouping and
reference keys.

```sh
datamimic authoring field-references tests_ce/scenarios/s75_pseudonymize_exports \
    --product safe_orders --field-path customer_pseudonym
```

In MCP, call `datamimic_field_references` with `project`, `product`, and
`field_path` (an array of field-name segments below the product). Repeat
`--field-path` once per segment in the CLI for nested fields. The result schema
is `field_references_result_v1`.

The result distinguishes known declarations from unresolved dependencies.
An ambiguous field query reports candidate source locations so an agent can
inspect the authored declarations. It does not choose a product or assert
relationships when the name is ambiguous.

Review reported dynamic includes and opaque expressions before assuming the
returned references are exhaustive. For opaque XML expressions, including
generator constructor calls, it locates the first such expression per descriptor.
Source fields without declarations and XML attribute output shapes are reported
as unresolved when they affect the lookup. The query reads project declarations.
Build verifies the saved model against its acceptance contract.

Literal workspace-relative XML includes are inspected. Runtime includes,
property files and external paths are outside the traversal. The overview
reads at most 128 descriptor paths and limits each descriptor read and the
optional acceptance read to 1,000,000 bytes. It makes no source connection,
reads no source data or scripts, launches no process, and writes no project
files.

`ready` and `partial` exit with code 0 in the CLI. A rejected result exits with
code 1, while invalid CLI usage keeps the CLI's usual usage behavior. A declared
check has status `declared`. Run Build to obtain evaluated checks and use the run
and target evidence to verify delivery.

## Platform consumers

CE binds the operation to a local workspace. A project-scoped host can bind the
same operation to an authorized project revision, use the same schema for MCP
and UI, and apply its own access rules before exposing results. An editor can
start with the product inventory, then request field details when a user opens a
product. A save-point comparison can match model addresses across revisions and
link both sides to their XML locations. Rendering, snapshot selection, and
authorization are responsibilities of the host.

## Find one authored declaration

Product names can repeat. Query `datamimic_model_overview` with `product` and
`identify: true` to see each declaration's location, lexical parent when present,
and opaque `declaration_id`. Fields also have a `field_id`. In the CLI, use
`--product NAME --identify`. Without opting in, the response shape is unchanged.

Pass the same product and `declaration_id` to either the overview or
`datamimic_field_references`. Supply `field_id` to select one of several
definitions with the same field path. The path still needs to match. For an
unknown or stale ID, repeat the identified product lookup. IDs are bound to
the bytes of the inspected descriptors and the acceptance file, when readable.
They select XML declarations or explicit source columns, including declarations
on the same line. They cannot select execution occurrences. A repeated include
still points to the same authored declaration and is reported as uncertainty.

The nearest enclosing product is lexical containment in the XML file.
A foreign-key role in the acceptance contract names products and fields. If
that name identifies multiple declarations, scoped inspection does not attach
the contract to an arbitrary declaration. A source or target endpoint is an
authored dependency, and by itself does not establish a product-to-product
edge. Runtime verification is a separate result of Build and execution. Static
inspection does not evaluate dynamic includes or expressions.

Use `topology: true, topology_product: NAME` (CLI
`--topology --topology-product NAME`) to filter the lexical connections and
declared foreign-key links to those incident to an exact product name before
applying the response cap. Project counts and endpoint totals remain global.
An exact-name filter can recover links omitted by the project-level cap.

An incident role whose other endpoint is ambiguous remains a name-level
declaration. Product and field queries report `ambiguous_acceptance_endpoint` for that
role and `missing_acceptance_endpoint` if the other product was not found.
Requesting IDs does not change these diagnostics. A local role pointer
can still be useful when the other endpoint is unresolved.

## Find direct source and target mentions

Pass `client: "mem"` (CLI `--client mem`) to find generated or iterated
products whose literal source or target names that client. Use `identify:
true` for a declaration ID on each match, even when product names repeat.
The usual limit and offset apply to the matches. Then query a selected
product and declaration ID for fields, or read the descriptor for expressions.

The client filter includes written operations such as `db.update` and
`db.update()` for client `db`. Overview preserves target order and repeated
mentions. Parameters do not create extra endpoints. A dynamic or unknown
endpoint can make a filtered result partial even when no product matches.
The filter cannot infer indirect reads through variables or scripts.
Only a run and its outputs can establish what was actually written or read.

## Trace a field before changing it

Use `field-lineage` to find where a value comes from. Use `field-impact` to
find which expressions, products, Python helpers and acceptance checks can
depend on it. Both commands accept a dotted path for a nested field.

```sh
project=tests_ce/scenarios/s12_personnel_approvals
datamimic authoring field-lineage "$project" --product positions --field-path seats
datamimic authoring field-impact "$project" --product positions --field-path seats
```

In MCP, pass the same `project`, `product` and `field_path` to
`datamimic_field_lineage` and `datamimic_field_impact`.

For `positions.seats`, the expression in `model/10_prepare.xml` converts
`this.seats` to an integer. The product reads `data/entity/demand.ent.csv`.
The query identifies the declared source without reading the data rows.

Inspect `unresolved` and `diagnostics` before editing. For example, the
`policy.max_seats` query locates a matching key in `conf/policy.properties`.
It leaves the binding open because the runtime can select another value.
A static answer cannot prove what a script returns. Use Build after an edit.
