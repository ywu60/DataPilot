-- Question: Which products with real sales volume lose most of their value to returns?
-- Techniques: JOIN, GROUP BY with HAVING, derived measures
select
    p.stock_code,
    p.description,
    count(distinct f.invoice) filter (where f.is_gross_sale) as sales_invoices,
    count(distinct f.invoice) filter (where f.is_return) as return_invoices,
    round(sum(f.line_value) filter (where f.is_gross_sale)) as gross_sales,
    round(sum(f.line_value) filter (where f.is_return)) as returns,
    round(-100 * sum(f.line_value) filter (where f.is_return)
        / sum(f.line_value) filter (where f.is_gross_sale), 1) as return_value_pct
from mart.fct_transaction_line f
join mart.dim_product p using (stock_code)
where f.is_gross_sale or f.is_return
group by p.stock_code, p.description
having sum(f.line_value) filter (where f.is_gross_sale) >= 10000
    and count(distinct f.invoice) filter (where f.is_return) >= 5
order by return_value_pct desc
limit 15;
