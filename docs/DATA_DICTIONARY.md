# Retail fixture: data dictionary
Dataset `retail-fixture`, data version 1.0.0, schema version 1.0.0. Every row is synthetic and written out in `src/datapilot/data/fixture.py`. There is no random seed: the same rows load every time.

## Run it
Needs Python 3.11 or later and nothing else: no packages, network access or credentials. From the repository root:

```sh
python3 scripts/run_fixture.py           # run the reference cases; exit 0 = all match
python3 -m unittest discover -s tests    # run the tests
```

The first command prints one line per case and writes two files to `runs/fixture/`:
- `reference_results.json`: parameters, units, expected rows, actual rows and pass/fail for each case
- `schema_manifest.json`: tables, keys, metric definition, row counts and a SHA-256 of the data

The database exists only in memory.

## Tables
| Table | Column | Type | Meaning |
|---|---|---|---|
| `customers` | `customer_id` | INTEGER | Primary key |
| `customers` | `customer_name` | TEXT | Synthetic label |
| `customers` | `region` | TEXT | Sales region; an order belongs to its customer's region |
| `products` | `product_id` | INTEGER | Primary key |
| `products` | `product_name` | TEXT | Unique name |
| `products` | `category` | TEXT | Product category |
| `orders` | `order_id` | INTEGER | Primary key |
| `orders` | `customer_id` | INTEGER | References `customers.customer_id` |
| `orders` | `order_date` | TEXT | Calendar date, `YYYY-MM-DD`; no time or timezone |
| `order_items` | `order_id` | INTEGER | References `orders.order_id`; primary key with `line_number` |
| `order_items` | `line_number` | INTEGER | Line within the order |
| `order_items` | `product_id` | INTEGER | References `products.product_id` |
| `order_items` | `quantity` | INTEGER | Units sold, greater than 0 |
| `order_items` | `unit_price_cents` | INTEGER | Price per unit at the time of sale, in USD cents |

## Metric and conventions
- **`gross_sales` = SUM(quantity × unit_price_cents)**, in whole USD cents (45000 = $450.00). Taxes, refunds, discounts and shipping are not modelled, so this is not net revenue.
- **Quarters** include their start date and exclude their end date. 2025-Q3 is 2025-07-01 up to 2025-10-01; 2025-Q4 is 2025-10-01 up to 2026-01-01. In the results, "prior" is Q3 and "current" is Q4.
- **No sales** is reported as 0. RQ-07 is the exception: it lists only region and category pairs that had sales.
- **Relative change** is in basis points (100 = 1%) of the prior quarter, rounded to the nearest whole number with halves away from zero. If the prior quarter is 0, it is null, meaning not applicable.

## Expected values worked by hand
| Order | Date | Region | Lines (quantity × cents) | Order total | Quarter |
|---|---|---|---|---:|---|
| 100 | 2025-06-30 | North | Backpack 1×4000 | 4000 | Before Q3 |
| 101 | 2025-07-01 | North | Notebook 10×500, Backpack 2×4000 | 13000 | Q3 |
| 102 | 2025-08-15 | South | Desk Chair 1×15000, Notebook 4×500 | 17000 | Q3 |
| 103 | 2025-09-30 | West | Backpack 3×4000 | 12000 | Q3 |
| 104 | 2025-09-10 | North | Notebook 6×500 | 3000 | Q3 |
| 105 | 2025-10-01 | North | Desk Chair 2×14500 | 29000 | Q4 |
| 106 | 2025-11-20 | South | Notebook 10×550 | 5500 | Q4 |
| 107 | 2025-12-31 | East | Backpack 1×4200, Notebook 2×550 | 5300 | Q4 |
| 108 | 2025-12-05 | West | Backpack 2×4200 | 8400 | Q4 |
| 109 | 2026-01-01 | West | Desk Chair 1×14500 | 14500 | After Q4 |

- **Overall:** Q3 = 13000 + 17000 + 12000 + 3000 = **45000**. Q4 = 29000 + 5500 + 5300 + 8400 = **48200**. The change is +3200, and 3200 / 45000 = 7.11% = 711 basis points.

| Region | Q3 | Q4 | Change | Basis points |
|---|---:|---:|---:|---:|
| North | 13000 + 3000 = 16000 | 29000 | +13000 | 8125 |
| East | 0 | 5300 | +5300 | null |
| Central | 0 | 0 | 0 | null |
| West | 12000 | 8400 | −3600 | −3000 |
| South | 17000 | 5500 | −11500 | −6765 |
| **Total** | **45000** | **48200** | **+3200** | 711 |

| Product | Q3 | Q4 | Change | Basis points |
|---|---:|---:|---:|---:|
| Desk Chair | 15000 | 29000 | +14000 | 9333 |
| Desk Lamp | 0 | 0 | 0 | null |
| Notebook | 5000 + 2000 + 3000 = 10000 | 5500 + 1100 = 6600 | −3400 | −3400 |
| Backpack | 8000 + 12000 = 20000 | 4200 + 8400 = 12600 | −7400 | −3700 |
| **Total** | **45000** | **48200** | **+3200** | 711 |

## Reference cases
Defined in `src/datapilot/data/reference.py`. They are evaluation ground truth, so keep their SQL and answers out of model prompts, retrieval and memory.

| ID | Question |
|---|---|
| RQ-01 | Gross sales and order count per quarter |
| RQ-02 | Gross sales by region, both quarters |
| RQ-03 | Gross sales by product, both quarters |
| RQ-04 | Overall change between quarters |
| RQ-05 | Change by region |
| RQ-06 | Change by product |
| RQ-07 | Q4 gross sales by region and category (joins all four tables) |
| RQ-08 | Gross sales in 2026-Q2, which has no orders |

## Limits
This fixture checks arithmetic, joins and date handling on 10 orders. It says nothing about model accuracy, realistic data volumes or protection against untrusted SQL.

## Online retail
Dataset `online-retail`, real data, made by `scripts/get_online_retail.py`. It has the invoices of a UK online shop for gifts, from 2009-12-01 to 2011-12-09. Many customers are wholesalers. Amounts are in pounds (GBP).

Source: Chen, D. (2012), *Online Retail II*, UCI Machine Learning Repository, https://doi.org/10.24432/C5CG6D, license [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

| Step | Lines |
|---|---:|
| In the workbook | 1,067,371 |
| Left out by the script: 1 to 9 December 2010 in the first sheet, which the second sheet has too | 22,523 |
| Left out by the script: a price of zero, which marks a correction of the stock | 6,024 |
| Left out by the import: returns, cancellations and corrections, with a quantity or price below zero | 19,169 |
| **Imported** | **1,019,655** |

- **No category** is recorded, so sales cannot be split by category. The region is the country.
- **Products** are told apart by their description. The same article with two descriptions counts as two products.
- **Not only goods:** postage, manual entries and similar charges are in the data as products, such as "DOTCOM POSTAGE".
- **Cancelled orders still count.** The product with the most units in 2011, "PAPER CRAFT , LITTLE BIRDIE" with 80,995, comes from one order that was cancelled 12 minutes later. The second, "MEDIUM CERAMIC TOP STORAGE JAR", has one order of 74,215 that was cancelled after 16 minutes. Check cancellations before you draw conclusions from such figures.
- **December 2011** ends after nine days.
