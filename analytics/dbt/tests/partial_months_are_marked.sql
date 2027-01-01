-- A month is complete only if the data reaches its last day.
select month_start from {{ ref('dim_date') }}
group by month_start
having bool_or(is_complete_month) <> bool_and(is_observed)
