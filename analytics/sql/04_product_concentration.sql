-- Question: How many products bring in 80% of gross sales?
-- Techniques: Running total, two CTEs, CASE classes (Pareto or ABC analysis)
with ranked as (
    select
        stock_code,
        gross_sales,
        sum(gross_sales) over (order by gross_sales desc, stock_code) / sum(gross_sales) over () as running_share
    from mart.mart_product_performance
    where gross_sales > 0
),
classed as (
    select *, case
        when running_share - gross_sales / sum(gross_sales) over () < 0.80 then 'A: first 80% of sales'
        when running_share - gross_sales / sum(gross_sales) over () < 0.95 then 'B: next 15%'
        else 'C: last 5%'
    end as class
    from ranked
)
select
    class,
    count(*) as products,
    round(100.0 * count(*) / sum(count(*)) over (), 1) as share_of_products_pct,
    round(sum(gross_sales)) as gross_sales,
    round(100 * sum(gross_sales) / sum(sum(gross_sales)) over (), 1) as share_of_sales_pct
from classed
group by class
order by class;
