# Final results
Measured again on 1 January 2027, unless a date or note says otherwise. Each figure has the file where it can be checked.

## Data
| Result | Value | Where |
|---|---:|---|
| Lines read, each with one status | 1,067,371 of 1,067,371 | `artifacts/data-quality/summary.md` |
| Data quality checks | 15 of 15 | the same |
| Warehouse | 4 dimensions, 2 fact tables, 7 marts | [Warehouse](WAREHOUSE_SCHEMA.md) |
| dbt | No errors or warnings; 64 data tests | `python -m analytics.warehouse build` |
| Values equal to a separate calculation | 27,543 of 27,543 | `artifacts/reconciliation/summary.json` |
| Net sales | £18,981,298.10 | `artifacts/bi/reference.csv` |
| Figures in Excel equal to the database | 14 of 14 | “Checks” in `artifacts/excel/retail_report_final.xlsx` |
| Figures in Tableau equal to the database | 14 of 14 | “Checks” in the workbook, [guide](BI_GUIDE.md#the-workbook) |

## Analysis
| Result | Value | Where |
|---|---:|---|
| Forecast error, same week last year | £41,866 (14.6% of sales) | `artifacts/forecast/summary.json` |
| Forecast error, last week | £64,916. The chosen method is 36% better | the same |
| Test | 12 weeks, 36 overlapping forecasts, one autumn | the same |
| Two queries with indexes | 14 and 21 times faster; a third gained nothing. Not measured again, because the warehouse is the same | `artifacts/sql/benchmark.md` |

## AI assistant
The 53 questions were asked on 1 January 2027. They were not asked again after the last changes, because the assistant's code, prompt and data stayed the same.

| Result | Value |
|---|---:|
| Questions with an answer | 37 of 41 right |
| Questions that must not be answered | 12 of 12 not answered: 2 refused, 10 asked back |
| The same 31 questions: several steps, one query | 28 and 20 right |

The developers wrote the questions, so this says little about other users. [All results](RESULTS.md)

## Tests
| Test | Result |
|---|---:|
| App, Python 3.11.3 and 3.12.11 | 451 of 451 on both |
| Analysis, with PostgreSQL | 75 of 75 |
| Reference cases | 8 of 8 |
| Page in Chrome 159 | 62 of 62 |
| Dashboard in Chrome 159 | 29 of 29 |
| Whole pipeline from the raw workbook | No errors, 136 seconds. The same results as before, except the time of creation in `retail_report.xlsx` |

**Not run:** the tests on GitHub, Linux and Python 3.13.

## Known limits
- Historical data of one shop, 1 December 2009 to 9 December 2011. No costs, so nothing about profit.
- 13% of gross sales have no customer ID.
- A cancelled order of £38,970 was booked under another code and is still contained in net sales.
- “New customer” means the first purchase in the data. Older purchases are not known.
- A sales invoice is an invoice with products. The data does not say whether it was delivered.
- The assistant uses gross sales before returns, so its totals differ from this report.
