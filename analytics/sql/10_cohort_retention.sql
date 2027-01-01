-- Question: How many new customers buy again in later months?
-- Techniques: Pivot with FILTER over the cohort mart
-- Empty cells are months that the data does not cover completely.
select
    to_char(cohort_month, 'YYYY-MM') as first_purchase,
    max(cohort_size) as customers,
    round(100 * max(retention_rate) filter (where months_since_first = 1), 1) as month_1_pct,
    round(100 * max(retention_rate) filter (where months_since_first = 2), 1) as month_2_pct,
    round(100 * max(retention_rate) filter (where months_since_first = 3), 1) as month_3_pct,
    round(100 * max(retention_rate) filter (where months_since_first = 6), 1) as month_6_pct,
    round(100 * max(retention_rate) filter (where months_since_first = 12), 1) as month_12_pct
from mart.mart_customer_cohort
where is_complete_month
group by cohort_month
order by cohort_month;
