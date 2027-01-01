-- Question: What is the trend of weekly sales without the noise of single weeks?
-- Techniques: CTE, join to a calendar, window frame (ROWS BETWEEN)
with weeks as (
    select d.week_start, coalesce(sum(s.net_sales), 0) as net_sales
    from mart.dim_date d
    left join mart.mart_sales_daily s using (date_day)
    group by d.week_start
    having count(distinct d.date_day) = 7 and bool_and(d.is_observed)  -- whole weeks only
)
select
    week_start,
    round(net_sales) as net_sales,
    case when count(*) over last_four = 4 then round(avg(net_sales) over last_four) end as average_of_four_weeks
from weeks
window last_four as (order by week_start rows between 3 preceding and current row)
order by week_start;
