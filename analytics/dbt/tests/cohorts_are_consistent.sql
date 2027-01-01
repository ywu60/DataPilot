-- All customers of a cohort buy in their first month, and no later month has more.
select * from {{ ref('mart_customer_cohort') }}
where active_customers > cohort_size or (months_since_first = 0 and active_customers <> cohort_size)
    or activity_month > (select max(month_start) from {{ ref('dim_date') }})
