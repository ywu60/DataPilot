{{ config(
    indexes=[{'columns': ['customer_id', 'invoice_date']}, {'columns': ['invoice_date']}],
    post_hook=[
        "alter table {{ this }} add primary key (invoice)",
        "alter table {{ this }} add foreign key (invoice_date) references {{ ref('dim_date') }} (date_day)",
        "alter table {{ this }} add foreign key (customer_id) references {{ ref('dim_customer') }} (customer_id)",
        "alter table {{ this }} add foreign key (country) references {{ ref('dim_country') }} (country)",
    ]
) }}
-- One row for each invoice number. P1 checked that each has one customer and one country.
select
    invoice,
    min(invoice_date) as invoice_date,
    min(invoiced_at) as invoiced_at,
    min(customer_id) as customer_id,
    min(country) as country,
    case left(invoice, 1) when 'C' then 'cancellation' when 'A' then 'accounting' else 'normal' end as invoice_type,
    count(*) as line_count,
    {{ sales_measures() }},
    coalesce(sum(line_value) filter (where item_type <> 'merchandise'), 0) as other_value,
    coalesce(sum(quantity) filter (where is_gross_sale), 0) as gross_units,
    bool_or(is_gross_sale) as is_sales_invoice
from {{ ref('fct_transaction_line') }}
group by invoice
