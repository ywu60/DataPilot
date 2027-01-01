{{ config(post_hook="alter table {{ this }} add primary key (country)") }}
-- One row for each country, over the whole period. A customer with two countries counts in both.
select
    country,
    {{ sales_measures() }},
    count(distinct invoice) filter (where is_gross_sale) as sales_invoices,
    count(distinct customer_id) filter (where is_gross_sale and customer_id <> 'unknown') as known_customers,
    sum(line_value) filter (where is_gross_sale) / sum(sum(line_value) filter (where is_gross_sale)) over () as share_of_gross_sales
from {{ ref('fct_transaction_line') }}
where is_gross_sale or is_return
group by country
