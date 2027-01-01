{# The three sales measures, defined once. See docs/METRIC_CATALOG.md. #}
{% macro sales_measures() -%}
    coalesce(sum(line_value) filter (where is_gross_sale), 0) as gross_sales,
    coalesce(sum(line_value) filter (where is_return), 0) as returns,
    coalesce(sum(line_value) filter (where is_gross_sale or is_return), 0) as net_sales
{%- endmacro %}
