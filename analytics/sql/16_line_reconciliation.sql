-- Question: Where did every line of the original workbook go?
-- Techniques: ROLLUP with GROUPING over the reconciliation mart
select
    case when grouping(used_for) = 1 then 'all lines' else used_for end as used_for,
    case when grouping(used_for) = 1 then '' when grouping(status) = 1 then 'subtotal' else status || ' / ' || item_type end as detail,
    sum(lines) as lines,
    round(sum(line_value), 2) as line_value
from mart.mart_line_reconciliation
group by rollup (used_for, (status, item_type))
order by grouping(used_for), used_for, grouping(status), status, item_type;
