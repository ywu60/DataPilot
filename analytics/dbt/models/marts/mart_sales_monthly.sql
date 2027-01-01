{{ config(post_hook="alter table {{ this }} add primary key (month_start)") }}
-- One row for each month. Active customers of several months must not be added up.
with months as (
    select month_start, bool_and(is_complete_month) as is_complete_month,
        count(*) filter (where has_transactions) as trading_days
    from {{ ref('dim_date') }}
    group by month_start
),
sales as (
    select
        date_trunc('month', invoice_date)::date as month_start,
        {{ sales_measures() }},
        coalesce(sum(quantity) filter (where is_gross_sale), 0) as gross_units,
        count(distinct invoice) filter (where is_gross_sale) as sales_invoices,
        count(distinct customer_id) filter (where is_gross_sale and customer_id <> 'unknown') as active_customers,
        coalesce(sum(line_value) filter (where is_gross_sale and customer_id = 'unknown'), 0) as gross_sales_unknown_customer
    from {{ ref('fct_transaction_line') }}
    group by 1
)
select
    m.month_start,
    m.is_complete_month,
    m.trading_days,
    coalesce(s.gross_sales, 0) as gross_sales,
    coalesce(s.returns, 0) as returns,
    coalesce(s.net_sales, 0) as net_sales,
    coalesce(s.gross_units, 0) as gross_units,
    coalesce(s.sales_invoices, 0) as sales_invoices,
    coalesce(s.active_customers, 0) as active_customers,
    coalesce(s.gross_sales_unknown_customer, 0) as gross_sales_unknown_customer,
    s.gross_sales / nullif(s.sales_invoices, 0) as average_order_value,
    -s.returns / nullif(s.gross_sales, 0) as return_value_rate
from months m
left join sales s using (month_start)
