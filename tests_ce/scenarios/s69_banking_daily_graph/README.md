# S69 card activity and daily settlement

This project reads three accounts, gives each one a card with four transactions, and settles the transactions in a
three-day time series. All names and data are synthetic.

## Run the tests

```bash
pytest tests_ce/scenarios -q -k s69
datamimic authoring build tests_ce/scenarios/s69_banking_daily_graph
```

The tests live in `tests_ce/scenarios/test_scenarios.py`. They Build, run and replay the project, and Build each negative.

## Process

```text
data/entity/accounts.ent.csv ──> 10 accounts ──> 20 activity ──> 30 settle ──> 90 validate ──> Build
data/weighting/categories.wgt.csv       cards, txns       time series      checks
data/entity/settlement_plan.ent.csv ──────────────────────────> plan rows
```

| Step | File | Purpose |
|---|---|---|
| 10 accounts | `model/10_accounts.xml` | Read the account master and give each column its type. |
| 20 activity | `model/20_activity.xml` | Make one card per account and four transactions per card. |
| 30 settle | `model/30_settle.xml` | Make three daily settlement streams and read the plan and the stored transactions. |
| 90 validate | `delivery/90_validate.xml` | Measure the graph and the daily totals again from the stored rows. |

## Files

| File | Owner of |
|---|---|
| `data/entity/accounts.ent.csv` | The accounts: status, opening day and currency. |
| `data/weighting/categories.wgt.csv` | The category mix. `CASH` has weight zero and is never drawn. |
| `data/entity/settlement_plan.ent.csv` | The expected cent total for each account and day. Step 30 reads one row per tick. |
| `model/20_activity.xml` | The card key, the transaction key, the posting day and the `account_day` grouping key. |
| `model/30_settle.xml` | The window (`2026-04-01` inclusive to `2026-04-04` exclusive) and the daily measures. |
| `acceptance/build.json` | The roles, counts, keys, window rules and the independent total check. |

## Rules

| Rule | Decided in | Checked by Build |
|---|---|---|
| B1 one card per account | `card_id = account_id * 10 + 1` in step 20 | `exact_count` on cards, `unique` on `cards.account_id` and a `foreign_key` on each card |
| B2 four transactions per card with real keys | step 20 | `per_parent_count` and foreign keys on `card_id` and `account_id` |
| B3 positive amounts and a weighted category | step 20 | `positive_amount` and `allowed_values` without the zero-weight `CASH` |
| B4 postings inside the window, with a matching day key | step 20 | `inside_window` and `day_matches_date` |
| B5 one settlement per account and daily tick | step 30 | `exact_count` 9, `timestamp` role, `range` on `day`, the `ts.now` literal bounds of the window |
| B6 the daily settlement equals the sum of the transactions | step 30 and the plan file | `totals_match` on `settlement_checks` and `group_sum` of `transactions` by `account_day` against the plan |
| B7 every stored row is measured again | step 90 | foreign-key roles from each check product back to its producer |

The end of the window is exclusive: the last daily tick is `2026-04-03T00:00:00`. The plan holds the totals that seed
69 produces, so a change in the transaction values, in a count or in the window is caught by `group_sum` or a count.

## Negatives

Each negative is one text patch in `scenario.json`. Build rejects the variant with a named diagnostic.

| Negative | What breaks |
|---|---|
| `one_transaction_dropped` | Three transactions instead of four; a daily total is short. |
| `plan_total_off_by_one_cent` | One plan value changes; the group sum no longer agrees. |
| `transaction_posted_after_the_window` | A transaction carries a date five days after its day key. |
| `zero_weight_category_is_drawn` | `CASH` gets a positive weight and appears in the draw. |
| `transaction_with_a_foreign_account` | A transaction holds an account id that no account has. |
| `duplicate_transaction_id` | All transactions of a card share one id. |
| `shorter_settlement_window` | The window ends one day early, so six settlements are made instead of nine. |
| `card_account_not_read_from_the_source` | A card no longer copies the account id from its memstore source row. |

## Known limits

- A card is a readback of an account from the memstore; a same-name field must copy the source field. Build refuses a
  computed account id before a foreign-key check can run.
- There is no composite uniqueness expectation for `(account, day)`; `settlement_id` and `account_day` carry both parts
  in one value.
- A weighted file proves that a zero-weight value is not drawn. It does not prove the exact weights; `allowed_values`
  checks the resulting set only.
- The plan totals are pinned to this seed, as in s47. They are caller evidence, not model configuration.
- No files are exported. The memstore products are proved by their check products.
