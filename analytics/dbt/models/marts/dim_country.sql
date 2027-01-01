{{ config(post_hook="alter table {{ this }} add primary key (country)") }}
select distinct
    country,
    country = 'United Kingdom' as is_home_market,
    country not in ('Unspecified', 'European Community') as is_single_country
from {{ ref('stg_invoice_line') }}
where not is_overlap_copy
