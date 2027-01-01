# Data lineage
How the retail data gets from the original workbook into PostgreSQL, and what happens to each line. The numbers are in [the data quality summary](../artifacts/data-quality/summary.md), which the program writes.

```mermaid
flowchart LR
    A[Original workbook, 2 sheets] -->|every line, unchanged| B[Checks and status]
    B -->|all checks pass| C[(raw.invoice_line)]
    B -->|one status and flags per line| D[(staging.line_status)]
```

**Source:** Online Retail II by Daqing Chen, UCI Machine Learning Repository, https://doi.org/10.24432/C5CG6D, CC BY 4.0. Sales of a UK online retailer from 1 December 2009 to 9 December 2011, in pounds.

## Run it
You need Python 3.12, [uv](https://docs.astral.sh/uv/) and Docker with Compose. In the project folder:

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r analytics/requirements.lock
infra/setup.sh                                      # starts PostgreSQL, only for this computer
.venv/bin/python -m analytics.ingestion --load      # about a minute
```

- The workbook must be in `.cache/online-retail/`. `scripts/get_online_retail.py` downloads it once.
- Without `--load`, the program only checks the data and needs no database.
- Loading again replaces everything in one step. If a check or the comparison fails, the database stays as it was.

To look at the data:

```sh
docker exec -it datapilot-warehouse-1 psql -U datapilot_etl datapilot
```

## Decisions
| Question | Decision | Reason |
|---|---|---|
| 1 to 9 December 2010 are in both sheets | Mark the lines of the first sheet as `overlap_copy`, with the row of their partner | All 22,523 lines have their own equal partner in the second sheet, and no line there is without one |
| Equal lines on one invoice | Keep and flag them | The source does not say whether they are errors. They are 11,812 lines, worth £54,228.42 |
| Returns and cancellations | Keep them with their negative value | The old import left them out, which overstated sales |
| Price of zero | Keep, as `stock_adjustment` or `zero_price` | Mostly damaged, lost or free items |
| Bad debt, postage, fees, vouchers | Keep, with the item type `charge` | They are not products. `analytics/stock_codes.csv` lists them |
| No customer ID | Leave it empty | An invented customer would distort customer figures |
| Prices | Exact decimals, in thousandths of a pound | The workbook stores 2.55 as 2.5499999999999998 |
| Stock codes and descriptions | As written, flagged if untidy | Tidying belongs in the next step, where it can be tested |

## Why the old sales figure differs
DataPilot's older SQLite dataset has gross sales of £20,534,115.47. The new `sale` status has £20,522,679.86.

| Step | Lines | Value (£) |
|---|---:|---:|
| Old gross sales | 1,019,655 | 20,534,115.47 |
| One bad debt entry that was counted as a sale | −1 | −11,062.06 |
| One cancellation with a positive quantity | −1 | −373.57 |
| 18 prices that were rounded to whole pennies | 0 | +0.02 |
| **New status `sale`** | **1,019,653** | **20,522,679.86** |

This still includes £821,725.40 of charges such as postage. Products alone are £19,700,954.44.

## Known problems for the next steps
- **Cancellations do not name the original sale.** They can only be matched by guessing from customer, product and time.
- **Some cancellations use another code.** A sale of 60 picnic baskets for £38,970.00 was cancelled three minutes later as “Manual”. Product sales alone would still include it.
- **Large orders that were cancelled:** 80,995 paper crafts after 12 minutes, and 74,215 storage jars after 16 minutes.
- **No customer ID:** 235,287 of the 1,044,848 lines left after removing the repeated days.
- **December 2011 ends on the 9th,** so it cannot be compared with a full month.
