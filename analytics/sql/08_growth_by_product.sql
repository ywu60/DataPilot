-- Question: Which products gained and lost most between the two full years?
-- Techniques: FULL OUTER JOIN, UNION ALL, ROW_NUMBER from both ends
with years as (
    select date '2009-12-01' as first_start, date '2010-12-01' as second_start, date '2011-12-01' as end_before
),
first_year as (
    select f.stock_code, sum(f.line_value) as net_sales
    from mart.fct_transaction_line f cross join years y
    where (f.is_gross_sale or f.is_return) and f.invoice_date >= y.first_start and f.invoice_date < y.second_start
    group by f.stock_code
),
second_year as (
    select f.stock_code, sum(f.line_value) as net_sales
    from mart.fct_transaction_line f cross join years y
    where (f.is_gross_sale or f.is_return) and f.invoice_date >= y.second_start and f.invoice_date < y.end_before
    group by f.stock_code
),
changes as (
    select stock_code, coalesce(a.net_sales, 0) as before, coalesce(b.net_sales, 0) as after,
        coalesce(b.net_sales, 0) - coalesce(a.net_sales, 0) as change
    from first_year a
    full outer join second_year b using (stock_code)
),
ends as (
    select *, row_number() over (order by change desc, stock_code) as from_top,
        row_number() over (order by change, stock_code) as from_bottom
    from changes
),
chosen as (
    select 'gained' as direction, from_top as place, stock_code, before, after, change from ends where from_top <= 8
    union all
    select 'lost', from_bottom, stock_code, before, after, change from ends where from_bottom <= 8
)
select c.direction, c.place, c.stock_code, p.description, round(c.before) as dec_2009_to_nov_2010,
    round(c.after) as dec_2010_to_nov_2011, round(c.change) as change
from chosen c
join mart.dim_product p using (stock_code)
order by c.direction, c.place;
