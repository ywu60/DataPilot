-- The fact table has exactly the lines that are not repeated, with the same value.
with a as (select count(*) as lines, sum(line_value) as value from {{ ref('stg_invoice_line') }} where not is_overlap_copy),
b as (select count(*) as lines, sum(line_value) as value from {{ ref('fct_transaction_line') }})
select * from a cross join b where a.lines <> b.lines or a.value <> b.value
