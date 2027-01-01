-- Sales invoices add up over days and countries, which needs one day and one country for each.
select * from (
    select (select sum(sales_invoices) from {{ ref('mart_sales_daily') }}) as daily,
        (select sum(sales_invoices) from {{ ref('mart_sales_monthly') }}) as monthly,
        (select count(*) from {{ ref('fct_invoice') }} where is_sales_invoice) as invoices
) counts where daily <> invoices or monthly <> invoices
