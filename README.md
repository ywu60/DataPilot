# DataPilot

### End-to-end retail data analytics

**From 1.07 million transaction lines to validated business insights.** DataPilot is a portfolio project that combines an automated Python/SQL data pipeline, a PostgreSQL warehouse, interactive business intelligence, statistical analysis and forecasting. It also includes a locally hosted AI assistant with query-backed answers.

**[Interactive dashboard](https://ywu60.github.io/DataPilot/demo/)** · **[Read the business case study](docs/CASE_STUDY.md)** · **[Technical results](docs/FINAL_RESULTS.md)**

*Explore the interactive dashboard directly in your browser. No installation or configuration is required. Download the project and open `docs/demo/index.html` in a browser; it needs no installation.*

`Python` · `SQL` · `PostgreSQL` · `dbt` · `Pandas` · `Excel` · `Tableau` · `Docker`

![Overview of the dashboard: five key figures, monthly net sales, countries and findings](docs/images/dashboard-overview.png)

*The portfolio dashboard opens directly to analytics results: KPI cards, country and period filters, sales trends, product and customer insights, forecasting, native BI deliverables, and recorded AI examples. The demo is read-only, uses precomputed historical analytics, and requires no sign-in, database or local model. The full Python application and live assistant run locally.*

## Project at a glance

| 1,067,371 | 16 | 27,543 | 36% |
|---:|---:|---:|---:|
| Source transaction lines | Business SQL analyses | Independently reconciled values, zero differences | Lower forecast error (MAE) than repeating the last week |

## Business findings

The analysis uses a public historical dataset from one UK online retailer (December 2009–December 2011). It asks a straightforward question: **what is really driving sales, and what should a retailer investigate?**

| Finding | Recommendation |
|---|---|
| Net sales grew **1.8%** between two complete 12-month periods, but known customers spent £177,724 less. | Investigate the growing share of sales without customer IDs and declining spend from existing customers. |
| **24% of known customers generated 69% of their net sales.** Another 289 previously active customers had lapsed. | Prioritize retention of valuable customers and investigate lapse risk. |
| Two cancelled orders accounted for **34% of return/cancellation value** and distorted product rankings. | Rank products by net sales/units and track cancellations separately. |
| A seasonal-naive forecast reduced MAE by **36%** compared with a last-week forecast. | Use the simple seasonal baseline for planning; monitor errors and unusual orders. |

[Full analysis, figures, assumptions and recommendations →](docs/CASE_STUDY.md)

## Explore the deliverables

### Tableau — interactive business intelligence

![Actual Tableau sales overview dashboard](docs/images/tableau-overview.png)

[Open the packaged Tableau workbook (.twbx)](artifacts/bi/DataPilot_Retail_Analytics.twbx) · [Products and countries](docs/images/tableau-products.png) · [Customers and data quality](docs/images/tableau-customers.png)

Three business dashboards and a reconciliation page, including KPI cards, date/country filters, dashboard actions, customer segmentation, cohort retention and data-quality analysis. The workbook contains embedded extracts; local Tableau is required to use the native workbook.

### Excel — advanced reporting

![Actual Excel pivot tables, pivot chart and slicer](docs/images/excel-pivot-sales.png)

[Download the Excel workbook (.xlsx)](artifacts/excel/retail_report_final.xlsx) · [Customer pivot](docs/images/excel-pivot-customers.png) · [Validation sheet](docs/images/excel-checks.png)

Three native pivot tables, a pivot chart, a shared slicer, interactive formulas and an independent SQL reconciliation sheet. All 14 selected reference metrics match the warehouse.

### Statistics and forecasting

![Weekly held-out forecast versus actual gross sales](artifacts/analysis/4-forecast.png)

Compared six methods on 12 held-out weeks. The seasonal-naive method selected on earlier weeks achieved £41,866 MAE versus £64,916 for last-week persistence (36% lower). Ridge regression reached £40,828, so the seasonal method is a practical baseline rather than the absolute best held-out model.

[Forecast notebook](analytics/notebooks/04_forecast.ipynb) · [Forecast metrics](artifacts/forecast/summary.json) · [Customer analysis notebook](analytics/notebooks/02_customers.ipynb)

### Query-backed AI assistant

![The local assistant answers a question about the real data, with a link to its query](docs/images/assistant-answer.png)

The local Qwen model plans queries; deterministic code checks and executes them using read-only access to a separate SQLite analysis dataset. Answers cite their query evidence. The assistant uses gross sales before returns, unlike the net-sales BI reporting.

On the fixed 53-question evaluation: **37/41 answerable questions were correct**; all 12 unanswerable cases received no answer (2 refusals and 10 clarification requests). 

[Evaluation methodology and results](docs/RESULTS.md) · [Architecture details](docs/HOW_IT_WORKS.md)

## Architecture

```mermaid
flowchart LR
  A[Online Retail II] --> B[Python ETL and validation]
  B --> C[(PostgreSQL)]
  C --> D[dbt star schema and marts]
  D --> E[SQL and notebooks]
  D --> F[BI extracts]
  E --> G[Insights and forecasting]
  F --> H[Excel and Tableau]
  G --> I[Read-only portfolio dashboard]
  H --> I
  A --> J[(Separate SQLite dataset)]
  K[Natural-language question] --> L[Local Qwen planner]
  L --> M[Read-only validation and execution]
  J --> M
  M --> N[Evidence-backed answer]

  classDef default font-size:22px,font-weight:500;
```

[Warehouse schema](docs/WAREHOUSE_SCHEMA.md) · [Data lineage](docs/DATA_LINEAGE.md) · [Metric definitions](docs/METRIC_CATALOG.md)



## Run locally

### Explore the model-free application

From the project root (Python 3.11 or later):

```sh
export PYTHONPATH=src
python3 -m datapilot web
```

Open http://127.0.0.1:8765/insights. This page shows the saved results and needs no model or database. The dashboard in `docs/demo/` does not even need Python.

### Reproduce the core analytical pipeline

Install Python 3.12, [uv](https://docs.astral.sh/uv/) and Docker with Compose.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r analytics/requirements.lock
sh infra/setup.sh
python3 scripts/get_online_retail.py
.venv/bin/python -m analytics.pipeline
```

This rebuilds the core analysis, BI data exports, basic Excel report and Insights snapshot. Final native Excel and Tableau workbooks require the separate regeneration and desktop verification steps in the [BI guide](docs/BI_GUIDE.md). Query and AI benchmarking are separate. After the reports are checked, `.venv/bin/python -m analytics.export_public_demo` makes the dashboard again from the saved results.

### Optional local AI assistant

macOS, Ollama and a separate model download are required by the project's existing setup scripts.

```sh
bash scripts/local_model.sh setup
bash scripts/local_model.sh serve
```

Start the web application from a second terminal and open http://127.0.0.1:8765/. Follow the [user guide](docs/GUIDE.md).

### Tests

```sh
PYTHONPATH=src python3 -m unittest discover -s tests
REQUIRE_DATABASE=1 .venv/bin/python -m pytest analytics/tests
node scripts/check_demo.mjs runs/demo      # the dashboard, in Chrome
```

## Repository structure

```text
analytics/         ETL, dbt, SQL, notebooks, forecasting and BI exports
artifacts/         Validated aggregated results, plots and BI workbooks
src/datapilot/     Local web application and query-backed AI assistant
eval/              Fixed AI evaluation questions
tests/             Application tests
infra/             Local PostgreSQL setup
scripts/           Reproduction and testing utilities
docs/              Technical documentation and static portfolio dashboard
```

## Limitations and attribution


- **Data coverage:** The dataset contains historical transactions from a single UK online retailer between December 2009 and December 2011. The findings may not generalize to other retailers or current market conditions.

- **Data availability:** Product cost and profit margin information are unavailable, limiting the analysis to sales performance rather than profitability.

- **Returns and cancellations:** The dataset does not consistently distinguish product returns from cancelled orders.

- **Forecasting:** Forecast performance was evaluated over a 12-week historical period. Additional validation across different seasons would be needed to assess long-term reliability.


Data: Daqing Chen, [Online Retail II](https://doi.org/10.24432/C5CG6D), UCI Machine Learning Repository, CC BY 4.0. Data were cleaned, aggregated and analyzed. 
