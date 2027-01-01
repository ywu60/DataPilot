-- Every original line, also the repeated ones, with its status and a tidy stock code.
select
    r.sheet_id * 10000000 + r.source_row as line_key,
    r.sheet_id,
    r.source_row,
    r.invoice,
    upper(trim(r.stock_code)) as stock_code,
    nullif(trim(r.description), '') as description,
    r.quantity,
    r.invoiced_at,
    r.unit_price,
    r.quantity * r.unit_price as line_value,
    r.customer_id,
    r.country,
    s.status,
    s.item_type,
    s.status = 'overlap_copy' as is_overlap_copy,
    s.repeated_line as is_repeated_line
from {{ source('raw', 'invoice_line') }} r
join {{ source('staging', 'line_status') }} s using (sheet_id, source_row)
