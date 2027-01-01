{{ config(post_hook="alter table {{ this }} add primary key (customer_id)") }}
-- One row for each known customer with a purchase, as of the day after the last day of the data.
-- Scores go from 1 to 5 by percentile, and equal values always get equal scores.
with snapshot as (
    select max(date_day) + 1 as as_of_date from {{ ref('dim_date') }} where is_observed
),
purchases as (
    select
        customer_id,
        max(invoice_date) filter (where is_gross_sale) as last_purchase_date,
        count(distinct invoice) filter (where is_gross_sale) as frequency,
        {{ sales_measures() }}
    from {{ ref('fct_transaction_line') }}
    where customer_id <> 'unknown' and (is_gross_sale or is_return)
    group by customer_id
    having bool_or(is_gross_sale)
),
scored as (
    select
        p.*,
        s.as_of_date,
        s.as_of_date - p.last_purchase_date as recency_days,
        least(5, 1 + floor(5 * percent_rank() over (order by p.last_purchase_date)))::int as recency_score,
        least(5, 1 + floor(5 * percent_rank() over (order by p.frequency)))::int as frequency_score,
        least(5, 1 + floor(5 * percent_rank() over (order by p.net_sales)))::int as monetary_score
    from purchases p
    cross join snapshot s
)
select
    *,
    case
        when recency_score >= 4 and frequency_score >= 4 then 'Loyal and recent'
        when recency_score >= 4 and frequency = 1 then 'New or one-time, recent'
        when recency_score >= 4 then 'Recent'
        when recency_score <= 2 and frequency_score >= 4 then 'Loyal but lapsing'
        when recency_score <= 2 then 'Lapsed'
        else 'In between'
    end as segment
from scored
