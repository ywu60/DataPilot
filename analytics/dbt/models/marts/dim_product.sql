{{ config(post_hook="alter table {{ this }} add primary key (stock_code)") }}
-- One row for each stock code. Descriptions vary, so the one used on most priced lines is shown.
-- If two are equal, the one used last wins, then the first in the alphabet.
with accepted as (
    select * from {{ ref('stg_invoice_line') }} where not is_overlap_copy
),
descriptions as (
    select stock_code, description, count(*) as lines, max(invoiced_at) as last_used
    from accepted
    where description is not null and unit_price > 0
    group by stock_code, description
),
ranked as (
    select
        *,
        row_number() over (partition by stock_code order by lines desc, last_used desc, description) as place,
        count(*) over (partition by stock_code) as description_count
    from descriptions
)
select
    a.stock_code,
    coalesce(r.description, 'No description') as description,
    min(a.item_type) as item_type,
    coalesce(r.description_count, 0) as description_count,
    bool_or(a.unit_price > 0) as was_ever_priced
from accepted a
left join ranked r on r.stock_code = a.stock_code and r.place = 1
group by a.stock_code, r.description, r.description_count
