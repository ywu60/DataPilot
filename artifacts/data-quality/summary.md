# Data quality summary
Written by `python -m analytics.ingestion`. Do not edit by hand.

Source: Online Retail II by Daqing Chen, UCI Machine Learning Repository, https://doi.org/10.24432/C5CG6D, CC BY 4.0.  
SHA-256: `572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb`  
Period: 2009-12-01 07:45:00 to 2011-12-09 12:50:00. The last month is not complete

“Value” is quantity × price, with its sign. It is not revenue.

## Where every line went
All 1,067,371 lines of the workbook have exactly one status. 1,044,848 remain after removing the days that both sheets contain.

| Status | Lines | Value (£) | Meaning |
|---|---:|---:|---|
| overlap_copy | 22,523 | 377,488.45 | The same line is also in the second sheet, which covers these days again |
| accounting_adjustment | 6 | -147,614.08 | Invoice number starts with A: bad debt, not a sale |
| cancellation | 19,165 | -1,465,303.66 | Invoice number starts with C: a return or a cancelled order |
| stock_adjustment | 3,393 | 0.00 | Price zero and negative quantity: damaged, lost or found stock |
| zero_price | 2,631 | 0.00 | Price zero and positive quantity: nothing was charged |
| sale | 1,019,653 | 20,522,679.86 | Positive quantity and positive price on a normal invoice |
| unclassified | 0 | 0.00 | None of the above. Must be empty |
| **Total** | **1,067,371** | **19,287,250.57** | |

## Products and charges
Without the repeated days. `analytics/stock_codes.csv` lists the charges.

| Status / type | Lines | Value (£) |
|---|---:|---:|
| accounting_adjustment / charge | 6 | -147,614.08 |
| cancellation / charge | 1,191 | -745,610.72 |
| cancellation / merchandise | 17,973 | -719,656.34 |
| cancellation / uncertain | 1 | -36.60 |
| sale / charge | 4,565 | 821,725.40 |
| sale / merchandise | 1,015,071 | 19,700,954.44 |
| sale / uncertain | 17 | 0.02 |
| stock_adjustment / charge | 2 | 0.00 |
| stock_adjustment / merchandise | 3,391 | 0.00 |
| zero_price / charge | 49 | 0.00 |
| zero_price / merchandise | 2,581 | 0.00 |
| zero_price / uncertain | 1 | 0.00 |

## Flags
A line can have several. Without the repeated days.

| Flag | Lines | Value (£) | Meaning |
|---|---:|---:|---|
| missing_customer | 235,287 | 2,566,093.08 | No customer ID |
| missing_description | 4,275 | 0.00 | No description |
| repeated_line | 11,812 | 54,228.42 | Another line of the same invoice is completely equal. Kept: the source does not say it is an error |
| extreme_quantity | 537 | 306,627.34 | 1,000 units or more, in either direction |
| unspecified_country | 817 | 10,979.07 | Country is “Unspecified” or “European Community” |
| untidy_stock_code | 3,346 | 53,965.52 | Stock code has spaces or small letters |
| sub_penny_price | 18 | 0.02 | Price has a fraction of a penny |
| positive_cancellation | 1 | 373.57 | Cancellation with a positive quantity |

## Checks

| Check | Broken | Result |
|---|---:|---|
| The sheets have the expected number of rows | 0 | passed |
| Each sheet and row number occurs once | 0 | passed |
| No row number is skipped | 0 | passed |
| Every line has a known status | 0 | passed |
| Every line in the repeated days has an equal partner | 0 | passed |
| No partner is used twice | 0 | passed |
| The second sheet starts after the remaining first one ends | 0 | passed |
| Invoice numbers have six digits, with A or C at most | 0 | passed |
| Customer IDs have five digits or are missing | 0 | passed |
| Each invoice has one customer and one country | 0 | passed |
| No invoice is in both sheets | 0 | passed |
| All lines of an invoice are within an hour | 0 | passed |
| Sales have a positive quantity and price | 0 | passed |
| Cancellations have a positive price | 0 | passed |
| Negative prices occur only in accounting adjustments | 0 | passed |
