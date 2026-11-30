# S75 pseudonymize two exports with one mapping

A customer export and an order export are read again. One stable mapping replaces the PII columns and the customer
join key, so the two pseudonymized exports still join. All names and data are synthetic.

## Run the tests

```bash
pytest tests_ce/scenarios -q -k s75
datamimic authoring build tests_ce/scenarios/s75_pseudonymize_exports
```

## Process

```text
customers.ent.csv ──> 10 identity (memstore) ──┬──> 20 safe customers ──> Build
                                              └──> 30 safe orders ─────> Build
order_plan.ent.csv ───────────────────────────────> 40 expected counts ──> Build
```

| Step | File | Purpose |
|---|---|---|
| 10 identity | `model/10_identity.xml` | Make one seeded pseudonym and masked Person values per source id. |
| 20 customers | `model/20_customers.xml` | Replace the customer PII columns from the mapping. |
| 30 orders | `model/30_orders.xml` | Replace the order's customer id with the same pseudonym. |
| 40 check | `model/40_check.xml` | Read the plan that states two orders per pseudonym. |

## Files

| File | Owner of |
|---|---|
| `data/entity/customers.ent.csv` | The source customer rows and their PII. |
| `data/entity/orders.ent.csv` | The source order rows and the raw customer id. |
| `data/fixtures/order_plan.ent.csv` | The expected order count per pseudonym. |
| `acceptance/build.json` | Roles, counts, absent fields, masked values and the group count. |

## Rules

| Rule | Decided in | Checked by Build |
|---|---|---|
| B1 one mapping per source id | step 10 | `exact_count`, `unique` and identifier roles |
| B2 customer PII is replaced | step 20 | `field_absent`, `row_condition` and the foreign key to the mapping |
| B3 orders carry the mapped pseudonym | step 30 | foreign key to the pseudonymized customers |
| B4 two orders per pseudonym | `order_plan.ent.csv` | `group_count` of safe orders against the plan |
| B5 the seed reproduces every masked value | `<setup rngSeed="75">` | deterministic replay of all 20 rows |

## Negatives

| Negative | What breaks |
|---|---|
| `raw_email_kept` | The source email is kept instead of the masked one. |
| `order_pseudonym_not_in_the_mapping` | An order points to a pseudonym that no customer has. |
| `plan_count_wrong` | The plan expects one order instead of two for one pseudonym. |
| `one_customer_row_less` | A source customer is missing, so an order has no mapping row; I832 reports the failed lookup. |
| `duplicate_source_id` | A duplicated source id makes the mapping lookup ambiguous; I832 reports the failed lookup. |
| `unseeded_model_does_not_replay` | The model is unseeded, so the replay cannot match. |
| `pseudonymized_customers_not_exported` | Captured customer rows have no file target. |

## Known limits

- The lookup uses a comprehension over the stored mapping rows and fails with I832 if a source id has no match.
  That is the intended negative for a missing or duplicated source row; it is not a Build-level count diagnostic.
- The plan pins the pseudonym ids to seed 75, so a change of seed requires a new plan.
