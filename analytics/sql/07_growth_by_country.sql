-- Question: Which countries explain the change in net sales between the two full years?
-- Techniques: CTE with parameters, conditional aggregation, contribution to the total change
with years as (
    select date '2009-12-01' as first_start, date '2010-12-01' as second_start, date '2011-12-01' as end_before
),
sales as (
    select
        s.country,
        coalesce(sum(s.net_sales) filter (where s.date_day < y.second_start), 0) as first_year,
        coalesce(sum(s.net_sales) filter (where s.date_day >= y.second_start), 0) as second_year
    from mart.mart_sales_daily s
    cross join years y
    where s.date_day >= y.first_start and s.date_day < y.end_before
    group by s.country
)
select
    country,
    round(first_year) as dec_2009_to_nov_2010,
    round(second_year) as dec_2010_to_nov_2011,
    round(second_year - first_year) as change,
    round(100 * (second_year / nullif(first_year, 0) - 1), 1) as change_pct,
    -- Percentage points that this country adds to the growth of the whole company.
    round(100 * (second_year - first_year) / sum(first_year) over (), 2) as points_of_total_growth
from sales
order by abs(second_year - first_year) desc
limit 12;
