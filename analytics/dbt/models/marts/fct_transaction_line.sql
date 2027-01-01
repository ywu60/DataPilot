{{ config(
    indexes=[
        {'columns': ['stock_code', 'invoice_date']},
        {'columns': ['customer_id', 'invoice_date']},
        {'columns': ['invoice']},
        {'columns': ['invoice_date']},
    ],
    post_hook=[
        "alter table {{ this }} add primary key (line_key)",
        "alter table {{ this }} add foreign key (invoice_date) references {{ ref('dim_date') }} (date_day)",
        "alter table {{ this }} add foreign key (stock_code) references {{ ref('dim_product') }} (stock_code)",
        "alter table {{ this }} add foreign key (customer_id) references {{ ref('dim_customer') }} (customer_id)",
        "alter table {{ this }} add foreign key (country) references {{ ref('dim_country') }} (country)",
    ]
) }}
-- One row for each accepted line: everything except the days that both sheets contain.
select
    line_key,
    invoice,
    invoiced_at::date as invoice_date,
    invoiced_at,
    stock_code,
    coalesce(customer_id, 'unknown') as customer_id,
    country,
    status as transaction_class,
    item_type,
    quantity,
    unit_price,
    line_value,
    status = 'sale' and item_type = 'merchandise' as is_gross_sale,
    status = 'cancellation' and item_type = 'merchandise' as is_return
from {{ ref('stg_invoice_line') }}
where not is_overlap_copy
