# S74 seeded e-commerce catalogue and order lines

Four catalogue products and two order lines per product are drawn from the shipped `Product` and `Order` domain
generators. All names and data are synthetic.

## Run the tests

```bash
pytest tests_ce/scenarios -q -k s74
datamimic authoring build tests_ce/scenarios/s74_ecommerce_domain
```

## Process

```text
model/10_catalogue.xml (Product generator) ──> products ──> orders (Order generator, two per product) ──> Build
```

| Step | File | Purpose |
|---|---|---|
| 10 catalogue | `model/10_catalogue.xml` | Generate the products and their two order lines each. |

## Files

| File | Owner of |
|---|---|
| `model/10_catalogue.xml` | The product key and price, the local line number and the order amount rule. |
| `acceptance/build.json` | Roles, counts, generator value sets and the fee arithmetic. |

## Rules

| Rule | Decided in | Checked by Build |
|---|---|---|
| B1 four products with stable keys | `Product` generator in step 10 | `exact_count`, `unique` and identifier roles |
| B2 two lines per product with a real parent key | nested generate in step 10 | `per_parent_count` and `foreign_key` on `orders.product_id` |
| B3 globally unique line ids | `parent.sku + '-' + str(this.line_no)` | `unique` on `orders.order_id` |
| B4 generator values stay in their shipped domains | `Order` generator in step 10 | `allowed_values` on status and payment method |
| B5 line total is price times quantity plus a 500-cent fee | step 10 | `row_condition` on `line_cents` and a second condition that the fee is positive |

## Negatives

| Negative | What breaks |
|---|---|
| `order_has_no_real_product` | The line no longer copies the parent product id. |
| `fee_arithmetic_wrong` | The line total uses a 900-cent fee. |
| `one_order_instead_of_two` | One line per product instead of two. |
| `quantity_outside_the_closed_set` | Quantity 9 is drawn. |
| `status_outside_the_shipped_domain` | The status is not one of the shipped US order statuses. |
| `duplicate_line_id` | All lines of a product share one order id. |
| `unseeded_model_does_not_replay` | The model is unseeded, so the replay cannot match. |

## Known limits

- The status and payment-method value sets are the shipped US domain data; a change to those shipped files would
  require an update to the expectation.
- The generated price is cast to whole cents; the scenario checks the cast value, not the generator's float.
