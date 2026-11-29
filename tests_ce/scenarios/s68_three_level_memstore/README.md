# S68 three-level distribution network

This project makes three levels of a distribution network: three regions, two depots per region and three bins per
depot. Every level is written to the memstore and copied back by a later step. All names and data are synthetic.

## Run the tests

```bash
pytest tests_ce/scenarios -q -k s68
datamimic authoring build tests_ce/scenarios/s68_three_level_memstore
```

The tests live in `tests_ce/scenarios/test_scenarios.py`. They Build, run and replay the project, and Build each negative.

## Process

```text
model/10_structure.xml ──> memstore ──> delivery/90_readback.xml ──> Build
regions, depots, bins             region_copy, depot_copy, bin_copy
```

| Step | File | Purpose |
|---|---|---|
| 10 structure | `model/10_structure.xml` | Make the three levels in one nested pass and write each to the store. |
| 90 readback | `delivery/90_readback.xml` | Copy each stored level into a product so Build can compare the two sides. |

## Files

| File | Owner of |
|---|---|
| `datamimic.xml` | The seed and the order of the two steps. |
| `model/10_structure.xml` | The parent keys, the local sequences and the composed global ids. |
| `delivery/90_readback.xml` | One readback per level, each with `distribution="ordered"`. |
| `acceptance/build.json` | The counts, unique ids, per-parent counts, foreign keys and id arithmetic. |

## Rules

| Rule | Decided in | Checked by Build |
|---|---|---|
| N1 three regions, two depots each, three bins each | step 10 | `exact_count` on all six products and `per_parent_count` on both edges |
| N2 globally unique ids at every level | the composed key scripts | `unique` on `region_id`, `depot_id` and `bin_id` |
| N3 every child holds the real parent key | `parent.<id>` in step 10 | `foreign_key` on both edges and on all three readbacks |
| N4 the id composition is parent id x 10 + local sequence | step 10 | `row_condition` on `depots` and `bins` |
| N5 every stored row is read back exactly once | step 90 and the role pairs | the readback count and the identifier/foreign-key pair on each copy |

`IncrementGenerator` restarts per parent, so `local_no` is only local. Build reports DM315 as information; composing
the parent id with that sequence is the rule that makes the global id unique.

## Negatives

Each negative is one text patch in `scenario.json`. Build rejects the variant with a named diagnostic.

| Negative | What breaks |
|---|---|
| `depot_with_a_random_region` | A depot holds a region id that no region has. |
| `bin_with_a_random_depot` | A bin holds a depot id that no depot has. |
| `one_depot_instead_of_two` | One region gets one depot instead of two. |
| `duplicate_bin_id` | All bins of a depot share an id. |
| `depot_id_arithmetic_wrong` | The depot id uses x 100; the condition expects x 10. |
| `bin_readback_is_a_subset` | The copy reads 17 of the 18 bins. |
| `bin_readback_without_role` | The copy has no foreign-key role to its producer. |

## Known limits

- A readback needs one product per level: Build compares a stored entity with a product, not with an implicit reader.
- There is no composite uniqueness expectation here; the global id carries the parent id in one field.
- No files are exported. A memstore product needs no file target when a readback product proves it.
