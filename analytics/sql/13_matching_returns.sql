-- Question: How many return lines fit an earlier sale to the same customer, and how fast do they follow?
-- Techniques: LATERAL join to the latest fitting sale, PERCENTILE_CONT, interval arithmetic
-- A match is a guess: the data never names the original invoice. It needs the same customer and
-- product, an earlier time and at least the returned quantity. One sale can fit several returns.
with returns as (
    select line_key, customer_id, stock_code, invoiced_at, -quantity as units, -line_value as value
    from mart.fct_transaction_line
    where is_return
),
matched as (
    select r.*, s.quantity as sold_units, r.invoiced_at - s.invoiced_at as delay
    from returns r
    left join lateral (
        select f.quantity, f.invoiced_at
        from mart.fct_transaction_line f
        where f.customer_id = r.customer_id and f.stock_code = r.stock_code and f.is_gross_sale
            and f.invoiced_at <= r.invoiced_at and f.quantity >= r.units and r.customer_id <> 'unknown'
        order by f.invoiced_at desc, f.line_key
        limit 1
    ) s on true
)
select
    case
        when customer_id = 'unknown' then '4 no customer ID'
        when sold_units is null then '3 no fitting sale in the data'
        when sold_units = units then '1 whole line returned'
        else '2 part of a line returned'
    end as result,
    count(*) as return_lines,
    round(100.0 * count(*) / sum(count(*)) over (), 1) as share_of_lines_pct,
    round(sum(value)) as returned_value,
    round((extract(epoch from percentile_cont(0.5) within group (order by delay)) / 86400)::numeric, 1) as median_days,
    count(*) filter (where delay <= interval '1 hour') as within_an_hour
from matched
group by 1
order by 1;
