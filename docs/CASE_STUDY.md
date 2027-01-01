# Case study: what two years of sales really show
An analysis of 1,067,371 sales lines of a UK online retailer, from December 2009 to December 2011. The data is public and historical, and the recommendations are for a hypothetical retailer.

**In short:** sales grew by 1.8%, but known customers spent less than the year before. A few customers and a few cancelled orders move the figures so much that simple totals and rankings mislead.

Sales are product sales after returns and cancellations, in pounds, unless noted. The two years compared are December 2009 to November 2010 and December 2010 to November 2011.

## 1. The growth does not come from known customers
Net sales rose from £9,188,589 to £9,351,342, or 1.8%. There were 4.0% fewer orders, and the average order was 6.6% larger.

![Change in net sales by customer group](../artifacts/analysis/1-growth-by-customer-group.png)

- New customers added £1,407,779. “New” means that the data has no earlier purchase. Customers who stopped buying took away £1,027,055, and those who stayed spent £559,852 less.
- Together, known customers spent £177,724 less. All of the growth comes from sales without a customer ID, which rose by £340,477. Their share of gross sales went from 11.3% to 14.6%.

**What to do:** find out why more sales have no customer ID. If customers were only recorded differently, the retailer cannot tell whether it is growing. Then look at why customers who stayed spent less.

Evidence: [notebook 1](../analytics/notebooks/01_sales.ipynb), query [01](../analytics/sql/01_monthly_growth.sql)

## 2. Growth abroad often means one customer
Australia grew by £107,630, more than any other country. One customer made 90% of its sales in the second year. In the Netherlands it was 98%.

**What to do:** treat these as single accounts to look after, not as growing markets to advertise in.

Evidence: [notebook 1](../analytics/notebooks/01_sales.ipynb), query [07](../analytics/sql/07_growth_by_country.sql)

## 3. A quarter of the customers brings in most of the sales
![Share of customers and sales by segment](../artifacts/analysis/2-segments.png)

- 24% of the known customers buy often and bought recently. They bring in 69% of the net sales of known customers.
- 289 customers used to buy often, but the typical one has not ordered for 323 days. They had spent £920,520.
- 28% ordered only once. Of the new customers, 21% bought again in the month after their first purchase, and 18% bought in the twelfth month after it.

**What to do:** contact the 289 lapsing customers first. They are few, and have already shown that they buy.

Evidence: [notebook 2](../analytics/notebooks/02_customers.ipynb), queries [09](../analytics/sql/09_customer_concentration.sql), [10](../analytics/sql/10_cohort_retention.sql) and [11](../analytics/sql/11_customer_segments.sql)

## 4. Customers abroad place larger orders
![Order value at home and abroad](../artifacts/analysis/2-order-value.png)

The typical customer abroad spends £393 per order, against £271 in the United Kingdom. The difference is between £89 and £162 with 95% confidence. A random customer abroad has a higher order value than a random one at home in 66% of cases.

Each customer counts once, because orders of the same customer are not independent. The result also holds for customers with two or more orders. It does not show a cause: shipping costs or the kind of customer could explain it.

**What to do:** check whether shipping costs lead customers abroad to order more at once, before changing prices or minimum orders.

Evidence: [notebook 2](../analytics/notebooks/02_customers.ipynb), query [14](../analytics/sql/14_order_value_by_country.sql)

## 5. Two cancelled orders distort returns and rankings
![Bestsellers before and after returns](../artifacts/analysis/3-bestsellers.png)

- Returns and cancellations are £719,656, or 3.7% of gross sales. Two orders, both cancelled within 16 minutes, make up 34% of that.
- By units sold, a paper craft ranks 6th and a storage jar 8th. After returns, 0 and 3,539 units remain.
- In January 2011, returns look like 13.6% of gross sales. Without one of the two orders it is 2.4%.

**What to do:** rank products after returns. Record cancelled orders separately from returned goods, and ask for a confirmation when an order is unusually large.

Evidence: [notebook 3](../analytics/notebooks/03_returns.ipynb), queries [05](../analytics/sql/05_misleading_top_sellers.sql) and [13](../analytics/sql/13_matching_returns.sql)

## 6. Last year's week is a good forecast
![Forecast and actual weekly sales](../artifacts/analysis/4-forecast.png)

Six methods predicted weekly gross sales four weeks ahead. The last 12 weeks were kept apart until the end.

- The best method on the earlier weeks was the simplest with a season: the same week of last year. In the test it was wrong by £41,866 per week on average, or 14.6% of sales.
- That is 36% less than repeating the last known week, which was wrong by £64,916.
- A regression reached £40,828. The difference is too small to prefer it.
- A range that should contain 80% of the weeks contained 72%, so planning needs more margin.

**What to do:** plan the autumn with last year's weeks and a margin, and look first at weeks with unusual orders, because they are repeated in the forecast.

Evidence: [notebook 4](../analytics/notebooks/04_forecast.ipynb), [all errors](../artifacts/forecast/summary.json)

## Limits
- **Old data of one company.** It says nothing about retail today.
- **No costs or margins,** so higher sales do not mean higher profit.
- **13% of gross sales have no customer ID** and are missing in parts 3 and 4.
- **“New” means new in this data.** Some customers may have bought before December 2009.
- **Returns do not name the original order.** Some cancellations are booked under other codes: one of £38,970 is still contained in net sales.
- **Two years are too few** to prove a season, and none of the comparisons is an experiment. The forecast was tested on a single autumn.

## How it was checked
The key totals equal a separate calculation ([results](../artifacts/reconciliation/summary.json)). The notebooks run from the beginning and stop if their totals differ from the warehouse. A test compares the figures on this page with the notebooks.

Data: Online Retail II by Daqing Chen, UCI Machine Learning Repository, https://doi.org/10.24432/C5CG6D, CC BY 4.0.
