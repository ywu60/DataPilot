-- Question: How much do returns and cancellations take away from gross sales in each quarter?
-- Techniques: Conditional aggregation (FILTER), GROUPING SETS for the total
select
    case when grouping(d.year) = 1 then 'All' else d.year || '-Q' || d.quarter end as quarter,
    case when bool_and(d.is_complete_month) then 'yes' else 'no' end as complete,
    round(sum(s.gross_sales)) as gross_sales,
    round(sum(s.returns)) as returns,
    round(sum(s.net_sales)) as net_sales,
    round(-100 * sum(s.returns) / nullif(sum(s.gross_sales), 0), 2) as return_value_pct
from mart.mart_sales_daily s
join mart.dim_date d using (date_day)
group by grouping sets ((d.year, d.quarter), ())
order by grouping(d.year), d.year, d.quarter;
