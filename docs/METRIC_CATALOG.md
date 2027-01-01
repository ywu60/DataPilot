# Metric catalog
What each figure in the warehouse means. All money is in pounds (GBP), from 1 December 2009 to 9 December 2011.

| Metric | Definition |
|---|---|
| **Gross sales** | Quantity × price of product lines on normal invoices, with a positive quantity and price. Later returns are not subtracted |
| **Returns** | Quantity × price of product lines on invoices that start with C. Negative. Includes returned goods and cancelled orders, which the data does not tell apart |
| **Net sales** | Gross sales + returns. Recorded sales, not accounting revenue and not profit |
| **Sales invoices** | Number of different invoices with at least one gross sales line |
| **Average order value** | Gross sales ÷ sales invoices |
| **Return value rate** | Returns, without the sign, ÷ gross sales of the same period. A return often belongs to a sale of an earlier period, so this is not the chance that an order is returned |
| **Active customers** | Different known customers with a sales invoice in the period. Months cannot be added up |
| **Repeat purchase rate** | Known customers with two or more sales invoices ÷ known customers with at least one |
| **Retention** | Share of the customers who first bought in a month and buy again in a later month |
| **Recency, frequency, value** | Days since the last purchase on 10 December 2011, number of sales invoices, and net sales of a known customer |

## What is not included
- **Charges:** postage, fees, vouchers, samples and bad debt, as listed in `analytics/stock_codes.csv`. They stay in the fact table.
- **Lines with a price of zero**, such as damaged or free items.
- **The repeated days** of December 2010. They are counted once.

## Read with care
- **Unknown customers:** 13.1% of gross sales have no customer ID. They count as sales but not in customer figures.
- **“First purchase” is the first one in this data.** Most customers of December 2009 probably bought before, so that group is not comparable with later ones.
- **December 2011 has only nine days** and is marked as not complete. Retention leaves it out.
- **One known overstatement:** a cancelled order of £38,970.00 was booked as “Manual” and not as a product, so gross and net sales still contain it.
- **No costs, margins or stock levels** are in the data.
- **The older DataPilot app shows gross sales only,** with charges. [Data lineage](DATA_LINEAGE.md#why-the-old-sales-figure-differs) explains the difference.
