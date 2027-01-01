-- Question: Is the average order value typical, or driven by a few large orders?
-- Techniques: PERCENTILE_CONT next to AVG, HAVING
select
    country,
    count(*) as sales_invoices,
    round(avg(gross_sales), 2) as average_order_value,
    round((percentile_cont(0.5) within group (order by gross_sales))::numeric, 2) as median_order_value,
    round((percentile_cont(0.9) within group (order by gross_sales))::numeric, 2) as ninetieth_percentile
from mart.fct_invoice
where is_sales_invoice
group by country
having count(*) >= 100
order by average_order_value desc;
