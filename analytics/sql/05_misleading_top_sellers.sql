-- Question: Which products look like top sellers only because cancelled orders are counted?
-- Techniques: Comparison of two rankings (RANK in the mart), HAVING-like filter on ranks
select
    stock_code,
    description,
    gross_units,
    net_units,
    rank_gross_units,
    rank_net_units,
    round(100 * return_value_rate, 1) as return_value_pct
from mart.mart_product_performance
where rank_gross_units <= 10 or rank_net_units <= 10
order by rank_gross_units;
