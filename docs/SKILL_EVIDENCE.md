# Skills and evidence
Where each claim of the README can be checked. “Run” is the command that makes the result again, after the setup in [the README](../README.md#reproduce-the-core-analytical-pipeline). Measured on 1 January 2027.

| Skill | What shows it | Result | Run |
|---|---|---|---|
| Python, data cleaning | `analytics/ingestion/`, [data quality](../artifacts/data-quality/summary.md) | 1,067,371 lines, each with one status; 15 of 15 checks passed | `python -m analytics.ingestion --load` |
| Data modelling, dbt | `analytics/dbt/`, [tables](WAREHOUSE_SCHEMA.md) | 4 dimensions, 2 fact tables, 7 marts; 64 of 64 data tests passed | `python -m analytics.warehouse build` |
| SQL | `analytics/sql/`, [results](../artifacts/sql/README.md) | 16 questions | `python -m analytics.run_sql` |
| Checking results | `analytics/reconcile.py` | 27,543 values, none different from a separate pandas calculation | `python -m analytics.reconcile` |
| Query speed | [Measurement](../artifacts/sql/benchmark.md) | 14 and 21 times faster; one query without gain | `python -m analytics.benchmark` |
| Statistics | [Notebook 2](../analytics/notebooks/02_customers.ipynb) | Order value abroad £89 to £162 higher (95% interval, one value for each customer) | `python -m analytics.run_notebooks` |
| Forecasting | [Notebook 4](../analytics/notebooks/04_forecast.ipynb) | 6 methods, 12 held-out weeks; error 36% below the last-week forecast | `python -m analytics.forecast --test` |
| Excel | [Workbook](../artifacts/excel/retail_report_final.xlsx), [picture](images/excel-pivot-sales.png) | 3 pivot tables, a pivot chart, a slicer and 712 formulas without errors; 14 of 14 figures equal the database | [Steps in the guide](BI_GUIDE.md#excel) |
| Tableau | [Workbook](../artifacts/bi/DataPilot_Retail_Analytics.twbx), [picture](images/tableau-overview.png) | 3 dashboards with filters and a click action, tested in Tableau; 14 of 14 figures equal the database | [Steps in the guide](BI_GUIDE.md#tableau) |
| Business communication | [Case study](CASE_STUDY.md), Insights page | 6 findings, each with a recommendation | `python3 -m datapilot web` |
| Dashboard for readers | [Design](../analytics/demo/), `analytics/export_public_demo.py` | 7 sections, made from the saved results; totals equal the database; works without a server | `python -m analytics.export_public_demo` |
| Testing an AI system | [Results](RESULTS.md), `eval/benchmark_cases.json` | 37 of 41 answerable questions right; 12 of 12 others not answered; no wrong figures | `python3 scripts/run_benchmark.py runs/benchmark` |
| Secure software | `src/datapilot/gateway.py`, `tests/test_gateway.py` | Read-only access, checked with hostile queries | `python3 -m unittest discover -s tests` |
| Automation | `analytics/pipeline.py`, `.github/workflows/tests.yml` | Tables, analysis, forecast and Insights with one command. The finished Excel and Tableau files are separate. The GitHub tests have not run yet | `python -m analytics.pipeline` |

`python` stands for `.venv/bin/python`.
