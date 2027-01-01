-- Question: How did net sales change from month to month, and against the same month a year before?
-- Techniques: LAG with offsets 1 and 12, NULLIF
select
    to_char(month_start, 'YYYY-MM') as month,
    round(net_sales) as net_sales,
    round(100 * (net_sales / nullif(lag(net_sales) over by_month, 0) - 1), 1) as change_from_last_month_pct,
    round(100 * (net_sales / nullif(lag(net_sales, 12) over by_month, 0) - 1), 1) as change_from_last_year_pct
from mart.mart_sales_monthly
where is_complete_month
window by_month as (order by month_start)
order by month_start;
