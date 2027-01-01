-- Question: How many of the best customers of the first year did not buy in the last six months?
-- Techniques: NTILE over one year, LEFT JOIN to find missing activity
with years as (
    select date '2009-12-01' as first_start, date '2010-12-01' as second_start, date '2011-12-01' as end_before
),
first_year as (
    select f.customer_id, sum(f.line_value) as net_sales
    from mart.fct_transaction_line f cross join years y
    where f.customer_id <> 'unknown' and (f.is_gross_sale or f.is_return)
        and f.invoice_date >= y.first_start and f.invoice_date < y.second_start
    group by f.customer_id
    having bool_or(f.is_gross_sale)
),
fifths as (
    select *, ntile(5) over (order by net_sales desc, customer_id) as fifth from first_year
),
recent as (
    select distinct customer_id
    from mart.fct_invoice
    where is_sales_invoice and invoice_date > (select max(date_day) from mart.dim_date where is_observed) - 183
)
select
    case when r.customer_id is null then 'no purchase in the last 183 days' else 'still buying' end as now,
    count(*) as best_customers_of_first_year,
    round(100.0 * count(*) / sum(count(*)) over (), 1) as share_pct,
    round(sum(f.net_sales)) as their_net_sales_in_first_year
from fifths f
left join recent r using (customer_id)
where f.fifth = 1
group by 1
order by 1;
