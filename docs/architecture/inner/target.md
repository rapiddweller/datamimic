# CE / EE target architecture

The [public API decision](#public-api-decision) and [component access guide](#component-access-915)
set the target for [epic #915](https://github.com/rapiddweller/datamimic/issues/915).
The [Marker 6 root](../../../.archkeel.json) and component contracts define the
machine-checkable boundaries. See [contract maintenance](../contract-maintenance.md)
for the verifier pin and [integrated acceptance](#integrated-architecture-acceptance)
for the evidence still required.

The recursive design dates from 2026-09-27. The dated sections below record
earlier decisions, including [Astra's semantic review](semantic-review/astra-target-decision.md)
and [Amendment 20](../refactoring-study/experiment-2/amendment-20.md).

Alex's decisions: equal physical core paths, EE leads shared semantics, stable root
`errors/`, no legacy import shims, no Rust or EE runtime configuration in CE.
Delegated grouping and interface decisions remain marked `decided_by: agent` in JSON.

The source-to-target map and recursive review are in
[historical structure review](https://github.com/rapiddweller/datamimic/blob/8af7fb80bb899000869ddba14b71ce135e7f97f7/docs/architecture/inner/structure-review.json). The shared root below applies to
both `datamimic_ce` and `datamimic_ee`. See [EE migration](edition-alignment.md)
for edition-only additions and the superseded Experiment 3 proposal.
The recursive migration used per-file responsibility declarations. The historical
review explains earlier moves. The active ArchKeel contract defines the permitted
dependencies and access on a given revision. File coverage alone cannot establish
semantic ownership or migration completion.

The root
`__init__.py` is an inert package initializer, not an environment owner.
CLI and MCP executable startup load only the startup cwd `.env` with
`override=False` before reading settings or transport defaults. Library callers
prepare their own environment. Runtime settings resolve on use. Descriptor
`.env.properties` lookup remains separate. This deliberately changes the old
import-time bootstrap behavior ([Amendment 68](../refactoring-study/experiment-2/amendment-68.md)).
The regular root package remains the installed-distribution origin anchor, owned only
as exact module `datamimic_ce` by `distribution`, without descendant scope or grants
([Amendment 173](../refactoring-study/experiment-2/amendment-173-root-distribution-owner.md)). Engine
is an implicit grouping namespace; DSL, IO and Runtime retain their own modules.
Neither grouping introduces a catch-all component. External Engine introspection/discovery compatibility,
other Python versions and EE packaging remain UNKNOWN
([Amendment 171](https://github.com/rapiddweller/datamimic/blob/384b7723d950d8b312b1080d23ffd89a5343c9b0/docs/architecture/refactoring-study/experiment-2/amendment-171-engine-namespace.md)).
Interfaces is an implicit grouping namespace; CLI, MCP, demo, project and Python
retain their existing owners. Active CLI/MCP initializers and descendant entrypoints
remain. Parent package introspection changes; external discovery compatibility and
EE wheel discovery remain UNKNOWN ([Amendment 169](https://github.com/rapiddweller/datamimic/blob/384b7723d950d8b312b1080d23ffd89a5343c9b0/docs/architecture/refactoring-study/experiment-2/amendment-169-interfaces-namespace.md)).

## Authoring and Errors adoption — 2026-10-18

The active Authoring/Errors target is amended by [the migration contract](../../migrations/authoring-errors.md). It replaces the persisted CE Intent/Scaffold contract with DM JSON, transaction-scoped Build expectations and persisted XML. Python becomes >=3.11. Existing CE parser, Runtime and IO owners stay in place. Application consumes typed ports; bootstrap alone selects CE adapters. Complete capture, acceptance, optional export smoke and requested full replay remain separate required proofs. The physical target below records the intended ownership.

The implemented promotion retains six Authoring owners: API/bootstrap, Domain, Application,
Ports, Projection and Adapters. Schema assembly belongs to Application because it coordinates
the descriptor port; Projection receives facts and gains no Ports dependency. IO client
ownership includes `io/failures.py`; only `io.api` exposes its transport normalization.
The pure DSL metadata contract is public without loading execution implementations.
Errors publishes exact `descriptor_scope`, `get_descriptor_name`, `get_descriptor_stack` and
`get_issue_definition` operations for logical error identity and catalog lookup; their existing owners remain unchanged.
Python 3.11 replaces `_compat`; old Intent/Scaffold owners and their public grants retire.

The recursive inventory retains the historical source commit and records 59 new modules and
14 retired targets for this adoption. Large Domain, adapter and error-catalog leaves were
reviewed: they contain named DTO, execution, or issue-family owners; arbitrary new grouping
would add navigation without removing a responsibility. The former exact-layout and move-map checks were removed. The active contract
provides the current architecture rules. This inventory is structural coverage,
not completed runtime or external-service verification.

### Contained descriptor resources — 2026-10-18

Approved before implementation: DSL input owns `ResourceReader` (`Path -> bytes`),
`read_resource_bytes`, `resource_reader_scope` and `resource_reader_active`, exposed through
`dsl.api` and exact pure input operations for IO readers.
Normal execution retains `Path.read_bytes`. Authoring binds its existing secure workspace
reader around validation and private-child execution. XML, properties and IO file/chunk
readers use this boundary, including paths resolved after property substitution; scoped reads
bypass process-global resource caches. The reader owns no IO or Authoring imports. Existing
IO-to-DSL and Authoring-to-DSL dependencies suffice; no new component or dependency grant.
This closes the observed eager-properties and substituted-source escape paths without
claiming that arbitrary descriptor Python becomes sandboxed.

Domains passes the installed dataset root to the named readers in `engine.io.files.api`.
IO Files owns `packaged_dataset_scope`, the file cache and the concrete reader.
The public row and record types describe exactly what the Domain dataset loader receives. Environment-selected and custom paths keep the active workspace
reader. This preserves packaged generators without granting arbitrary outside reads or adding
a Domain-to-DSL dependency; dataset root semantics remain with Domain and reading with IO.
Domain also publishes `configured_dataset_overrides` through its existing API. Bounded
execution rejects inherited DATAMIMIC_ROOT/DATAMIMIC_DOMAIN_DATA before catalog/runtime
reads; normal execution retains those settings. The variable-name facts stay with Domain.

### Native boundary corrections — 2026-10-18

Root Authoring publishes named request/result DTOs and keeps internal bounded execution
requests and full captures private. Its schema returns and registry-validated DM JSON scalar
property maps have exact wire-position permissions. Five named constructor protocols remain
typed composition inputs. In-memory parser properties retain the same exact native map
contract as file parsing. No general map or opaque-value permission is introduced.

Native construct checks retain all prohibitions except two explicit single-construct cases:
`parse_literal_values` preserves the foreign `ast.literal_eval` result needed by existing
CE literal modes; `validate_capture_values` inspects the complete state of a captured ObjectId.
The bounded worker reply is a versioned JSON envelope (`worker_reply`): the parent validates
typed fields and registered error facts before it builds a message and rebuilds no exception
(#837). Other `Any` or reflective constructs remain prohibited. Vendor-cause normalization stays
with IO Clients; exporter-cause normalization stays with IO Exporters, removing the reverse
client-to-exporter dependency. [Amendment 214](../refactoring-study/experiment-2/amendment-214-ce-authoring-measurements.md)
records the historical adoption ceilings. [Amendment 215](../refactoring-study/experiment-2/amendment-215-current-base-reader.md)
records the current-base semantic union and reviewed reader control.
[Amendment 216](../refactoring-study/experiment-2/amendment-216-windows-snapshot.md) binds the Windows
snapshot correction and exact tightened call ceiling; UNKNOWN remains explicit.

## Component access (#915)

Review each path below against its provider contract and the consumer's
declared operations and type members. These paths describe intended access.
A missing permission needs review even when the import already exists.
A type used in a signature does not give consumers ownership of its implementation.
Check downstream Python and EE consumers before removing a published contract.

| Owner | Supported path and reason |
| --- | --- |
| Interfaces | CLI, MCP and Python adapt caller inputs. Project name validation and README wording belong here. |
| Authoring | Transports use `authoring` for operations and `authoring.contracts` for existing request and response types. Bootstrap composes the starter with the workspace writer. Only full project creation accepts explicit overwrite. |
| Runtime | `engine.runtime.api` and `engine.runtime.contracts` expose execution and session contracts. Runtime schedules source binding and updates the script namespace with the returned batch. |
| IO | `engine.io.api` owns binding, named reads, commands and export sessions. Use `engine.io.contracts` for export identity and smoke requests and `engine.io.files.api` for installed datasets. Clients and their capability protocols stay inside IO. |
| DSL | Authoring, Runtime and IO share `engine.dsl.targets` for export targets and `engine.dsl.vocabulary.source_capabilities` for source semantics. For distributions, consumers use `engine.dsl.vocabulary.enums.distribution_enums`. For XML, properties and scoped reads, all four consumers use `engine.dsl.parsers.input`, the public package of `dsl-input`. They use `engine.dsl.api` for the other parser and statement capabilities. IO uses named input, setup and vocabulary definitions directly. Domains consumes the exact distribution and converter vocabulary without loading the complete parser. |
| Domains | Authoring reads field specifications for the catalog. Runtime asks `entity_uses_identifiers` about direct identifiers and calls `create_entity_service` with the run registry and selected inputs. Domains supplies a read-only set of built-in converter factories through `converter_bindings` and derives the Hash key from the run seed. Runtime evaluates expressions and applies the chain in descriptor order. Domains owns constructor inspection and binds the registry. Runtime controls scheduling and the lifetime of the registry. The Python lookups `get_entity_spec` and `get_entity_service_factory` remain available to external callers. |
| Errors | Consumers use `errors` for error types, descriptor context, catalog lookup and error construction. |
| Resources and randomness | `resources.api` locates packaged demos. `randomness` supplies the RNG protocol and weighted index operation. |

### Python migration

Pass preconfigured sources as `SetupContext(..., sources=open_sources(task_id, stores.find_memstore, bindings))`.
The former `clients=` argument is removed. Optional arguments following
`default_line_separator` are keyword-only so positional values cannot shift silently.
Use `scope.bind(declarations)` for the newly bound script names. It does not expose
a snapshot of other bindings. A failed batch leaves the previous bindings in place.
IO still owns cleanup of resources created before the failure. Import
`ExecutedExport` and `SmokeExportRequest` from `engine.io.contracts`.
The IO API no longer exports `RegisteredClient` or `RandomRowsByColumnsClient`.
Use named IO operations from ordinary Core code. See the [trusted script
exception](#inspection-and-trusted-execution) for existing scripts.

### Source declarations

Use [`engine.dsl.vocabulary.source_capabilities`](../../../datamimic_ce/engine/dsl/vocabulary/source_capabilities.py)
directly from Authoring, IO and Runtime. The DSL owns the accepted kinds of input
and the interpretation of suffixes. The module has no dependency on IO or the parser.

| Question | Component API and owner |
| --- | --- |
| What can this element read? | DSL returns a frozen `SourceCapability` from `source_capability_for(element, source_type)`. A specific shape replaces the generic row. Unknown elements return `None`. |
| How does this input behave? | `source_file_format_for` chooses the longest supported suffix in context. A resolved capability also exposes `file_format`. `rows.wgt.ent.csv` is a weighted entity file for a variable and for generate; both resolve to `SourceFileFormat.WEIGHTED_ENTITY_CSV`, and generate draws by weight. `source_file_format` recognizes the suffix independently of dispatch. |
| Is the value a possible expression? | DSL checks syntax with `accepts_expression`. Runtime evaluates expressions, using `nested_source_expression` to extract the contents of braces. IO receives resolved values. |
| Which binding is available? | Authoring checks visible declarations and project files. IO selects live clients or memstores, opens files and reads rows. `is_weighted_draw` identifies the formats that take precedence over a variable selector. |

Discovery projects `source_capabilities()` in declaration order. A nested key
can read a memstore with a list shape or with no shape. A dict reads JSON.
DM402 now rejects a literal memstore for a dict before execution. An incomplete
include graph still cannot prove an undeclared name.

Migrate component imports of `SourceFileFormat` and the format and catalog
operations from `dsl.api` to this module. Replace individual flag lookups with
one resolved capability. Its `allows_client`, `allows_memstore` and `file_formats`
describe that context. Use `accepts_expression` in place of branching on the
former dynamic-source enum. Product and trusted script entry points are unchanged.

### Source and numeric distributions

Import `SourceDistribution`, `NumberDistribution` and `is_positional_number_sequence`
from [the distribution vocabulary](../../../datamimic_ce/engine/dsl/vocabulary/enums/distribution_enums.py).
This replaces the two enum imports and the `POSITIONAL_NUMBER_SEQUENCES` import
from `engine.dsl.api` for component code. The generator expression namespace
still supplies `NumberDistribution`.

| Question | Owner and behavior |
| --- | --- |
| What did the descriptor declare? | Authoring uses `SourceDistribution.from_declaration`. Missing and invalid input yield no declared mode. The original XML distinguishes DM301 from DM105. Runtime uses `coerce` to apply the execution default. |
| Must the reader load every row? | DSL owns `needs_whole_pool(unique)`. Authoring uses it for DM302. Runtime plans weighted draws and chooses the read window. IO selects rows. |
| Can repeated draws exceed the input length? | `samples_with_replacement` identifies cumulated draws. Lint, bounded execution and Runtime apply their own count and cycle checks. |
| Does a number sequence restart in each worker? | DSL classifies the key with `is_positional_number_sequence`. Domains computes capacity, Authoring checks demand and Runtime refuses unsafe multiprocessing. |

IO applies the same window to every ordered file format, including DbUnit.
It filters and projects the file, applies the offset and then selects the requested
rows. Runtime requests a finite, non-scripted ordered file once per worker chunk
and slices that selection into pages. A cyclic file keeps only the physical
pool after offset or filtering. IO selects each page by absolute position and
copies repeated rows independently. Database, memstore and scripted reads
stay page-local. A filter still runs once per chunk.
Count discovery is separate. Authoring can use a DbUnit table length as bounded
evidence and checks the captured result independently.

### Include identity and ownership

The input package owns XML decoding, properties syntax and the active resource
reader. A workspace profile loader supplies a fallback reader so an active
candidate overlay or proof recorder retains control. DSL owns whole-value
property reference paths. A flat properties file can supply a single path
segment. A dotted reference requires nested bindings.

Authoring reads the entry once per validation and uses the same tree for
include discovery, compilation and diagnostics. Validation and effect
inspection each retain successful property reads for that request, within the
graph byte and count limits. Each include still counts towards the graph budget,
even on a repeated read. A new request observes edits to the files.

The Authoring domain enumerates lexical include sites in document order.
The XML path in a step is relative to the entry directory. Each caller
decides which sites it can follow.

| Consumer | Unit of work | Incomplete input |
| --- | --- | --- |
| Overview and Field References | Inspect each portable XML path once. Retain the immediate include locations and any enclosing product identity for identified queries. | Preserve known declarations and report gaps for dynamic, repeated, unreadable or cyclic includes. Never execute a step. |
| Lint and Build | `DescriptorValidator.validate_project` returns the entry findings and the step analysis from one traversal per request. Each accepted XML site has its own parsed document, original bytes and caller chain. | Diagnose the failing edge and continue with valid siblings where possible. Lint distinguishes rules from incomplete analysis. Build requires the graph to pass. |
| Bounded execution | Revalidate the private project copy with its own reader. Count repeated calls separately and enforce byte, depth and step limits. | A per-row XML include cannot prove bounded product attribution. The worker refuses it. Runtime still owns dynamic execution. |

A caller may include the same step before and after a properties update.
Resolve targets in each invocation's own tree. Keep the digest of the original
bytes in both cases. Inherit CSV defaults from the immediate caller and sample
each distinct URI and default once. The external-effect check must see both
invocations even if the second selects only local outputs.

The [building and room example](../../../tests_ce/unit_tests/test_authoring/fixtures/building_rooms/datamimic.xml)
follows an entry through a subdirectory to a second step and checks two rooms
per building. It uses synthetic data. Coverage of the private school model,
dynamic selections and external databases remains separate.

### Built-in descriptor vocabulary

Grammar, parsers and Authoring use `GENERATE_TAGS`, `KEY_TAGS` and
`DATABASE_TAGS` from `engine.dsl.vocabulary.constants.element_constants`.
Retain the written spelling. An `iterate` needs a source and an `id` can
define a primary key. Database declarations exclude memory stores.

The DSL resolves XML and model spellings through `ElementSchema.resolve_property`.
The XML attribute view retains all registered attributes for lint. The ordered
`properties` view excludes fields that represent content. For example, `execute`
represents `uri` and `script` through content. An `include` keeps `uri` as a
property. The catalog and document schema use the same Authoring projection of
that view. Building the catalog never requires decoding a generated schema.

The codec normalizes properties once per direction. It checks constraints
against the XML attributes it will emit. Reading back the serialized XML
preserves the canonical document for semantic hashes. Duplicate spellings
are rejected at the second spelling. For a source-driven generation, DM JSON
`traversal_count` accepts non-negative integers and braced expressions.
`traversal_limit` accepts integers from one. JSON booleans and numeric strings
are invalid for both fields. XML keeps its textual `count` and `maxCount`.
A maximum alone bounds a range and does not guarantee an exact row count.

Authoring calls `engine.dsl.api.attribute_is_true` for raw XML attributes.
The same model coercion handles `yes`, `on`, `true` and `1`. Invalid or
missing input leaves the gate closed. Value validation still reports invalid
syntax. A rule requiring the presence of an attribute checks presence separately.
The DSL resolves inline choices through two operations in `engine.dsl.api`.
Runtime calls `value_choices` with the selected scalar expression. Lint and
acceptance call `value_vocabulary` for the declared alternatives. Both use
the same population and weight checks. The low-level literal parsers remain
available to Python callers.

- Indexed draws require a nonempty sequence or a mapping with keys from zero
  through its size minus one. Mapping insertion order does not affect a draw.
- Unique draws iterate keys or set members. Only the acceptance vocabulary
  sorts set members. Runtime keeps draw order, cursor lifetime and I893 on
  exhaustion. A standalone `None` consumes no draw.
- Repeated entries count separately for weights. Lint defers whole property
  references until resolution. Authoring reports DM105 at the attribute.
  Runtime reports I836 for invalid values, I890 for count mismatches and
  I891 for invalid weights.

`engine.dsl.api.value_origin` selects the producer and its unevaluated input for
keys, elements and variables. A variable first considers a source or entity.
The remaining order is script, constant, string, values, generator, weighted
source, pattern, native key range, then type. Empty text is present. A missing
producer returns `None`. DSL translates native key ranges into generator calls.
Runtime binds the generator, owns its cache and applies decimal scale.
Explicit generator attributes still use the live constructor signature, including
custom generators. Neither lint nor the DSL needs to instantiate a generator.

### Model constraints and diagnostics

The DSL owns the declared constraints, truth and presence gates, conditional
value sets and the count exemption for source-free statement operations.
Use `engine.dsl.api.element_vocabulary()` for an inspection. The DSL caches one
read-only view per pair of element and constraint revisions. Registering or
removing an extension refreshes the next lookup. Resolve the written tag with
`get(tag)` before canonicalizing it. An alias shares field metadata with its
canonical element but may have additional rules. For example, `iterate` requires
a source even though the codec represents it as `generate`.

The component API no longer re-exports registry lookups, revision counters,
constraint constructors or unbound rule evaluation. Only the DSL inspects
model fields and applies their scalar conversions. Authoring owns the catalog,
DM JSON representation, diagnostic locations and execution policy. It uses
`bounded_strategy(tag)` for execution classification. An unknown tag has no
schema and its strategy is unsupported.

| Question | DSL operation | Consumer |
| --- | --- | --- |
| What failed on this element? | `ElementSchema.violations` returns the semantic violations in declaration order, including advisory facts. | Authoring evaluates an element once per lint context. It groups evidence by rule, attaches locations and builds safe hints. |
| Which scalar types and distributions are valid? | `ElementSchema.value_domain` resolves a current value domain. An absent domain and an empty domain are distinct. | The schema rules apply source-specific type exemptions and numeric distribution guidance. |
| Does this compiled element meet its declared constraints? | `ElementSchema.check` raises the first enforced error. | The DM JSON codec translates the failure to its original property path. |
| How do raw model validators behave? | `check_constraints` skips advisory facts and returns the original dictionary on success. | The model supplies the relevant declarations and retains field validation. |

Model errors can contain input values. Only use schema names and declared
static messages for a names-only remediation. A new lint invocation evaluates
the declarations again, including lazy suppliers.

### Generation declarations and entity names

Use `engine.dsl.api.iter_generate_statements` to enumerate a parsed setup or
generate subtree. The iterator visits the parent before its children, includes
every declared branch and preserves duplicate names. Build inspects the same
declarations that Runtime uses to assign worker slots. An executed-path lookup
still follows only the recorded branches. It cannot assign stable slots.

`GenerateStatement.direct_keys` returns the immediate keys and IDs in source
order. Runtime uses them to prepare generators. For `createTable`, the DSL
provides an immutable `TableDeclaration` with the product name, output entity,
ordered primary key and explicit key types. Runtime passes it to IO without
examining the fields. Each invocation gets its own `TablePages` even when
the export session reuses a writer. IO infers the remaining columns from the
first nonempty page, prepares the table and returns planned DDL for Build.
It checks later pages for schema drift before dispatch.
`find_positional_key` also checks nested declarations and inactive branches.
It visits siblings from right to left to preserve which key the error names.
Runtime applies the parallel execution check after resolving the worker count
and skips it for zero rows.

Runtime measures the current invocation before asking the DSL for
`iter_source_descendants`. The DSL skips the entire subtree of a nested
selector that supplies its own count or contains the effective variable
prefix. That generate measures its sources when the parent row is available.
Runtime owns the cache and invalidates it after writes.

For a variable, the DSL checks storage compatibility after Runtime resolves
the effective `sourceScripted` setting. Runtime prepares one `VariableSource`
per task. Each call to `read` advances the prepared iterator, opens a deferred
expression on its first row, or runs the iteration selector against the
current row. Stored data and fixed values repeat. A stored iterator starts
at the page's global offset and stays on the same row for repeated field reads.
The [Python import table](../../migrations/imports-4.3-to-5.0.md) still supports
constructing `VariableSourcePlan`. Execution keeps its mutable reader separate
from that frozen value.

IO resolves named sources through `read_values`. An empty result is final.
Only `None` lets Runtime evaluate the source as an expression and pass the
iterable to `select_variable_values`. IO applies the page once. Seeded and
unique selections need the entire pool before slicing. Ordered expressions
can advance lazily without requesting a seed.

`GenerateStatement.pool_selection` gives IO a frozen selection for a seeded
draw. It stays separate from `SourceDeclaration`, the physical read and
length cache key. The DSL checks weighted entity attributes. Runtime attaches
the source location to I983 and supplies a stable seed once per loaded chunk.
IO selects rows within the absolute chunk window and removes the weight column.
Ordered file reads reuse one decode and wrap cyclic rows without drawing a
seed. Scripted ordered files and database reads keep their page windows.

References preserve an omitted distribution as `None`. An explicit value
uses `SourceDistribution`, including `RANDOM`. The DSL keeps ordered
source-key and target pairs together in `ReferenceDeclaration` and rejects
duplicate keys or targets. Its `selection` distinguishes independent draws
from a pool. An omitted distribution with a cycle means source order.
IO reads the columns and maps whole rows. Runtime owns cursor reuse,
scope identity and the timing of seed and random-source access.

The DSL parses the time window and expands a resolved series count with
`TimeSeriesConfig.row_count`. An omitted count means one series. Zero stays
zero. Authoring leaves dynamic counts unknown and reads declared source
columns with `column_names`. Runtime evaluates count expressions, applies
the row limit and calls `at` with the global row index.

Use `engine.dsl.vocabulary.product_identity.resolve_source_entity` for SQL and
memstore reads. It replaces the former `engine.io.api` helper. The first
nonempty value wins in the order `sourceEntity`, `type`, `name`. Mongo collection
selection stays in IO and has no implicit product-name fallback.

### Row conditions and loops

The DSL checks branch order and exposes the expression on
`ConditionBranchStatement`. Only the final `else` has no expression.
Runtime evaluates expressions against the current row in declaration order.
It dispatches the first matching branch through the task registry. A more
specific registration still wins over the shared branch task. Factories
for inactive branches no longer run. Keep setup work out of those factories.

The built-in branch records its identity on the condition for executed-path
lookup. This history cannot select a destination for another row. The
worker publishes the selected child batches to sibling scripts after the
branch completes. Only a generate or condition can contribute nested
products. A composite reference returns fields for the current row.

A `WhileStatement` supplies the expression, body and iteration limit.
Runtime rechecks the expression after each iteration, keeps row mutations
and raises when another iteration would exceed the limit.

### Child elements

The DSL owns child membership. `ElementSchema.allowed_children` preserves XML
spellings and `canonical_children` gives the names for the catalog and DM JSON
validation. An empty collection means a leaf. `None` permits any child.
The DM JSON schema keeps the spellings needed to distinguish a primary key
(`id`) from a regular `key`.

### Generation state

The DSL collects `GenerationFeatures` in one pass over the declared subtree.
The result preserves repeated generator expressions and their key database,
entity declarations, uniqueness or composite constraints and deferred includes.
The walk does not open include files. Runtime resolves entity metadata,
generator instances and live database types, then applies the first matching
single-process policy. A sibling's declarations cannot influence that choice.

The DSL keeps the declared worker count. Runtime resolves the actual count and
worker allocation for each invocation in a `GenerationPlan`. A nested generate
or nested key restores the enclosing plan on exit, including failure. The
invocation ID survives the separate serialization of context and generators.
Two successive calls with equal counts still reserve separate sequence ranges.

For a bounded run, Authoring registers a `BoundedGeneration` per declaration
in `RunRequest.bounded_generations` as it transforms each descriptor. The map
uses statement identity because product names can repeat. Included descriptors
share the same map. Runtime uses one worker and accumulates the resolved rows,
short nested lists and planned tables for each product. The per-call limit
and the run-wide row budget have different scopes. Two orders can request
two lines each with a per-call limit of two. The run budget must cover all
six rows. An unbounded run does not allocate this map.

The Authoring adapter's `CapturePlan` indexes possible producers by store and
entity once per inspected include graph. Each step tracks its own product names
and records actual writers before target isolation. When the run finishes,
the plan compares capture with Runtime's measurements and the selected store.
A genuine second producer for the same store and entity leaves attribution
unknown. Separate stores may hold the same entity without ambiguity.
Only unfiltered file measurements can establish physical source exhaustion.

### Bounded runs and external effects

The project effect check loads XML through the workspace reader. It calls
`DescriptorParser.parse_root` on each checked tree with the descriptor directory,
inherited properties and workspace profile loader. Each include occurrence keeps
its own tree. A step included before and after a property change can name two
different clients. An unreadable project produces an unresolved effect.

The DSL walks declarations in source order with `iter_declarations`. It does
not open includes or select branches. Authoring collects direct memstore and
client declarations with `SetupBindings`. The project check considers the
whole literal include graph. The bounded run retains the clients visible to
each invocation and checks unresolved includes before admitting scripts.

Both paths classify destinations with `classify_targets`. The project check
reports external effects in declaration order. The bounded run strips external
writes from its private execution copy and can retain an isolated SQLite
database for table proofs. IO owns live connections and exporter dispatch.
A declared read-only connection still counts as an external effect.

### Export target declarations

Use [`engine.dsl.targets`](../../../datamimic_ce/engine/dsl/targets.py) for the
meaning of a declared target. This module replaces the target helpers under
`statements.generation` and `vocabulary.enums.operation_enums`. It imports
neither IO nor the descriptor parser.

| Question | Contract | Example |
| --- | --- | --- |
| What did the descriptor spell, and in what order? | `split_targets` keeps spelling and order, splitting only on top-level commas outside strings and nested delimiters. | `CSV, CSV` gives two entries. |
| Which exact spellings does a generate statement execute? | `parse_consumer` returns the existing `EffectiveTargets` set. | `CSV, CSV` gives one spelling. |
| What names and arguments are declared? | `parse_export_targets` returns ordered `ExportTarget` values. | `CSV` has no parameter map. `CSV()` has an empty map. |
| Which spellings can bind a memstore? | `plain_target_names` maps each valid spelling without a suffix to its name. The original spelling remains available for dispatch. | `mem`, `mem()` and `'mem'` resolve to `mem`. A client operation such as `mem.delete` cannot bind a store. |
| Which client does one target name? | `resolve_target_client` accepts a raw spelling or a parsed `ExportTarget`. It uses the parsed name and strips only a recognized operation. `shop`, `shop()` and `"shop"` identify the same client. | `shop.upsert` selects `shop`. `shop.patch` keeps the full name and has no operation. |
| Is the suffix a known write operation? | `ExportTarget.operation` identifies recognized operations. The suffix remains available for diagnostics. | `shop.patch` has an unknown suffix. IO must refuse it rather than insert rows. |
| Which database entity receives output? | `resolve_target_entity` uses targetEntity, then type, then name. | A product named `slots` with type `demand` writes to `demand` by default. |
| Which CE memstore entity receives output? | `resolve_memstore_entity` replaces `GenerateStatement.memstore_entity` and uses targetEntity, then name. | The same product reads `demand` and writes `slots` in [scenario 16](../../../tests_ce/scenarios/s16_memstore_read_write_entities/). |

`resolve_memstore_target` selects the first known plain memstore name in
lexical order. Callers supply membership only. Lint, Build, the bounded plan,
worker allocation and IO delivery share the decision. For `live, archive`
with both stores present, only `archive` receives the product. A reader of
`live` therefore needs another producer. Other exporters keep their delivery
multiplicity. Smoke export checks every declaration for external writes.

`GenerateStatement.validate_write_intent` owns the order of the write checks.
A one-time clear or drop must be source-free and root-only. For a row write,
a database delete without a selector fails with I928 before any table rule
can produce I984. Authoring checks the original declaration before removing
targets. Runtime supplies live client facts before a source scan. An empty
client map means no matching clients. A skipped operation needs only a shape
check. A table validated before isolation retains its original DDL clients.

The statement resolves its effective target spellings once for operation
checks, scheduling and written-source invalidation. Changing the effective
set invalidates that resolution. No live client or row data enters the DSL.
The [SQLite write cases](../../../tests_ce/integration_tests/test_generation_writes/)
compare bounded evidence with actual delivery and verify rejected writes
leave the original rows intact.

### Generate statement ownership

The review starts at `387c7220`. A permission is a consumer and member pair.
A use is a distinct member, source path and line on a receiver typed as
`GenerateStatement` or a union containing it. These are static observations,
not execution frequencies. The 23 shared members below count twice.

| Original consumer | Members | Decision |
| --- | --- | --- |
| Both | `count`, `min_count`, `max_count` | DSL interprets them once per query as `declared_count`. Both drop the bounds. Authoring also drops raw count. Runtime keeps it for Factory substitution and sequence reservation outside a plan. |
| Both | `get_time_series_config` | DSL caches the parsed window on the declaration. Runtime expands a series and assigns ticks. Authoring uses `rows_per_count` to translate requested series to rows. |
| Both | `separator`, `selector`, `distribution` | Remove all three from Authoring. The DSL identifies full-pool selections. Runtime renders selectors and supplies the read window. IO selects rows. |
| Both | `cyclic`, `offset`, `where` | Runtime applies these through IO. Authoring requires a finite producer for memstore readback and cannot certify a short filtered request from the kept row count alone. |
| Both | `source`, `source_entity`, `type` | Bind a read to a file, client or producer. Authoring uses `source` and `memstore_source_entity` to identify a producer. File bindings take precedence. Runtime supplies the original entity and type to IO. |
| Both | `name`, `full_name`, `source_line` | Retain product identity, qualified capture scope and origin. Two includes can share a name without sharing execution evidence. |
| Both | `targets`, `target_entity` | Preserve dispatch spellings, isolate external effects and identify the physical sink. A client ID alone cannot express an operation or exporter parameters. |
| Both | `create_table`, `is_statement_operation`, `validate_statement_operation`, `validate_create_table`, `validate_delete` | Both consumers use `validate_write_intent` in place of three individual validator grants. They still distinguish one-time execution from row generation. |
| Runtime | `delete_target`, `direct_keys`, `sub_statements` | Determine worker restrictions, plan direct keys, execute children in order and derive page width. Do not infer direct keys by a recursive search. |
| Runtime | `page_size`, `num_process`, `mp_platform` | Plan execution using setup limits and actual worker constraints. |
| Runtime | `blank_selector_attribute`, `needs_selector_source_count`, `weighted_entity_problem`, `source_tag` | DSL identifies invalid declarations and defers nested selectors during the source scan. Runtime attaches the source location. |
| Runtime | `script`, `source_script`, `variable_prefix`, `variable_suffix` | Runtime evaluates scripts at invocation or page scope. DSL now resolves both variable markers against the active setup. A script result needs a page window. An IO page already has one. |
| Runtime | `columns`, `unique`, `weight_column` | Runtime takes columns from the source declaration. IO reads selection settings from the DSL pool selection once per worker chunk. |
| Runtime | `converter`, `export_uri` | Apply converters and register output under the declared URI. IO controls physical delivery. |
| Authoring | `target_client_ids` | Retain table proof selection. Runtime now uses the same identities to invalidate cached lengths after root and nested writes. |

The DSL operation `resolve_variable_delimiters` replaces 12 Runtime member
permissions across setup, generate, key, element, variable and nested key.
Each missing or empty marker inherits independently, starting with `__` on
both sides. Includes inherit the active pair and keep overrides local.
DSL uses the effective prefix to defer selectors even before a row exists.
Runtime provides the current scope and evaluates expressions when their
inputs are available. In particular, a scripted source can still refer to
values created by row tasks. IO reads data without interpreting markers.

Both consumers use `declared_count` and `source_exhaustible` to distinguish a
range from an expression and a finite traversal from sampling with replacement.
Runtime retains `file_format` for file reads.
A count expression is passed as its body and runs only in Runtime.
An omitted series count means one series. An omitted ordinary count can
defer to a source. The inclusive bounds are shared with `nestedKey`.
A bounded cap lives on `BoundedGeneration`. It must never supply a missing
mandatory count during descriptor validation.

Runtime caches a measured length by product, source and read window.
The window is a private hash key. It includes the source entity, type,
separator, selector, script, condition, offset, columns and script mode.
Two same-named children can read the same CSV with different offsets.
The first must still see the full file when the second skips one row.
The count scan returns its measurement directly to the task. Selection,
warnings and evidence use that value without rebuilding the key.
The additional typed uses in Runtime include these cache inputs.

One run provides the file length. Authoring no longer opens a file to count
it before execution reaches the declaration. No measurement means no file
exhaustion proof. A failed assertion excludes later sources from the Build
read set. An unfiltered offset reduces the physical rows available. The
series multiplier applies to requested rows only.

| Original static observation | Before | After |
| --- | ---: | ---: |
| Runtime member pairs / uses | 42 / 167 | 44 / 170 |
| Authoring member pairs / uses | 24 / 75 | 21 / 53 |
| Authoring permissions on IO `CountSourceRequest` | 11 | 0 |

The [bounded generation cases](../../../tests_ce/integration_tests/test_bounded_generation_planning/)
cover the next change from `b394780`. Authoring drops four direct
`GenerateStatement` permissions and takes two semantic reads (21 to 19).
It also drops `TimeSeriesConfig.ticks_per_series`. The two remaining
`TimeSeriesConfig` calls parse and count series for the document projection.

Recheck with the generation tests in
[bounded execution](../../../tests_ce/unit_tests/test_authoring/test_dryrun_bounds.py),
[page reads](../../../tests_ce/unit_tests/tasks/test_data_source_length_refresh.py)
and [counts](../../../tests_ce/unit_tests/test_runtime_counts.py).
Keep the seeded replay of scenarios 39, 69 and 70. Looking up the lazy
context RNG reserves a child seed even when a literal needs no range draw.
The typed inventory documents use. It cannot prove native enforcement.

Authoring carries the parent product name down the existing traversal. Neither
consumer needs permission to reconstruct operation errors from problem tuples.

Authoring checks declarations visible in the document and its entry scope.
IO owns the supported operations for each database family. The Authoring
adapters use `engine.io.api.client_export_operations()` for lint and discovery.
IO checks the bound client at execution. Invalid declarations retain
the appropriate lint diagnostic, unresolved effect or exporter error. Computed
receivers and expanded keyword maps cannot establish a statically named target
and explicit arguments. They now fail parsing.
The DSL constructs an `ExportTarget` directly from each syntax node.
Numbers (including signed numbers), booleans, containers and `None` cannot
name a target. They remain valid literal values in keyword arguments.
Each call accepts only named literal arguments. The parser rejects positional
arguments, unpacking and repeated argument names before IO selects a client.
Separate calls can use the same argument name.

Declare operations as unquoted `client.operation` or `client.operation(...)`.
A quoted bare name such as `'CSV'` remains a name. Quoted dotted strings such
as `'db-prod.clear'` and `'db.update'` fail parsing before client selection.
A quoted name never grants a write operation. The statement count check
and IO share the same interpretation. For example, `CSV(a=1, b=(1, 2)), JSON`
has two targets. Only identical stripped spellings collapse at execution.

For component imports, migrate `dsl.api.parse_function_string` to
`dsl.targets.parse_export_targets` and use `name` and `params` attributes.
Use `dsl.targets` for `EffectiveTargets`, `split_targets` and
`names_statement_operation`. IO publishes `buffered_exporter_names()` for
registered file formats. `dsl.api.DIAGNOSTIC_EXPORTERS` supplies the three
diagnostic names. Individual exporter names stay in the DSL vocabulary for IO.
The existing Python imports of `ExportOperation`, `parse_consumer` and
`resolve_target_entity` through `dsl.api` still resolve to the same definitions.

## Physical target

```text
<edition>/
  __init__.py                    inert package initializer
  randomness.py                  shared RNG protocol and weighted-index primitive
  interfaces/
    cli/                        inert package, executable startup, command registration, presentation
    mcp/                        inert package, executable startup, optional typed tool transport
    python/                     DataMimic, test harness, factory entry points
      datamimic.py  data_mimic_test.py  factory.py
    demo.py  project.py
    bundle/                     deterministic archives of public CE contracts
  authoring/
    __init__.py  bootstrap.py    public operations and lazy adapter composition
    contracts.py                existing requests and responses used by transports
    ports.py                    named typed adapter protocols
    domain/                     DM JSON, requests/results, capabilities, diagnostics, expectations
      acceptance_contract.py  acceptance_evaluation.py  capture.py  proof.py
      build_verification.py  row_conditions.py  environment_bindings.py
      rules/                    retained raw XML schema, semantic and cross-statement checks
    application/                app, compile/decompile use cases, Build and raw XML transactions
      descriptors.py            descriptor reads, revision checks, edits and lint
      project_run.py            project runs and verified reads of recorded CSV files
      schema.py                 actual DTO/codec schema assembly through ports
    adapters/                   codec, catalog, validator, policy, workspace and bounded child execution
    projection/                 pure acceptance facts and response evidence samples
  engine/
    dsl/
      api.py  targets.py
      vocabulary/
        constants/  enums/      canonical names and closed values
        source_capabilities.py  source-format and source-mode facts
        contracts/              pure content and bounded-execution metadata
        product_identity.py  value_literals.py  shared capture/literal conventions
      model/
        validation.py  constraints/  flow/  values/  setup/  generation/
        setup/generators/       named and stateful generator definitions
        registry.py             schema facts, never parser implementations
      parsers/
        base/  flow/  values/  setup/  generation/  document/  input/
          properties.py  resource.py  xml.py
        registry.py             concrete bindings, composed by DescriptorParser
      statements/
        base/  flow/  values/  setup/  generation/  traversal.py
    runtime/
      api.py  contracts.py
      lifecycle/                invocation, configuration loading, cleanup
      logging.py  process_titles.py
      contexts/                 execution state, row/iteration scope
      storage/                  run-local store handles and lifecycle
      scripting/                expression evaluation, seeded expression globals, read-only script helpers
        plugins/                only real extension implementations
      tasks/
        base/                   task protocols, shared count resolution and dispatch
        registry.py             ordered bindings, loaded once by tasks/__init__.py
        setup/                  ordered descriptor/client/store/generator/state-machine declarations
        flow/
          branches/  loops/  commands/
        values/
          key_variable_task.py  scalar/  structured/  reference/task.py  variable/{task.py, iterator.py}
          construction/{converters.py, entity.py, entity_constructor.py, factory.py, global_increment.py, sequence_table.py}
        sources/                generate.py, length.py, nested.py, reference.py,
                                variable.py, chunk_source_reader.py; statement/context-to-IO adaptation
        generate/
          task.py  export_order.py
          workers/              selected execution strategy
          policies/             capability-based concurrency reduction; no services wrapper
    io/
      api.py  contracts.py
      failures.py               IO-client-owned vendor cause normalization for transport
      memstore.py               raw mutable rows, aggregation and injected-client reconciliation
      clients/                  connections, transport and vendor details
      connection_config/        typed connector settings
      data_sources/             read/count/selection/pagination policy
      files/                    narrow dataset API, readers and cache
      exporters/
        core/  formats/  database/  diagnostics/
        registry.py             exporter construction from target strings
        session.py              worker registration and page dispatch
        lifecycle.py            chunk finalization, artifact publication and temporary-file cleanup
  domains/
    api.py  facade.py
    registry/                   entity/generator discovery and request validation
    domain_core/
      contracts/                schema and domain value types, not executable entities
      datasets/                 neutral path/inventory primitives, no shared generators
      runtime/                  RNG, seed, clock and deterministic primitives
      base_entity.py  base_domain_generator.py  base_literal_generator.py
      base_domain_service.py  property_cache.py
    shared/
      models/  services/  generators/
      datasets/                 locale/profile lookup and dataset loading
      demographics/             profile policy and sampling
      literal_generators/
        numeric/  primitives/  temporal/  person/  contact/  business/
        identity/               codes/, keys/, security/
      converters/
        base/  text/  temporal/  privacy/  structural/
    finance/                    contracts.py, models/, generators/, services/; luhn.py remains local
    healthcare/                 models/, generators/, services/
    insurance/                  models/, generators/, services/
    ecommerce/                  models/, generators/, services/
    public_sector/              models/, generators/, services/
  errors/
    base.py  codes.py  factory.py  formatters.py
    catalog/
  resources/
    api.py  demos/  examples/
```

DSL `flow/` uses the same branches/loops/commands families; DSL `values/`
uses scalar/structured/references/variables families. These are grouping names,
not a new DSL vocabulary. Keep model, parsing and statement layers separate.
Exporters has seven deliberate owners: shared primitives, three output families,
construction, worker page dispatch and completion. Session and lifecycle use
registry independently; another grouping would add no boundary (amendment 86).
IO retains eight distinct owners after separating the mutable Memstore from
exporters. Runtime owns store registration/lifecycle; IO Memstore owns raw rows,
aggregation and its existing caller-supplied client reconciliation. Generic source
loading, paging and cyclic selection stay in IO/data_sources. The empty nominal
Exporter marker lives in IO contracts to avoid a storage/exporter cycle.
[Amendment 168](../refactoring-study/experiment-2/amendment-168-memstore-data-owner.md)
records the exact no-shim move, changed Python module/serialization paths and
separate behavior/worker acceptance. No old defining-module alias is retained.
Every existing CE source scope, including namespace folders and initializer-only
code, has a review entry; exact module moves take precedence over package moves.
Unchanged leaf modules stay with their reviewed owner. Non-Python datasets keep
their resource paths unless an independently verified packaging migration requires a move.

Seven children is a review trigger, not a correctness law. The exact retained
groups and reasons are in [the historical structure review](https://github.com/rapiddweller/datamimic/blob/8af7fb80bb899000869ddba14b71ce135e7f97f7/docs/architecture/inner/structure-review.json). Domains keeps its real
facade beside registry and API; ordered setup declarations remain together.
Adding a wrapper solely to reduce a count would make navigation worse.

## Public API decision

DATAMIMIC CE remains a modular monolith. Review a boundary by asking which
decision the consumer needs, who makes that decision and what the consumer can
observe or change. A shorter import path does not settle those questions.

| API audience | Contract to preserve | Evidence to request |
| --- | --- | --- |
| Product | CLI commands, MCP tools and supported Python entry points | Names, request and result shapes, exit codes, errors and effects |
| Component | A named operation or exchange type used by another Core component | Provider, consumer, purpose, input and output types, permitted effects and a forbidden use |
| Extension | Custom generators, converters, trusted Python scripts and host integration | Supported imports, callbacks, identity, lifetime, rebinding and compatibility with existing hosts |

Classify the **use** of a contract. The same type can cross more than one
boundary while retaining a single definition and semantic owner. For example,
a CLI request uses a product contract while a Python callback uses
an extension contract. These audiences introduce no new packages or services.
Keep only permissions supported by a named consumer or an explicit owner decision.
A script example alone cannot grant access to ordinary Core consumers. An absent
static import leaves external and dynamic use unresolved.

### Public grant inventory (#915, WP0)

From the repository root, run
`.venv/bin/python script/architecture_study/member_inventory.py --public > public-grants.csv`.
The default command below still reports individual members. Both reports use the same
nearest component contract and mypy analysis. Neither command changes a permission.

Each public row represents one consumer's permission to use an operation
(`through`), a type (`uses`, even with no members) or a constant. For example,
filter by `runtime`, `dsl` and `value-syntax.resolve_variable_delimiters` to see
where Runtime requests the active markers, which function the DSL facade exposes
and what it takes and returns. Compare the Python inputs and output with the
declared contract signature. An empty contract signature means the contract
does not specify one. The report does not verify signature equivalence.

The report selects one source site per grant. A call or symbol reference takes
priority over an indirect member use. For example, a consumer can read a field
of a returned object without importing its class. Only members named in that
consumer's grant qualify. A result is the inferred type of a call or attribute.
A parameter identifies a supplied positional argument's declared type. Union
receivers and possible results are candidates. An import alone can be a
required re-export. An unresolved row needs inspection. Use the project
environment and review diagnostics on stderr. Missing dependencies can turn a
typed parameter into an import-only entry.

The purpose comes from the dependency rationale and can cover several grants.
Review necessity separately for each consumer. This report covers declared CE
edges. It cannot establish runtime frequency, ungranted access, test use, EE
compatibility or external extension use.

### Member permission inventory (#915, WP0)

Run `.venv/bin/python script/architecture_study/member_inventory.py > grants.csv`
from the repository root. Each row joins a consumer, owner, type and member to
the dependency rationale and one source location. The nearest contract owns
the file. The unit is a permission, not an import, invocation or public export.

| Consumer | `22a7604b` | `5c193035` | Permission change |
| --- | ---: | ---: | --- |
| Authoring | 180 | 181 | `SourceFileFormat.DBUNIT_XML` — #991 moved file measurement out of Authoring. Added: `SourceFileFormat.CSV`, `ExecuteLanguage.PYTHON` (#1039). |
| Runtime | 451 | 456 | `SourceDistribution.ORDERED` — #991 replaced the direct comparison. Added: `ExecuteLanguage.PYTHON`, `.BASH`, `.SQL` (#1039); `Statement.name`, `.full_name`, `.source_entity` (#1035). |
| DSL | 23 | 23 | Replace `UserErrorBase.location` with `rebase_descriptor_path`. Errors owns the field update. |
| Other 11 contracts | 307 | 307 | None |
| **Total** | **961** | **967** | **3 removed, 1 added, 8 added later (listed above)** |

At `5c193035`, `GenerateStatement` had 21 Authoring and 40 Runtime permissions.
The source planning change takes Runtime from 37 at `f2f1154` to 34.
It replaces four direct reads with `pool_selection`. Runtime now uses
`SourceDeclaration.columns` and IO reads the four `PoolSelection` fields.
The earlier [ownership study](#generate-statement-ownership) counted typed
uses separately. [#1019](https://github.com/rapiddweller/datamimic/issues/1019)
tracks weighted input validity, reference selection and lint defaults.

| Audience of the selected use | Permissions | Scope |
| --- | ---: | --- |
| Production | 926 | CE component calls, including CLI, MCP and Python |
| Examples | 14 | Shipped demos and examples only |
| Packaging | 4 | CLI contract bundle |
| Dynamic extension | 23 | Runtime binds `RandomSource` methods for script expressions |
| Tests / EE | — | Neither owns a CE component grant. Downstream use is unverified. |

The inventory uses mypy's Python 3.12 view to include `binomialvariate`.
It inspects untyped bodies and prints diagnostics to stderr. The selected
sites comprise 500 typed accesses, 304 class references, 97 constructor
arguments, three context methods, three mapping keys and 60 union candidates.
A union identifies a possible receiver. A constructor argument does not prove
a field read. Review `unresolved` rows against the source before removing a
permission. Use `make architecture-check` for the native verdict.

### One decision per owner

| Question | Decision owner | Consumer obligation |
| --- | --- | --- |
| What does the target expression declare? | DSL owns naming, operation syntax, parameters and their ordering. | Authoring and IO consume the same interpretation. Preserve unknown or dynamic targets. |
| Which declarations and checks refer to this field? | Authoring resolves identities, source locations, include sites and acceptance references. | CLI and MCP preserve ambiguity, evidence gaps and the revision scope. |
| When does generation execute and which workers contributed? | Runtime schedules execution and records actual worker participation. | IO receives the execution facts for each export. |
| Can this backend perform the operation and when can it publish? | IO selects the client, manages resources and finishes all contributing chunks before publishing buffered results. | Runtime requests completion and reports partial effects. No cross-backend atomicity is implied. |
| What fields and generators does an entity support? | Domains owns entity descriptions, generation and conversion. | Consumers request the facts they need without reconstructing the registry. |

DSL has four capabilities. **Vocabulary** defines language elements and types.
**Parsing** constructs typed structures. **Semantics** interprets declarations.
**Statements** represent executable intent. Use existing definitions where
possible. Do not introduce a Python facade for each capability. A change to
target syntax should require one interpretation change and independent tests
for the affected consumers.

### Export and capture lifetimes

IO prepares a plain or metadata-bearing product for each page. These
internal named tuples preserve the two existing unpacking forms. Direct
Python calls with ordinary tuples use the same IO adapter. SQL and MongoDB
reject malformed tuple shapes and non-dictionary metadata before writing.
The target entity can change the table and file names while capture keeps
the declaration name. XML receives the original rows before JSON conversion.

Runtime asks the DSL statement for `delete_target` when deciding whether
to run sequentially. The same property supplies the affected clients for
diagnostics. The DSL selects the declared table targets from IO's bound
relational clients. Runtime retains scheduling and dispatch order.

Within one generation, IO reuses a buffered writer for equivalent options
on the same product, destination and format. The exporter determines its
extension. JSON and NDJSON can coexist. Each effective spelling delivers
its rows. Completion reuses the writer when the worker and finalizer share
a session. For separate processes the parent opens its own writer.

Runtime owns the capture lifetime. IO appends native rows to a private
list until the result mapping has been observed. The mapping remains live.
After observation, further deliveries replace the product list so retained
lists keep their membership and row objects retain their identity.

### Inspection and trusted execution

Python, CLI and MCP use `datamimic_ce.authoring.open_model_inspection(root)`
for four static queries. `ModelInspection` exposes `model_overview`,
`field_references`, `inspect_relationships` and `validate_candidate`. It reads
project files and exporter names without constructing a writer, an executor,
a project runner or the full DSL catalog. `AuthoringApplication` inherits the
same query implementations for existing Python callers.

Candidate validation reads proposed files through an overlay and shares
preflight checks with Build. Saved and proposed models use the same relationship
scope and field lookup. Applying edits requires a separate revision check on
the writable application. Run Build after applying to verify the resulting data.

Authoring separates inspection, edits and verification. Overview, Field
References and Relationship Inspection project the same internal `ModelFacts`
design without exposing it. Static inspection and Acceptance projection share
`exact_scope_field_reference` for exact `parent.<field>` copies and DSL
`resolve_source_entity` for source entity selection. Relationship Inspection
separates five non-exclusive evidence dimensions (`declared`, `resolved`,
`required`, `observed` — always `False` without execution — and `unresolved`),
and `ListedExpectation` preserves `target_subject` and `target_field` for
foreign-key checks so Build proof correlates with declared relationships.
Separate calls may read inputs independently. Static queries preserve partial
evidence and never execute the project. Build may request bounded execution
for verification. XML remains executable input and `acceptance/build.json`
supplies requirements. DM JSON is transient. Future query interfaces (such as
GraphQL or DMQL) reuse these consumer-intent capabilities rather than exposing
internal ASTs or adding a second authoritative model.

Trusted Python scripts may use already-bound live client objects in their
namespace, including supported reads and writes. Runtime composes that namespace.
IO creates configured clients, selects backends and releases the resources it
owns. Preserve binding identity, aliasing and rebinding within a scope. Test
include isolation, worker reconstruction and cleanup separately. The exception
does not allow normal Core code to import drivers, construct concrete clients
or inspect the client registry. Keep the existing script contract until a real
consumer or an explicit security requirement justifies changing it.

## Lifecycle and boundaries

The first diagram follows an inspection request. Both projections receive
facts with source identities and gaps. Neither projection invokes the other.

```mermaid
flowchart TD
  ENTRY["CLI or MCP"] --> APP["Authoring application"]
  APP --> INS["Read-only inspection"]
  INS --> FACTS["Internal ModelFacts"]
  FACTS --> OV["Model Overview"]
  FACTS --> FR["Field References"]
```

The second diagram shows the main execution responsibilities. CLI and Python
can request a direct run. Authoring can request a bounded run through its
adapter. A bounded MCP request does not authorize an unrestricted run.

```mermaid
flowchart TD
  CLI["CLI or Python"] --> RA["Runtime API"]
  AUTH["Authoring adapter"] -->|"Bounded run"| RA
  RA --> LIFE["Run lifecycle"]
  LIFE --> PARSE["DSL parsing"]
  LIFE --> SETUP["Setup and task dispatch"]
  SETUP --> GEN["Generation and worker scheduling"]
  GEN --> READ["IO source operations"]
  GEN --> DOMAIN["Domain generators"]
  GEN --> WRITE["IO export session"]
  WRITE --> RESULT["Completion or typed error"]
```

| Boundary | Owns or exposes | Excludes |
| --- | --- | --- |
| DSL | Element metadata, syntax, validation, typed statements and parser binding | Task execution, client connections and imports from Authoring |
| Runtime | Run requests, sessions, results, scheduling and capture | Connector and exporter implementations |
| IO | Source access, commands, file readers, export registration, writes and completion | Interpreting task statements or reading Runtime internals |
| Domains | Entity, generator and converter capabilities, domain datasets and deterministic primitives | Runtime orchestration or exposing registry state |
| Authoring | Project inspection, edits, verification, DM JSON, Build expectations and evidence | Reimplementing DSL semantics or making projections perform IO or execute Runtime |
| Errors | Stable codes, types, catalog, locations and formatting | Validation policy, runtime settings and database clients |
| Interfaces | Command, tool and Python adaptation | Duplicating workflow policy or calling workspace adapters and projections directly |
| Randomness | Shared random-source protocol and weighted selection primitive | Choosing domain distributions or scheduling workers |
| Resources | Locating and enumerating packaged demos | Executing demo code during discovery or authorizing internal imports |

Types live with their semantic owner. No global `types/`, `models/`,
`services/` or `utils/` catch-all. A public interface may be an existing typed
function or class. Publication to one consumer does not imply publication to others.
Concrete model and statement types are legitimate internal interfaces; concrete
clients and exporter implementations are not the Runtime-facing API.

The historical DSL pre-validation decision covered a bounded local slice. It
accepts raw `dict[str, object]` attributes and returns the same dictionary;
constraint facts remain closed
types. ArchKeel 0.8.5 can express the outer dictionary and depth-1 opaque-value
allowances at its eight input/return positions. Local bounded acceptance
removed eight findings (103 -> 95), with no added or changed remaining finding;
150 counted UNKNOWN remain, including lazy-supplier evidence. Opaque-value
acceptance does not prove type closure. This slice passes, but whole-goal
acceptance remains open.
([Amendment 91](../refactoring-study/experiment-2/amendment-91.md),
[ArchKeel #253](https://github.com/rapiddweller/archkeel/issues/253)).
Typed model construction still decides descriptor validity.

Authoring Domain owns acceptance and replay verdicts, full captures in `capture.py`,
and public evidence in `proof.py`/`requests.py`. Application sequences runs through
typed ports; bounded execution produces evidence. Policies never import the execution
adapter. The Domain inventory supersedes the earlier eight-child exception in Amendment 80.

The IO facade drops five unused concrete exporter re-exports; live runtime
consumers still use its Memstore and TestResultExporter types.
File readers own JSON shape classification internally; sibling source consumers
use the published row-loading operation. The exporter registry's Memstore
dependency is declared at IO-MEMSTORE.
File readers are published through `engine.io.files.api`, not the Runtime-facing
root facade. Removing its documented `FileUtil` import is a deliberate CE 5.0
Python import break, without a shim ([Amendment 81](https://github.com/rapiddweller/datamimic/blob/384b7723d950d8b312b1080d23ffd89a5343c9b0/docs/architecture/refactoring-study/experiment-2/amendment-81.md)).
Open reader values remain unchanged; the file facade is not yet covered by the
root boundary-type rule. Fewer root findings do not prove better reader typing.
Exporter sessions call the registry only to construct target exporters; target
construction has no dependency on session state.
The parent IO facade does not publish registry, exporter config, worker state,
buffered implementation, or exporter-list construction; those remain at their
owning modules. Runtime's crossing operation is `ExportSession`.
Runtime source-selection operations cross into IO through `io.api`; the
selection algorithms remain owned by IO data sources.
For SQL statements, Runtime selects the configured target and IO invokes it
through the `SqlScriptClient` capability. Do not restrict injected clients to
`RdbmsClient` or probe the capability before calling it; preserve one direct
method lookup and the method's native failure behavior.
Only the DSL target module consumes the low-level target parser. The linter
adapter supplies buffered exporter names to its rule context. Pure Authoring
rules do not import IO.

## Changes that need more than a file move

- Dissolve `tasks/task_util.py`: dispatch uses the existing registry; evaluation
  goes to Scripting; converter expressions stay with value construction; Generate
  owns page ordering, IO owns exporter setup/write/serialization.
- Dissolve `ExporterUtil`: the IO registry exposes the actual construction and
  consumption functions. Drop its unused serializer and path-check helpers;
  keep the live JSON encoder and XML-row conversion at their owners.
- Split source expression/context adaptation from IO read/count/selection policy.
  Preserve read, template evaluation and seed timing; never pass Runtime context
  or a closure over it into IO.
- Move the neutral dataset path/inventory primitive below `domain_core`.
  Remove the current `domain_core → shared` permission; do not replace it with
  an injection framework or a reverse facade.
- Keep ordered task bindings in `tasks/registry.py`. Task classes identify their
  statement type. The registry checks the constructor shape and passes only the
  required context and page. The reference factory takes its page at construction
  and reads the source at execution. One import in `tasks/__init__.py` composes
  the registry for fresh workers. Keep the generic fallback and extension
  registrations on `create_task`. DescriptorParser composes the parser registry.
- Keep lazy domain entities distinct from passive types: services compose entities
  and generators; entity properties may use generators, never the reverse.
  Move shared `DemographicConfig` to `shared/demographics/config.py` so generators
  do not import the entity-model layer. Model ownership is a narrow exception for
  cached properties whose extraction would change observable lazy reads or RNG
  order; generators own independent rules over resolved inputs. Preserve public
  getter/access and RNG order. The current exceptions are:
  - `Order.discount_amount` draws eligibility before resolving `product_list` and
    prices, then draws the discount rate.
  - `EducationalInstitution.founding_year` reads the reference year first and
    conditionally reads the public `type` property for its age range; keep that
    lazy access at the property rather than pre-resolving it as generator input.
  - `MedicalDevice.specifications` draws common values before lazy `device_type`
    access, then interleaves type-specific draws with generator helpers.
  - `MedicalProcedure.cost` is already model-owned because its cached calculation
    reads other lazy clinical properties between RNG draws.
  These cases do not grant general permission for models to generate independent
  values; any additional exception needs its own evidence and target decision.
- `IncludeTask` stays with Setup because it executes an included descriptor's Setup;
  putting it under Flow would introduce a reverse orchestration dependency.
- Drop Generate's empty `services/` wrapper. Policies sit directly beside workers;
  the EE policy implementations use the same owner.
- Move EE vendor-error mapping behind IO. `errors/` receives structured facts,
  not an import of the client SQL identifier parser.
- Retain grammar definitions at their typed owners. Split EE DSL contract
  models, parser binding, runtime reflection and bundle assembly by ownership.
- Keep validation semantics in DSL. `ModelUtil` is public only inside the
  DSL-model boundary for sibling models; it is not part of the parent DSL
  contract or `dsl.api`. Publish only the named validation functions needed by
  Authoring through `dsl.api`. Raw XML attributes remain an open mapping until
  model validation; do not present them as already validated DTOs.
- Treat the CE count-bound comparison bug as a separate behavior change. Do
  not fold the EE correction into a structural move before Alt/Neu descriptor
  results and the invalid-input behavior are reviewed.
- Narrow current IO/Runtime facades: a renamed concrete class is not a typed
  operation boundary. Existing root type findings remain visible.
- Keep Runtime source adapters split by operation: generate loading, source
  length, nested-key loading/finalization and reference selection. These modules
  adapt statements and context. IO owns selection from finite pools through
  `select_pool`. A named source and an evaluated expression use the same
  distinctness, distribution and exhaustion rules. Runtime supplies the
  stable seed after evaluation. Ordered streams stay lazy. Weighted draws
  retain their weight column and replacement rules.
- Errors owns descriptor locations and the logical include chain. Keep those
  identities intact when a transport presents diagnostics.
- Public Python module paths move for 5.0 without shims. Keep installed CLI
  command behavior via entry-point configuration; migrate repository scripts
  and documented callers in the same implementation slice.

## Integrated architecture acceptance

ArchKeel is the sole machine-readable architecture authority. The guide and
[epic #915](https://github.com/rapiddweller/datamimic/issues/915) explain the
decisions and collect review evidence. Do not generate grants from observed
imports or add a second rules engine. The Marker 6 migration retires the
recursive contract files. Reconcile remaining provider bindings and consumer
permissions on the same revision as the implementation.

Run `make architecture-check` on the exact candidate. Keep native PASS, FAIL
and UNKNOWN verdicts intact. Distinguish implementation violations, contract
omissions and verifier limitations. An unsupported check remains unverified
even if no rule returns UNKNOWN. A reduction in aggregate findings cannot
justify moving violations to a different consumer.

For acceptance, link the integrated revision, native report, relevant negative
controls, compatibility evidence and independent review from the epic. Verify
ownership and exclusions, supported consumers, single-owner exchange types,
encapsulation, unique semantics, acyclic dependencies and downstream behavior.
Record any intentional compatibility break with its owner decision and migration.
Static imports alone cannot establish behavior or safe dynamic execution.

### Dynamic Python and contract premises

Boundary-type checks assume that code outside the repository leaves the Python
standard library unchanged. This premise lets ArchKeel recognize supported
standard-library types and decorators where the scan can establish their
identity. It does not resolve changes seen inside the repository or establish
the reach of dynamically executed code. When a rule relies on a premise, read
its qualified verdict in the report.

| Owner | Dynamic boundary | What the contract can say today |
| --- | --- | --- |
| Runtime Scripting | Descriptor expressions in `engine/runtime/scripting/evaluation.py` and descriptor-supplied Python in `engine/runtime/scripting/plugins/` | CE executes user-provided Python by design and treats it as trusted code. Expressions can call runtime-bound objects, and plugin source runs as Python. There is no finite module reach to declare, so rules that need complete scripting reach stay UNKNOWN. An independently bounded contract would need a closed expression interface or an execution host with a data-only interface. |
| Runtime Generate | `engine/runtime/tasks/generate/workers/generate_worker.py` transfers the context, namespace and generator graph to workers using dill. | Persistent IDs restrict the client-reference path. They do not enumerate all classes and reducers reachable through the serialized graph. A bound would require explicit worker inputs and registered reconstruction. |
| IO | `engine/io/failures.py` replaces a parser, archive or driver cause with its type names before a bounded reply. | It no longer probes a cause with a pickle round trip; whether another cause crosses is the reply's own check against registered cause types (#837). |
| Authoring Adapters | `authoring/adapters/worker_reply.py` carries the bounded worker reply as version 1 of a JSON envelope. | The parent validates typed fields and registered error facts before it builds a message and rebuilds no exception, so this boundary has no object reconstruction left (#837). |

#### Historical recursive contract identifiers

The following naming convention applies to site and premise declarations in
the earlier recursive format. Preserve the IDs when reading historical reports.

An ID is `CE-<AREA>-<WHAT-THE-SITE-DOES>` in upper-case kebab form:

```text
^CE-[A-Z0-9]+(-[A-Z0-9]+)+$
```

Examples: `CE-EXPR-EVAL`, `CE-METADATA-USE-CASES-VERSION`.

- `<AREA>` is a short, stable domain word — `EXPR`, `PLUGIN`, `METADATA`,
  `RESERVED-NAME`, `RDBMS`, `GENERATE`, `SETUP`, … — never a lane, patch or
  issue code.
- `WHAT-THE-SITE-DOES` says what the site does. It never encodes position or
  order: no trailing ordinal (`-1`, `-2`, `-005`). If two sites are genuinely
  identical in purpose, name the distinguishing purpose instead
  (`CE-EXPR-EVAL-COLON-FALLBACK`).
- Provenance — the ArchKeel issue, lane or patch numbering such as `LA-035`
  and `MV-005`, CE issue numbers — goes only into the declaration's
  `provenance` field, never into the ID. A check code such as `DM314` names
  what the check does, not where the declaration came from, so
  `CE-RESERVED-NAME-DM314-IMPORT-TOKEN` is valid.
- Facts already held by their own fields (`user_code`, `trojan_horse`/`name`,
  `line`) are not repeated in the ID.
- IDs are unique across all architecture contracts and stable. Renaming an
  existing ID is a contract-text change that needs owner review.

The rule covers site/premise declaration IDs only. Rule and component IDs, UML
entity ids, and the separate declaration namespaces `public_commands`
(`CMD-*`), `paths` (`PATH-*`) and `spot_owners` (`SPOT-*`) keep their own
conventions. The separate naming validator has been removed.

The MCP CLI checks the availability of a fixed pair of optional packages with
`find_spec`; it does not load the packages at that site. The Resources API
uses a fixed package anchor with `importlib.resources.files`. ArchKeel's
declared-load prefixes include descendants, so declaring the resource anchor as
a load would also name demos and examples. These sites and the remaining
receiver and literal precision gaps are tracked in
[#834](https://github.com/rapiddweller/datamimic/issues/834).

## Recorded migration decisions

### S3G7 ownership amendment

PhoneNumberGenerator lives in `domains/shared/generators`; `domains/registry/generators.py`
owns the composed builtin inventory and capability projection. Process titles live
in `engine/runtime/process_titles.py` under Runtime Logging; the multiprocessing
worker keeps its local import. No legacy forwarding modules or descriptor edits.

### S3G10 IO-to-DSL imports

IO uses DSL vocabulary modules and input parsers directly; `dsl.api` remains the facade for external consumers.

### S3G13 Runtime internal boundaries

Contexts use the public script execution operation; task families share declared value-construction operations. `WhileTask` accepts the common subtask bases directly.
`Context` and `SetupContext` are public scripting classes, not DTOs.
Checked-in scripts rely on their class identity and client lookup. Type closed
state precisely; review dynamic positions individually. Do not wrap or remove
these exports merely to satisfy the type gate.

### S3G14 IO interface cleanup

The facade drops unused concrete exporter re-exports. JSON shape guards become
named reader operations, and the exporter registry declares its Memstore dependency.

### S3G15 Runtime-to-IO selection facade

Runtime callers use the IO facade for seeded unique and distributed selection;
selection behavior and generic signatures remain owned by IO data sources.

### S3G16 Domain service API

Publish the shared entity services, their `BaseDomainService` return contract, and demographic config through `domains.api`;
the six examples and affected shared-service snippets use that surface. The EE
checkout at `dc7526592` has the same five service owner paths under
`domains/shared/services`, but no `domains/api.py`; parity is not yet claimed.

Standalone deterministic JSON address, person, doctor, and patient use cases
live under `domains/{shared,healthcare}/use_cases`; `services` remains for
registered entity services. The former `services.*_api` import paths are
intentionally removed without shims. The move does not edit XML descriptors or DSL code.

The versioned locale bundle stays in `shared/datasets`: all four JSON use cases
use the same supported-dataset intersection and eager validation. Healthcare
use cases own the generated doctor/patient records, not a second loader.

Domain model types returned by published `BaseDomainService[T]` services are
internal boundary promises. Shared Address, City, Company, Country, and Person
are exact class entries, not whole-module grants. The pinned ArchKeel commit
includes the inherited-generic proof from [#204](https://github.com/rapiddweller/archkeel/issues/204).

### S3G17 Model constraint extension boundary

The model registry reads the canonical `Constraint` and `element_constraints`
projection, and coordinates extension constraint registration atomically with
element structure. The constraints registry exposes per-tag mutation operations
for this internal SPI; atomicity remains owned by the model registry. No
`dsl.api` re-export is added.

### S3G18 Runtime-backed reference adapter

Reference and capability rendering lives in `authoring/adapters/reference.py`
because it combines live Runtime capabilities with DSL and domain facts. The
typed intent-reference projection stays runtime-free.

1. Freeze the target definition and record baseline/tool findings separately.
2. Implement CE slices: neutral primitives and errors; DSL families; IO boundaries;
   Runtime task composition; Authoring/projection; entry points and packaging.
3. Each slice: Luna implementation and independent Terra QA, root review, targeted positive
   and negative cases, unchanged-descriptor oracle, Ruff and full-package MyPy.
   Consult Astra for unresolved technical judgment; Alex decides product conflicts.
   Check shared behavior against the frozen EE implementation before changing CE
   semantics. CE output preservation alone does not establish EE semantic alignment.
4. Final CE gate: every target path reached, no unowned modules, no forbidden/private
   crossings, no executable import cycles, zero violations and independently
   assessed remaining UNKNOWNs. Use the agreed ordinary unit, integration,
   functional and available-service suites; record skipped or unavailable vendor
   cases explicitly. This bounded acceptance does not prove every descriptor/backend.
   Preserve seeded values within CE with identical initial resources/targets;
   unseeded runs retain outcome, counts/declared ranges and structure.
5. Apply the same physical map to EE with its existing, stronger tests intact.
   Keep EE-only policies/connectors/native implementation below their owners.
   CE and EE need not produce the same seeded values.
6. Report structure, behavior and delivery separately. Full EE leaf review and
   cross-edition descriptor execution are not implied by this CE definition.

The 2026-10-18 migration decision adopts transaction-scoped DM JSON and Build in CE.
The frozen EE implementation supplies shared semantics; CE registry vocabulary and
execution remain authoritative. Unsupported EE capabilities are not advertised.

The Python composition boundary publishes exactly the five existing Authoring Port
protocols at `authoring.ports`; the public application constructor accepts them.
Internal bounded capture request/evidence DTOs are not published. Exporter Core
publishes its existing `ExporterError` to the sibling Lifecycle transport normalizer;
the exception remains internal to IO. These declarations add no dependency edge or
boundary-rule exclusion.

### Adoption error and evidence corrections — 2026-10-18

IO source routing owns a scoped count of actual read requests, exposed by
`io.api.SourceAccessCapture`; Authoring projects only source kind and count.
Errors owns passive `NormalizedDbError` facts; IO alone interprets driver codes.
The existing DSL time-series owner reports the invalid attribute through
`TimeSeriesConfigError`; acceptance projects it without parsing values again.
Unicode XML strings are already decoded; byte/file input retains XML encoding.
Replay compares complete passive values with their types. Public known-user
failures retain portable guidance while native causes remain available in Python.
These corrections add no component, dependency permission or measurement waiver.

BSON capture identity uses the closed passive `CapturedObjectId` in Authoring Domain;
only the child adapter imports BSON. Samples project canonical text; smoke export
restores native BSON; complete replay retains the type. The exact
`capture.validate_capture_values` operation may inspect `__dict__` solely to reject
forged missing or extra fields before constructor revalidation. Adjacent operations
remain forbidden; no generic serializer or raw BSON unpickling is allowed.
