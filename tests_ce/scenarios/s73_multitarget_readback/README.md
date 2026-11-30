# S73 multi-target delivery and table readback

One seeded claims batch is exported to CSV and JSON and written to a SQLite table. A later step reads the table back.
All names and data are synthetic.

## Run the tests

```bash
pytest tests_ce/scenarios -q -k s73
datamimic authoring build tests_ce/scenarios/s73_multitarget_readback
```

## Process

```text
model/10_batch.xml ──> CSV + JSON + empty SQLite table ──> delivery/90_readback.xml ──> Build
                       (one product, upserted)              (the delivered table)
```

| Step | File | Purpose |
|---|---|---|
| 10 batch | `model/10_batch.xml` | Create the empty SQLite table, then generate twelve claims and write them to both file targets and the sink. |
| 90 readback | `delivery/90_readback.xml` | Read the claims table back and assert the amount formula and day on every row. |

## Files

| File | Owner of |
|---|---|
| `model/10_batch.xml` | The claim id, member, service code, amount, day and the empty sink. |
| `delivery/90_readback.xml` | The table readback and the run-time check of the delivered rows. |
| `db/s73_claims.sqlite` | Created by each normal run; there is no checked-in database with pre-filled rows. |
| `acceptance/build.json` | Roles, counts, the declared sink and the amount/service rules on both products. |

## Rules

| Rule | Decided in | Checked by Build |
|---|---|---|
| B1 twelve claim ids | `IncrementGenerator` in step 10 | `exact_count`, `unique` and the identifier role |
| B2 amount and service code | step 10 | `range`, `allowed_values` and `row_condition` |
| B3 the sink holds the batch | `createTable="true"` and `target="CSV,JSON,claims.upsert"` in step 10 | `exact_count` on the declared database sink |
| B4 the table agrees with the generated batch | step 90 | foreign-key role, counts, value rules and a run-time `<assert>` |

## Negatives

| Negative | What breaks |
|---|---|
| `wrong_amount_formula` | The generated amount no longer matches the rule. |
| `sink_count_wrong` | The declared sink is expected to hold eleven rows. |
| `readback_amount_formula_wrong` | The readback rule asks for a day that the table does not hold. |
| `readback_count_wrong` | The readback is expected to hold eleven rows. |
| `client_renamed_without_target` | The target no longer resolves to a declared client. |
| `readback_without_a_file_target` | Captured rows have no delivery target. |
| `unseeded_model_does_not_replay` | The model is unseeded, so the replay cannot match. |
| `database_write_skipped` | The database target is removed; the empty sink makes the normal run fail at the readback. |
| `sink_table_not_created` | `createTable="false"` leaves no table for the upsert; the normal run fails with I901. |

## Known limits

- Build target-isolates the write: it creates the table in its private copy and does not prove that the run wrote the
  rows. The two normal runs start from a project with no database file, so a skipped write now fails the readback.
- The readback uses `count="12"`; Build reports an informational DM316 because the bounded lint cannot see the table
  size through the include.
