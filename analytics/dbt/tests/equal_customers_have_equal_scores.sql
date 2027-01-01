-- Two customers with the same number of invoices never get different scores.
select frequency from {{ ref('mart_customer_rfm') }} group by frequency having count(distinct frequency_score) > 1
