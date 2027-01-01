-- Each day follows the one before.
select * from (select date_day, lag(date_day) over (order by date_day) as before from {{ ref('dim_date') }}) days
where date_day <> before + 1
