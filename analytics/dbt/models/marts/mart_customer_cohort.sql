{{ config(post_hook="alter table {{ this }} add primary key (cohort_month, months_since_first)") }}
-- One row for each month of first purchase and each later month that the data covers.
-- Months after the end of the data have no row, so they cannot be mistaken for zero.
with active as (
    select distinct customer_id, date_trunc('month', invoice_date)::date as month_start
    from {{ ref('fct_transaction_line') }}
    where is_gross_sale and customer_id <> 'unknown'
),
cohorts as (
    select customer_id, min(month_start) as cohort_month from active group by customer_id
),
sizes as (
    select cohort_month, count(*) as cohort_size from cohorts group by cohort_month
),
months as (
    select distinct month_start, is_complete_month from {{ ref('dim_date') }}
),
counts as (
    select c.cohort_month, a.month_start, count(*) as active_customers
    from active a
    join cohorts c using (customer_id)
    group by c.cohort_month, a.month_start
)
select
    s.cohort_month,
    ((extract(year from m.month_start) - extract(year from s.cohort_month)) * 12
        + extract(month from m.month_start) - extract(month from s.cohort_month))::int as months_since_first,
    m.month_start as activity_month,
    m.is_complete_month,
    s.cohort_size,
    coalesce(c.active_customers, 0) as active_customers,
    coalesce(c.active_customers, 0)::numeric / s.cohort_size as retention_rate
from sizes s
join months m on m.month_start >= s.cohort_month
left join counts c on c.cohort_month = s.cohort_month and c.month_start = m.month_start
