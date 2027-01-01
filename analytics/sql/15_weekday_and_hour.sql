-- Question: When do customers order?
-- Techniques: Join to the calendar, EXTRACT, share within a group
with orders as (
    select d.weekday, d.weekday_name, extract(hour from i.invoiced_at)::int as hour, i.gross_sales
    from mart.fct_invoice i
    join mart.dim_date d on d.date_day = i.invoice_date
    where i.is_sales_invoice
)
select
    weekday_name,
    count(*) as sales_invoices,
    round(100.0 * count(*) / sum(count(*)) over (), 1) as share_of_invoices_pct,
    round(100.0 * count(*) filter (where hour < 12) / count(*), 1) as before_noon_pct,
    mode() within group (order by hour) as busiest_hour,
    round(sum(gross_sales)) as gross_sales
from orders
group by weekday, weekday_name
order by weekday;
