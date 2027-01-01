# Excel report and Tableau dashboards
How both reports are made and checked. Both are finished and were checked in the programs themselves. The tables come from the warehouse and contain no customer IDs.

## Files
| File in `artifacts/bi/` | One row is | Use it for |
|---|---|---|
| `sales_daily.csv` | a day and country | Sales, returns, invoices |
| `customers_monthly.csv` | a month | Active customers, share without a customer ID |
| `products_monthly.csv` | a month and product | Products |
| `customer_groups.csv` | customers with equal scores | Segments, repeat customers |
| `cohorts.csv` | a month of first purchase and a later month | Retention |
| `line_status.csv` | a kind of line in the workbook | Data quality |
| `reference.csv` | a figure to compare with | Checks |

To write them again, run `.venv/bin/python -m analytics.export_bi`.

## Tableau
**Install:** the free [Tableau Desktop Public Edition](https://public.tableau.com/). It can save files on your computer, so nothing needs to go online. Students can also get the full Tableau Desktop for free through [Tableau for Students](https://www.tableau.com/academic/students).

**Save:** File > Save As, type “Tableau Packaged Workbook (.twbx)”, to `artifacts/bi/DataPilot_Retail_Analytics.twbx`. Do **not** choose “Save to Tableau Public” yet: that puts the workbook online.

### The workbook
`artifacts/bi/DataPilot_Retail_Analytics.twbx` has the three pages below and a page “Checks”. `python -m analytics.build_dashboard` writes it, with the data as Tableau extracts. An existing file stays unless you add `--replace`.

**Checked in Tableau Public 2026.3.3 on 1 January 2027, by opening and clicking**

| Test | Result |
|---|---|
| Four pages | All are drawn, and all product names are complete |
| Page “Checks” | 14 of 14 figures equal the database, see the table at the end |
| Country filter on Germany | All five figures and the line change: net sales £375,132, gross sales £383,848, returns -£8,715, 753 invoices, order value £509.76. Equal to `sales_daily.csv` |
| Date filter from 12 December 2010 | All five figures change: £9,335,140, £9,805,356, -£470,216, 18,867, £519.71. Equal to `sales_daily.csv` |
| Click on Germany in the country chart | The chart on the right shows only Germany; the products stay |
| Tooltip of Germany | £375,132, 753 invoices, return value rate 2.3% |
| Germany and from 12 December 2010, then saved, closed and opened again | Both filters were still set: £194,057, £198,605, -£4,548, 427 invoices, £465.12. Equal to `sales_daily.csv`. The click on a country still worked |
| Each filter set back, then saved, closed and opened again | The default view with all totals, and no error message |
| Inside the saved file | Six extracts, both shared filters, no folder of the author |

The pictures in `docs/images/` show the real Tableau window, without its frame.

The file in the project is the one that Tableau saved last in this test. [A picture of “Checks”](images/tableau-checks.png) shows the 14 figures.

**Make it again**, if a test or the Insights page says that its data is old:
1. Keep a copy of the old file. Then `python -m analytics.build_dashboard --replace`. This writes a new workbook with the current tables, and overwrites the file.
2. Open it in Tableau, compare the page “Checks”, and try the filters and a click on a country.
3. File > Save As, as a packaged workbook on your computer. Close Tableau, open the saved file and try the filters again. Set them back to all countries and all dates, and save.
4. Take new pictures of the three pages for `docs/images/`.
5. Record the check, see [State of the reports](#state-of-the-reports).

The steps from here on build the same pages by hand.

### Connect the data
1. Open `sales_daily.csv` as a text file. Check that `date` is a date and `country` is a geographic role (Country/Region).
2. Add the other files one by one with Data > New Data Source. **Do not join them.** They have different kinds of rows, and a join would count sales several times.
3. In `products_monthly`, change `stock_code` to text.

### Calculated fields
| Name | Table | Formula |
|---|---|---|
| Average order value | `sales_daily` | `SUM([gross_sales]) / SUM([sales_invoices])` |
| Return value rate | `sales_daily`, `products_monthly` | `-SUM([returns]) / SUM([gross_sales])` |
| Retention | `cohorts` | `SUM([active_customers]) / SUM([cohort_size])` |
| Repeat purchase rate | `customer_groups` | `SUM([repeat_customers]) / SUM([customers])` |
| Share without customer ID | `customers_monthly` | `SUM([gross_sales_without_customer_id]) / SUM([gross_sales])` |

Use sums divided by sums as above. The average of daily order values would be wrong.

### Page 1: overview
- **Top row:** gross sales, returns, net sales, invoices, average order value.
- **Main chart:** net sales by month as a line, one color for each `period`. Use the month name on the axis, sorted from December to November, so that the two years lie on top of each other.
- **Below:** active customers by month from `customers_monthly`, as bars. Never add up the months.
- **Filters:** `country` and `date`. They do not change active customers, so write “all countries” in that title.
- Set the `complete_month` filter to “Yes” for the line chart, and add the note “December 2011 has only nine days”.

### Page 2: products and countries
- **Countries:** bars of net sales by country. Add a filter that can leave out the United Kingdom, which is so large that it hides the others.
- **Products:** the top 10 by `gross_units`, with `net_units` next to it. Two of them fall to almost zero.
- **Returns:** return value rate by product, only products with gross sales of at least £10,000.
- **Action:** a click on a country filters a monthly sales chart (Dashboard > Actions > Filter). Products have no country in this data, so do not link them.

### Page 3: customers and data quality
- **Segments:** share of customers and share of net sales by `segment`.
- **Retention:** a table of `cohort_month` by `months_since_first`, colored by Retention. Leave out month 0. Empty cells must stay empty.
- **Share without customer ID** by month.
- **Data quality:** lines by `used_for`.

### Before you finish
- Give each chart a title that says what it shows, and put the definitions of gross sales, returns and net sales in a text box.
- Add the source: “Online Retail II, Daqing Chen, UCI Machine Learning Repository, CC BY 4.0”.
- Compare at least 10 figures with `reference.csv`, and write them in the table below.
- Save a screenshot of each page to `docs/images/`, as `tableau-overview.png`, `tableau-products.png` and `tableau-customers.png`. The Insights page then shows them.

## Excel
There are two files:

| File in `artifacts/excel/` | Content | Made by |
|---|---|---|
| `retail_report.xlsx` | Formulas, drop-down lists and a chart. Previews show zeros until Excel has saved it | `python -m analytics.build_workbook`, also part of the pipeline |
| `retail_report_final.xlsx` | The same, with “Pivot sales” and “Pivot customers”. Calculated and saved by Excel | The steps below. The pipeline never changes it |

**What is in it**
- **Pivot sales:** net sales by country and period, largest first. A second pivot table has the ten largest countries without the United Kingdom, with a pivot chart. The slicer “Complete month?” filters both, and the line “Shown now” says if something is filtered.
- **Pivot customers:** customers and net sales of each group, with their shares of the total.

**Make it again**, if a test says that its data is old:
1. `python -m analytics.finish_workbook --replace`. This writes the definitions of the pivot tables and overwrites the file.
2. Open the file in Excel. It fills the pivot tables. “Checks” must say 14 of 14, and “Pivot sales” £18,981,298.10.
3. Save and close it in Excel.
4. `python -m analytics.finish_workbook --clean`. Excel stores the folder of the file and your name, each time you save. This removes both.
5. Open it once more: no repair message, and the pivot tables, the chart and the slicer are still there.
6. Record the check, see [State of the reports](#state-of-the-reports).

**Checked in Excel 16.118.1**

| Test | Excel | Separate sum from the tables |
|---|---:|---:|
| A click on “Yes” in the slicer: net sales of complete months | £18,539,931.59 | £18,539,931.59 |
| Summary for Germany, January to March 2011: net sales | £35,757 | £35,756.69 |
| The same: invoices | 81 | 81 |
| A copy with both changes, saved, closed and opened again | The same values, 3 pivot tables, chart, slicer, 14 of 14 | |
| Everything set back, saved and opened again | £18,981,298.10, 14 of 14 | £18,981,298.10 |

The pictures in `docs/images/excel-*.png` are pages that Excel exported as PDF, not screenshots of its window.

## State of the reports
The pipeline makes the tables, but never changes the two finished reports. So they can become old. `artifacts/reports.json` has the checksums of both reports, their tables and their pictures from the last check, and the Insights page compares them:

| State | Meaning |
|---|---|
| Current | The report, its tables and its pictures are the same as at the check |
| Out of date | A table has changed or is missing since then |
| Changed | The report or a picture was changed after the check |
| Not checked | There is no valid record |

After you opened and tried both files, run `.venv/bin/python -m analytics.record_reports --opened-and-checked`. It runs the tests first, and records nothing if one fails. Without the option it only shows the state. Equal checksums mean that nothing has changed. They do not prove that a figure is right.

Then run `.venv/bin/python -m analytics.export_public_demo`. It copies the checked reports and pictures into the dashboard `docs/demo/`, and stops if a report is not “Current”.

## Comparison table
The database values are in `reference.csv`. “Excel” is the page “Checks” of the final report. “Tableau” is the page “Checks” of the workbook.

| Figure | Database | Excel | Tableau |
|---|---:|---:|---:|
| Gross sales, whole period | 19,700,954.44 | 19,700,954.44 | 19,700,954.44 |
| Returns, whole period | -719,656.34 | -719,656.34 | -719,656.34 |
| Net sales, whole period | 18,981,298.10 | 18,981,298.10 | 18,981,298.10 |
| Sales invoices, whole period | 39,516 | 39,516 | 39,516 |
| Net sales, Dec 2009 - Nov 2010 | 9,188,589.22 | 9,188,589.22 | 9,188,589.22 |
| Net sales, Dec 2010 - Nov 2011 | 9,351,342.37 | 9,351,342.37 | 9,351,342.37 |
| Gross sales, November 2011 | 1,457,745.53 | 1,457,745.53 | 1,457,745.53 |
| Active customers, November 2011 | 1,660 | 1,660 | 1,660 |
| Net sales, Germany | 375,132.18 | 375,132.18 | 375,132.18 |
| Sales invoices, France | 598 | 598 | 598 |
| Net units, product 23843 | 0 | 0 | 0 |
| Net sales, product 85123A | 252,122.83 | 252,122.83 | 252,122.83 |
| Known customers with a purchase | 5,852 | 5,852 | 5,852 |
| Customers with two or more orders | 4,234 | 4,234 | 4,234 |
