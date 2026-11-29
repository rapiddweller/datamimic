# S70 weighted setup and lookups across steps

This project prepares three sites, looks up a rate for each, and gives each site three assignments with a weighted
shift and crew member. Every rule is checked in Build from the stored rows and the lookup files. All names and data
are synthetic.

## Run the tests

```bash
pytest tests_ce/scenarios -q -k s70
datamimic authoring build tests_ce/scenarios/s70_weighted_lookup_steps
```

The tests live in `tests_ce/scenarios/test_scenarios.py`. They Build, run and replay the project, and Build each negative.

## Process

```text
data/entity/*, data/weighting/*, data/fixtures/* ─> 10 prepare ─> 20 assign ─> 90 validate ─> Build
                  site master, weights, budget           typed sites     visits, assignments      checks
```

| Step | File | Purpose |
|---|---|---|
| 10 prepare | `model/10_prepare.xml` | Type the site master and draw a region and a band from two weighted files. |
| 20 assign | `model/20_assign.xml` | Look up the rate, draw a shift and crew member, and make three assignments per site. |
| 90 validate | `delivery/90_validate.xml` | Read the lookups again, measure each rate and fee, and declare the site budgets. |

## Files

| File | Owner of |
|---|---|
| `data/entity/sites.ent.csv` | The site ids and districts. |
| `data/weighting/regions.wgt.csv`, `bands.wgt.ent.csv` | The region draw and the band plus allowance draw in step 10. |
| `data/entity/rates.ent.csv` | The rate of each district and band. Step 20 reads it as a list; step 90 reads it again. |
| `data/weighting/shifts.wgt.csv`, `crew.wgt.ent.csv` | The shift draw and the crew draw with skill and bonus in step 20. |
| `data/fixtures/site_budget.ent.csv` | The maximum fee total of each site. |
| `acceptance/build.json` | The roles, counts, weights' allowed values, lookups and budget check. |

## Rules

| Rule | Decided in | Checked by Build |
|---|---|---|
| W1 a site has a district, a weighted region and a weighted band with a positive allowance | step 10 | `allowed_values` on `region` and `band`, `allowance_positive` on `site_checks` |
| W2 the rate comes from the district and band lookup | step 20 | `rate_lookup_ok` recomputes the rate from the file |
| W3 each site gets three assignments with a locally unique id and its real site id | step 20 | `per_parent_count`, `unique`, foreign keys and exact counts |
| W4 the shift and the crew member come from weighted files; a zero-weight value is not drawn | step 20 | `allowed_values` on `shift` and `skill` |
| W5 a fee is the looked-up rate plus the crew bonus | step 20 | `fee_matches` on `assignment_checks`, computed from stored fields |
| W6 the fees of a site stay within its budget | `site_budget.ent.csv` | `group_sum` of `assignments` by `site_id`, compared with `budget` using `at_most` |

The draw weights are not checked as numbers: Build sees the values that were drawn, not the weights behind them.
The zero-weight negative changes a weight so the forbidden value can appear; the rejection then names the rule it
breaks.

## Negatives

Each negative is one text patch in `scenario.json`. Build rejects the variant with a named diagnostic.

| Negative | What breaks |
|---|---|
| `zero_weight_region_is_drawn` | `island` gets weight 500 and appears in the region values. |
| `closed_band_drawn_without_a_rate` | `closed` gets weight 500; no rate exists for that band, so the lookup stops. |
| `zero_weight_shift_is_drawn` | `closed` gets weight 500 and appears in the shift values. |
| `rate_not_taken_from_the_lookup` | Step 20 adds a cent to the looked-up rate; step 90 recomputes it and fails. |
| `fee_off_by_one_cent` | A fee no longer equals rate plus bonus. |
| `budget_below_the_site_total` | Site 1's budget drops below the sum of its assignments. |
| `two_assignments_instead_of_three` | One assignment per site is missing. |
| `duplicate_assignment_id` | All assignments of a site share one id. |

## Known limits

- A `group_sum` with `at_most` checks the stored fees against a budget file. It does not prove how the budget was set.
- The crew file owns `skill` and `bonus`; there is no second copy of those facts.
- The budget of site 3 is higher because the seed draws its priority rate. The budgets are caller-owned inputs.
- Each product that is written to the memstore has a readback with a role pair. No CSV is exported.
