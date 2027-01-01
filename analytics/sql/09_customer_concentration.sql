-- Question: How much of the sales of known customers comes from the best tenth?
-- Techniques: NTILE, nested window over an aggregate
with tenths as (
    select customer_id, net_sales, ntile(10) over (order by net_sales desc, customer_id) as tenth
    from mart.mart_customer_rfm
)
select
    tenth as customers_from_best_to_last_tenth,
    count(*) as customers,
    round(sum(net_sales)) as net_sales,
    round(100 * sum(net_sales) / sum(sum(net_sales)) over (), 1) as share_pct,
    round(100 * sum(sum(net_sales)) over (order by tenth) / sum(sum(net_sales)) over (), 1) as running_share_pct
from tenths
group by tenth
order by tenth;
