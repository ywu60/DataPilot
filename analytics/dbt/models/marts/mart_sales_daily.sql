{{ config(post_hook="alter table {{ this }} add primary key (date_day, country)") }}
-- One row for each day and country with merchandise sales or returns.
-- Everything here can be added up, also sales invoices: each has one day and one country.
select
    invoice_date as date_day,
    country,
    {{ sales_measures() }},
    coalesce(sum(quantity) filter (where is_gross_sale), 0) as gross_units,
    coalesce(sum(quantity) filter (where is_return), 0) as returned_units,
    count(distinct invoice) filter (where is_gross_sale) as sales_invoices
from {{ ref('fct_transaction_line') }}
where is_gross_sale or is_return
group by invoice_date, country
