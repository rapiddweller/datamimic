# Generator lifetime and seeded runs

DATAMIMIC CE caches generator instances in the root context of a run.
Fields with distinct qualified keys have separate instances. Repeated pages
can reuse the same instance and continue its sequence.

## Custom literal generators

Import `BaseLiteralGenerator` from `datamimic_ce.domains.api`. This is the
forward contract. The 4.3 example imported it from
`datamimic_ce.domains.domain_core.base_literal_generator`; that path still
works in CE 5.0.

```python
from random import Random

from datamimic_ce.domains.api import BaseLiteralGenerator


class TicketGenerator(BaseLiteralGenerator):
    def __init__(self, prefix: str = "T", *, rng: Random | None = None) -> None:
        super().__init__(rng=rng)
        self.prefix = prefix

    def generate(self) -> str:
        return f"{self.prefix}{self.rng.randrange(100_000):05d}"
```

With `<setup rngSeed="71">`, Runtime supplies a reproducible random stream
when the constructor accepts `rng`. This applies to both
`generator="TicketGenerator"` and `generator="TicketGenerator(prefix='R')"`.
A script that used to create its own unseeded stream can now produce different
values. Check saved examples that depend on the old sequence.

`BaseLiteralGenerator` sets `cache_in_root = True` by default. Set
`cache_in_root = False` on a subclass to skip root registration.
Each construction request then gets a fresh instance. A task can still
hold that instance across rows.

## Composite domain generators

Call `super().__init__(rng=rng)` in a `BaseDomainGenerator` subclass.
Use `self.rng` for local draws. Pass `rng=self._derive_rng()` to each
child generator at construction. Each child receives its own reproducible
stream in a seeded run and `None` in an unseeded run.

Keep dataset reads in generators. Models use the values that the generators
supply. Use the existing dataset loaders for packaged data. Services can
use `compute_supported_datasets` to list the datasets they support.

## Global increment counters

`GlobalIncrementGenerator` emits a monotonic sequence starting at 1 for each
qualified generator field in one root setup context. Pages and repeated nested
parents continue that field's counter. Distinct qualified fields have separate
counters, so their values can overlap; a new run starts fresh. Included setup
files share the counter of the run that includes them. For example, including
the same two-row descriptor twice emits `1, 2, 3, 4` for the same qualified
field.

CE executes a generate containing this generator in one process, including when
it appears in nested generates, conditions, nested keys or XML attributes. This
overrides a multiprocessing worker request before workers start.
The process-local registry cannot reserve safe disjoint ranges for arbitrary
nested row counts. Explicitly referenced named global-increment instances in
the setup registry use the same serial policy. An unrelated or unused generator
alias does not force serial execution. Ordinary `IncrementGenerator` keeps its
existing page ranges and worker behavior. Seeded runs still replay identically.

## Named state-machine aliases

A direct `generator="life"` reference to `<state-machine id="life">` creates
an independent walk for that qualified field. Rows and rebuilt pages continue
that field's walk. To deliberately share one walk, declare an explicit alias:

```xml
<state-machine id="life" start="open">
    <transition from="open" to="closed"/>
</state-machine>
<generator name="shared_life" generator="life"/>
```

Every key or variable using `generator="shared_life"` draws the next state from
that same instance within its execution context, in execution order. In one
process, the instance survives page rebuilds, nested parents and later generate
statements in the same setup context. Alias chains reference the same instance.
Unseeded multiprocessing copies the instance into independent worker contexts:
each worker continues its own walk across its pages, and the combined output has
no shared walk or state order across worker boundaries. Seeded runs execute
serially; `rngSeed` seeds the walk at declaration and repeating the descriptor
and seed replays it.

Direct machine references keep their independent field walks and do not advance
the alias. Cached scalar constructor aliases use the same explicit instance
lookup; ordinary constructor fields keep separate qualified cache entries. A
class that opts out of root caching still opts out; this change does not register
otherwise uncached constructor results.

Declarations execute in document order, so a machine must precede its alias and
an alias must precede its use. Unknown names and forward references fail at use.
Existing registration precedence remains: a generator declaration keeps an
already registered name; a later state-machine declaration replaces that name
with its definition. Existing qualified field caches retain their instances.
Built-in names reserved by the parser remain invalid declaration names. Use
distinct names for machines and aliases to avoid relying on these collision rules.
