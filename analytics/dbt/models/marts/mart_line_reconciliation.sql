{{ config(post_hook="alter table {{ this }} add primary key (status, item_type)") }}
-- Where every original line went, and which ones count as sales or returns.
select
    status,
    item_type,
    case
        when status = 'overlap_copy' then 'left out: repeated days'
        when item_type = 'merchandise' and status = 'sale' then 'gross sales'
        when item_type = 'merchandise' and status = 'cancellation' then 'returns'
        else 'kept, but not in the sales figures'
    end as used_for,
    count(*) as lines,
    sum(line_value) as line_value
from {{ ref('stg_invoice_line') }}
group by status, item_type
