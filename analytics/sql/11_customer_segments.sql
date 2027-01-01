-- Question: Which groups of customers exist, and what are they worth?
-- Techniques: Aggregates over the RFM mart, PERCENTILE_CONT for medians
select
    segment,
    count(*) as customers,
    round(100.0 * count(*) / sum(count(*)) over (), 1) as share_of_customers_pct,
    round(sum(net_sales)) as net_sales,
    round(100 * sum(net_sales) / sum(sum(net_sales)) over (), 1) as share_of_sales_pct,
    percentile_cont(0.5) within group (order by recency_days) as median_days_since_purchase,
    percentile_cont(0.5) within group (order by frequency) as median_invoices
from mart.mart_customer_rfm
group by segment
order by sum(net_sales) desc;
