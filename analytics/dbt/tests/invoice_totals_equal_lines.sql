-- Invoices add up to the same totals as their lines.
with a as (select sum(line_count) as lines, sum(net_sales) + sum(other_value) as value from {{ ref('fct_invoice') }}),
b as (select count(*) as lines, sum(line_value) as value from {{ ref('fct_transaction_line') }})
select * from a cross join b where a.lines <> b.lines or a.value <> b.value
