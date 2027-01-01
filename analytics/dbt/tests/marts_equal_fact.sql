-- Gross sales and returns are the same in every mart that covers all products and customers.
with totals as (
    select 'fact' as source, sum(line_value) filter (where is_gross_sale) as gross, sum(line_value) filter (where is_return) as returned
    from {{ ref('fct_transaction_line') }}
    union all select 'invoice', sum(gross_sales), sum(returns) from {{ ref('fct_invoice') }}
    union all select 'daily', sum(gross_sales), sum(returns) from {{ ref('mart_sales_daily') }}
    union all select 'monthly', sum(gross_sales), sum(returns) from {{ ref('mart_sales_monthly') }}
    union all select 'product', sum(gross_sales), sum(returns) from {{ ref('mart_product_performance') }}
    union all select 'country', sum(gross_sales), sum(returns) from {{ ref('mart_country_performance') }}
    union all select 'reconciliation', sum(line_value) filter (where used_for = 'gross sales'),
        sum(line_value) filter (where used_for = 'returns') from {{ ref('mart_line_reconciliation') }}
)
select * from totals
where (gross, returned) is distinct from (select (t.gross, t.returned) from totals t where t.source = 'fact')
