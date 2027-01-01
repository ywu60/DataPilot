{{ config(post_hook="alter table {{ this }} add primary key (stock_code)") }}
-- One row for each product that was sold or returned, over the whole period.
select
    f.stock_code,
    p.description,
    {{ sales_measures() }},
    coalesce(sum(f.quantity) filter (where f.is_gross_sale), 0) as gross_units,
    coalesce(sum(f.quantity), 0) as net_units,
    count(distinct f.invoice) filter (where f.is_gross_sale) as sales_invoices,
    -coalesce(sum(f.line_value) filter (where f.is_return), 0)
        / nullif(sum(f.line_value) filter (where f.is_gross_sale), 0) as return_value_rate,
    rank() over (order by coalesce(sum(f.quantity) filter (where f.is_gross_sale), 0) desc) as rank_gross_units,
    rank() over (order by coalesce(sum(f.quantity), 0) desc) as rank_net_units,
    rank() over (order by coalesce(sum(f.line_value), 0) desc) as rank_net_sales
from {{ ref('fct_transaction_line') }} f
join {{ ref('dim_product') }} p using (stock_code)
where f.is_gross_sale or f.is_return
group by f.stock_code, p.description
