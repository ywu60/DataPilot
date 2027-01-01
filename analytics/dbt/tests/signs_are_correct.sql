-- Gross sales are positive and merchandise returns negative.
select line_key from {{ ref('fct_transaction_line') }}
where (is_gross_sale and line_value <= 0) or (is_return and line_value >= 0) or (is_gross_sale and is_return)
