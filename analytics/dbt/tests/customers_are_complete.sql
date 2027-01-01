-- Customer marts cover the same customers, and their sales equal those of all known customers.
with r as (select count(*) as customers, sum(gross_sales) as gross from {{ ref('mart_customer_rfm') }}),
c as (select sum(cohort_size) as customers from {{ ref('mart_customer_cohort') }} where months_since_first = 0),
f as (select count(distinct customer_id) as customers, sum(line_value) as gross
    from {{ ref('fct_transaction_line') }} where is_gross_sale and customer_id <> 'unknown')
select * from r cross join c cross join f
where r.customers <> f.customers or c.customers <> f.customers or r.gross <> f.gross
