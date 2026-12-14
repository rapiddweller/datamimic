# CE / EE physical alignment

Status: shared target decided by Astra under Alex's delegation; implementation target,
not evidence that either checkout currently conforms. Source snapshot: CE
`3b844b5083e5af89269ef917bc0614601d30cf61`; EE experiment
`30889502599b81e7ea8087269cb09a5f9168f094`. EE main at `dc7526592` is dirty
and excluded as a clean execution baseline. Astra additionally inspected its
committed core read-only; no EE edits are authorized by this CE migration.
The final [semantic decisions](semantic-review/astra-target-decision.md) override
earlier placements below where explicitly corrected.

## CE 5.0 scope

CE runs independently of the Enterprise Platform. The Platform uses its own
execution host. CE has no Platform configuration handoff or host acceptance
requirement. Its descriptor properties and supported Python callbacks remain
part of CE. Compare the shared DSL behavior and extension semantics explicitly.
Historical EE deployment details below apply to EE only.

## Shared paths and EE migration

Shared code moves to the same physical owner in both editions. Move by behavior,
not by current import or package boundary. The table inventories EE's current
root owners; line references are from the EE experiment snapshot.

| EE source owner | Shared target | Placement rule / evidence |
|---|---|---|
| `authoring/` | `authoring/{api.py,contracts.py,spec,domain,application,adapters,projection}` | Keep typed requests and use cases here; the current [Authoring migration](../../migrations/authoring-errors.md) supersedes the historical API/spec layout. |
| `contract_bundle/` | `authoring/adapters/` | Bundle assembly may gather Authoring and DSL projections; DSL must not import Authoring. |
| `model/` | `engine/dsl/model/` | Typed XML grammar and element facts. Descriptor value types belong to DSL; concrete connector/configuration behavior belongs to IO. DSL must not import IO. |
| `model/{generator_model,state_machine_model,transition_model}.py` | `engine/dsl/model/setup/generators/` | CE and EE share the named-generator definition family here; this is an EE target, not a claim that its files have moved. |
| `parsers/`, `statements/` | `engine/dsl/parsers/`, `engine/dsl/statements/` | Parsing composition and executable DSL meaning stay with DSL; parser-to-statement binding is not Runtime ownership. |
| `dsl_contract/` | Split by owner | `models` with DSL contracts; registry with parser composition; reflection with the runtime evaluator it reflects; projections consume supplied facts. Bundle assembly is currently in `contract_bundle/`, not `dsl_contract/bundle.py`. Do not move the package wholesale. |
| `constants/`, `contracts/` | Owning DSL, IO, or Runtime subtree | DSL vocabulary/constants/enums, properties, and XML parser/document belong to DSL; transport and source/export types to IO; run DTOs to Runtime. No replacement catch-all package. |
| `contexts/`, `lifecycle/`, `logger/`, `factory/`, `utils/process_util.py` | `engine/runtime/{contexts,lifecycle,logging.py}` | Process setup/title and invocation stay in Lifecycle (`lifecycle/entrypoint.py:14-20`, `utils/process_util.py`); keep existing factory operations at Runtime boundary. |
| `tasks/` | `engine/runtime/tasks/` | Generation orchestration/workers under `tasks/generate`; shared count expression resolution under `tasks/base`; runtime value generators and their selection under `tasks/values/construction`; source adapters under `tasks/sources`. |
| `engine/runtime/generators/sequence_table.py` | `engine/runtime/tasks/values/construction/sequence_table.py` | Keep page-stateful sequence generation beside the global increment runtime generator and its factory. |
| `data_sources/` | `engine/io/data_sources/` | Source routing, selection, paging and loading belong to IO, not task orchestration; file decoding lives in `engine/io/files/readers.py` and dispatch/windowing in `engine/io/data_sources/router.py`. |
| `exporters/`, `clients/` | `engine/io/{exporters,clients}/` | Exporters own writes; clients own connectivity (`exporters/export_registration.py:8-13`, `clients/registry.py:3-10`). Tasks use IO boundaries, never construct clients. |
| `domains/` | `domains/{domain_core,shared,finance,healthcare,insurance,ecommerce,public_sector}/` | Keep EE vertical data and generators (`domains/shared/generators/__init__.py:11-14`); move runtime-owned generator behavior to Runtime `tasks/values`. |
| `errors/` | `errors/` | Common stable codes/types/factories/formatters share paths; retain EE-only entries here. CE already has `errors/{base.py,codes.py,factory.py,formatters.py}`. |
| `cli/` | `interfaces/cli/` | Keep the installed command entry point (`cli/app.py:14-16`); do not preserve old Python import paths with wrappers. |
| `scripting/` | `engine/runtime/scripting/` | Runtime expression surface (`scripting/__init__.py:3`). |
| `utils/` | Split by actual owner | Move each utility to DSL, IO, Runtime, Domains, or Errors; do not create `engine/utils`. |
| `config.py`, `error_handling.py` | `engine/runtime/lifecycle/config.py`, Runtime policy owner | EE settings remain EE-only (`config.py:13-53`); per-run `platform_json` belongs to EE Runtime only. |
| Rust crate (`src/`) and `native.py` | EE-only Runtime implementation | Native facade imports the EE extension (`native.py:7-9`); Rust stays exclusive to EE. Do not add a CE package, switch, or placeholder for it. |

## Boundaries

Current Authoring target: `domain/acceptance_contract.py`,
`acceptance_evaluation.py` and `build_verification.py` own pure proof policy;
`domain/capture.py` owns full capture records. `application/app.py` exposes the
canonical Build/Compile/Decompile API; CE adapters connect it to CE Runtime/IO.
See the [migration](../../migrations/authoring-errors.md) for the explicit format
and protocol decision on the frozen October 18 sources.

Keep the existing operations and typed values as the public seams; moves must
not add a facade feature or synchronization framework.
Both editions place client operations under `engine/io/clients` and run state
under `engine/runtime/contexts`. This does not make their lifecycles identical:
CE currently constructs client wrappers during setup and copies them for workers;
EE registers configurations and creates clients lazily. The shared target is
process-local client ownership, including main as the serial executor, as declared
in [Amendment 199](../refactoring-study/experiment-2/amendment-199-process-local-clients.md).
CE migration requires independent behavior and process-isolation proof; EE
conformance is not established by this decision.

| Boundary | Stable operations and types | Evidence |
|---|---|---|
| Authoring | Canonical Build, Compile/Decompile, schemas, discovery and bounded raw XML through typed application DTOs | `authoring/bootstrap.py`, `application/app.py`, `domain/requests.py` |
| DSL | Parse/model operations and DSL-owned statements; neutral generator metadata belongs to Domains, serialization contract to IO | Historical CE `engine/dsl/api.py`, `engine/dsl/contracts.py`; Astra decisions D06/D18 |
| IO | Target: source loading and exporter registration through typed IO contracts, no concrete clients/exporters as Runtime's boundary. Current CE facade still leaks exporter classes | CE `engine/io/api.py` versus target.md boundary table |
| Runtime | `run`, `create_run_session`; `RunRequest`, `RunResult`, `RunSession` | CE `engine/runtime/api.py:34-49`; `engine/runtime/contracts.py:50-70` |
| Errors | Stable issue code, public error type, factory, formatter; local validation policy stays with its owner | CE `errors/`; EE `errors/` |
| Interfaces | CLI/MCP adapt typed calls and present results; Runtime and Authoring own behavior | Shared target: Lifecycle and boundaries |

## Superseded experiment proposal

The EE experiment-3 proposal is explicitly unfrozen and says no production
module moved (`target-proposal.md:1-4`; `protocol.md:3`). Its proposed root
`cli/`, `scripting/`, `config.py`, `native.py`, explicit import-compatibility
paths, and “not an exact CE mirror” (`target-proposal.md:20-46, 57-59`) are
superseded by this shared physical target and Alex's no-shim requirement.
Preserve the executable CLI command through its entry point, not the old module
path. Do not retain `constants.runtime.api` as a compatibility wrapper.

## Authoring contract decision

The October 18 adoption explicitly replaces CE's persisted `AuthoringSpecV1`
workflow. XML is the persisted executable project; DM JSON is transient agent
interchange. Expectations, roles and caller requirements live in the project's
`acceptance/build.json` (`BuildRequestV5`, ADR #356). Legacy intent models are
re-authored as projects; the installed package has no legacy compiler, import shim
or automated [migration](../../migrations/authoring-errors.md). Historical snapshots above remain source evidence.

## Acceptance evidence

Keep the two evidence tracks separate:

Before each shared-behavior change, compare against the frozen EE implementation.
Preserving CE results alone does not prove EE-led semantics. Generate policies sit
directly in `tasks/generate/policies/`; split EE's existing Generate `services/`
by responsibility instead of carrying that catch-all wrapper into the common tree.

- **CE:** freeze and rerun the full CE descriptor oracle across the migration,
  then run unit, API, factory, functional, integration, architecture, lint and
  full-package type gates. A passing structural contract is not descriptor
  behavior proof (target.md acceptance; experiment-2 protocol).
- **EE:** preserve its existing unit, contract, integration, external-service,
  Rust, lint, type, build and remote-CI gates. Run the complete descriptor
  corpus at baseline, boundary milestones and final acceptance; subsets do not
  substitute (`experiment-3/protocol.md:71-98`).
- **Cross-edition:** every executable CE descriptor is an EE candidate; record
  unsupported EE-to-CE paths with capability and descriptor evidence. Check
  seeded replay within each edition under identical initial target state, not
  equality of CE and EE random values (`experiment-3/protocol.md:71-81`).

## State-machine definition ownership

CE places the immutable `StateMachineDef` in
`domains/domain_core/contracts/generation.py`; the concrete transition generator
owns only walking and sampling. This is also the shared physical EE target, not
evidence that EE has moved. CE keeps its current Runtime generator map: a working
XML converter reads `root.generators[id].start`. Separating that map needs an
explicit scripting decision. Named-alias reuse is tracked in CE issue #279;
neither registration nor seeded values change in this ownership step.

## CE 5.0 Memstore read API

The old `get_data_by_type(entity, pagination, cyclic)` call is removed. Use
`get_data_by_type(entity)` for strict raw access: it returns the live stored
list, raises `MissingMemstoreProductError` (a `KeyError`) for an unwritten
entity, and returns `[]` for an existing empty entity. `get_all_data_by_type(entity)`
uses the same lookup, and `entityCount(entity)` uses it to count rows.
Scripts that need paging or cyclic reads should use the
DSL source path (`source="mem"`, `sourceEntity="…"`, with `pageSize` or `cyclic`) so IO
owns selection; do not pass paging policy to the raw getter. `offset` remains
file-only for Generate sources.

Both raw getters return the stored rows themselves, not copies. A script that
changes a row from `mem.get_all_data_by_type(...)` changes the store (#421).
Read through the DSL source path when a script must not change the store.

## Memstore write entity (CE and EE differ)

| Edition | Entity that a memstore write uses |
|---|---|
| CE 5.0 | `targetEntity`, else the product name (`engine.dsl.targets.resolve_memstore_entity`) |
| EE | `targetEntity`, else `type`, else the product name (`exporter_factory.py`, `entity_identity.py`) |

CE differs on purpose (#422). On a memstore source, `type` names the entity
that the step reads. When `type` also set the written entity, a step that read
one entity and wrote the store appended its rows to the entity it read. EE
needs an aligning change before the two editions agree. Until then, a project
that runs in both editions reads with `sourceEntity`, writes with the product
name or `targetEntity`, and does not put `type=` on a memstore source.

## Interfaces namespace

[Amendment 169](https://github.com/rapiddweller/datamimic/blob/384b7723d950d8b312b1080d23ffd89a5343c9b0/docs/architecture/refactoring-study/experiment-2/amendment-169-interfaces-namespace.md)
removes CE's docstring-only Interfaces marker while retaining all five adapter
owners and active CLI/MCP initializers. The shared grouping needs no placeholder;
CE setuptools namespace proof does not establish EE Maturin wheel discovery.
Parent introspection/discovery compatibility remains UNKNOWN.

## Setup/Include target clarification

2026-10-09, Astra decision. Reviewed CE `c5ffb85b` and EE `ead501a8`;
the earlier snapshots above remain historical. No EE migration is implemented.

- EE statements belong to DSL; their current Runtime grouping is migration debt.
- Existing Runtime evaluation owns SAFE_GLOBALS, request overlays and the distinct
  parse-time condition operation. DSL keeps include order, visible properties and
  stored enablement decisions. Document composition supplies the narrow operation
  to parsing, including nested parsing; no new service or globals catalogue.
- Preserve base globals, exact boolean checks, structured errors and false-condition
  handling before file reads. Ordinary context evaluation is not interchangeable:
  it can introduce request bindings and different scope/errors. Review every direct
  parser caller before wiring the operation; no fallback Runtime import or global
  callback provider in DSL.
- Preserve EE conditions, property overlays, path containment/rebinding and error
  behavior. CE's include results do not certify these EE features.

LOCAL VERIFIED: static owner/caller review. One existing CE dynamic-properties test
also passed once at original `a219163e` and current `c5ffb85b`: its complete seven
`{"r":"EU"}` rows and native parser return `{"product_count":"7","region":"EU"}`
were byte-identical. This is parser-return evidence, not complete context, XML
include, cache/error, worker, full DSL or EE acceptance. Independent QA accepted
the pair; receipts are under `/tmp/ce-resume-20261008/next-slice-159/`.
CI-ONLY VERIFICATION: this comparison was local; no EE runtime checks were run.
