{{ config(post_hook="alter table {{ this }} add primary key (date_day)") }}
-- One row for each calendar day, from the first month of the data to the end of the last one.
with observed as (
    select min(invoiced_at)::date as first_day, max(invoiced_at)::date as last_day
    from {{ ref('stg_invoice_line') }}
),
days as (
    select generate_series(
        date_trunc('month', first_day), date_trunc('month', last_day) + interval '1 month - 1 day', interval '1 day'
    )::date as date_day
    from observed
),
trading as (
    select distinct invoiced_at::date as date_day from {{ ref('stg_invoice_line') }}
)
select
    d.date_day,
    date_trunc('month', d.date_day)::date as month_start,
    date_trunc('week', d.date_day)::date as week_start,
    extract(year from d.date_day)::int as year,
    extract(quarter from d.date_day)::int as quarter,
    extract(month from d.date_day)::int as month,
    extract(isodow from d.date_day)::int as weekday,
    to_char(d.date_day, 'FMDay') as weekday_name,
    d.date_day between o.first_day and o.last_day as is_observed,
    t.date_day is not null as has_transactions,
    date_trunc('month', d.date_day)::date >= o.first_day
        and (date_trunc('month', d.date_day) + interval '1 month - 1 day')::date <= o.last_day as is_complete_month
from days d
cross join observed o
left join trading t using (date_day)
