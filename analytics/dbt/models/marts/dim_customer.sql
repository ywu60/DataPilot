{{ config(post_hook="alter table {{ this }} add primary key (customer_id)") }}
-- One row for each customer ID, whatever the country, and the row "unknown" for lines without an ID.
-- "First purchase" means the first one in this data. Earlier ones are not known.
with accepted as (
    select *, status = 'sale' and item_type = 'merchandise' as is_gross_sale
    from {{ ref('stg_invoice_line') }}
    where not is_overlap_copy
)
select
    coalesce(customer_id, 'unknown') as customer_id,
    customer_id is not null as is_known,
    case when customer_id is not null then count(distinct country) end as country_count,
    case when customer_id is not null then min(invoiced_at) filter (where is_gross_sale) end::date as first_purchase_date,
    case when customer_id is not null then max(invoiced_at) filter (where is_gross_sale) end::date as last_purchase_date
from accepted
group by customer_id
