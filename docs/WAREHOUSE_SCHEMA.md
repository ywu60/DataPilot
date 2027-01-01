# Warehouse
The PostgreSQL tables that dbt builds from the loaded workbook. [The metric catalog](METRIC_CATALOG.md) explains the figures, and [data lineage](DATA_LINEAGE.md) the steps before.

```mermaid
flowchart LR
    R[(raw.invoice_line)] --> S[staging.stg_invoice_line]
    L[(staging.line_status)] --> S
    S --> D[4 dimensions] --> F[2 fact tables] --> M[7 marts]
    M --> Q[SQL analyses]
```

## Star schema
```mermaid
erDiagram
    dim_date ||--o{ fct_transaction_line : invoice_date
    dim_product ||--o{ fct_transaction_line : stock_code
    dim_customer ||--o{ fct_transaction_line : customer_id
    dim_country ||--o{ fct_transaction_line : country
    fct_invoice ||--|{ fct_transaction_line : invoice
    dim_date ||--o{ fct_invoice : invoice_date
    dim_customer ||--o{ fct_invoice : customer_id
    dim_country ||--o{ fct_invoice : country
    fct_transaction_line {
        bigint line_key PK
        text invoice
        date invoice_date FK
        text stock_code FK
        text customer_id FK
        text country FK
        int quantity
        numeric unit_price
        numeric line_value
        boolean is_gross_sale
        boolean is_return
    }
    fct_invoice {
        text invoice PK
        date invoice_date FK
        text customer_id FK
        text country FK
        numeric gross_sales
        numeric returns
        boolean is_sales_invoice
    }
```

| Table in `mart` | One row is | Rows |
|---|---|---:|
| `dim_date` | a day, with its month and whether the month is complete | 761 |
| `dim_product` | a stock code | 5,131 |
| `dim_customer` | a customer ID, and one row “unknown” | 5,943 |
| `dim_country` | a country | 43 |
| `fct_transaction_line` | a line of the workbook, without the repeated days | 1,044,848 |
| `fct_invoice` | an invoice | 53,628 |
| `mart_sales_daily` | a day and country | 3,160 |
| `mart_sales_monthly` | a month | 25 |
| `mart_product_performance` | a product that was sold or returned | 4,738 |
| `mart_country_performance` | a country | 43 |
| `mart_customer_rfm` | a known customer with a purchase | 5,852 |
| `mart_customer_cohort` | a month of first purchase and a later month | 325 |
| `mart_line_reconciliation` | a line status and item type | 14 |

- **Products:** 601 stock codes have several descriptions. The one on most priced lines is shown.
- **Countries** belong to the sale and not to the customer, because 13 customers have more than one.
- **Users:** `datapilot_etl` builds the tables. `datapilot_reader` can only read `mart`, and the analyses use it.

## Run it
After [loading the data](DATA_LINEAGE.md#run-it):

`.venv/bin/python -m analytics.pipeline` runs everything, including the loading, notebooks and exports. Single steps:

```sh
.venv/bin/python -m analytics.warehouse build    # builds and tests all tables, about 15 seconds
.venv/bin/python -m analytics.run_sql            # writes the results to artifacts/sql/
.venv/bin/python -m analytics.reconcile          # compares them with a separate calculation
.venv/bin/python -m analytics.benchmark          # measures the effect of the indexes
```

`infra/setup.sh` creates both users and can be run again safely.
