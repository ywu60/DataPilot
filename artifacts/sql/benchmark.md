# Effect of the indexes
Written by `python -m analytics.benchmark`. Do not edit by hand.

PostgreSQL 17.12, 1,044,848 lines in `mart.fct_transaction_line`, 15 runs each after one to fill the memory. Times are the median, with the fastest and slowest run. Both versions returned the same rows.

| Query | Without indexes | With indexes | Pages read | How the table was read |
|---|---:|---:|---:|---|
| One product by month | 49.7 ms (48.9–50.5) | 3.5 ms (3.4–5.8) | 15,346 → 4,751 | Parallel Seq Scan → Bitmap Heap Scan |
| One day, by country | 40.4 ms (39.4–41.0) | 1.9 ms (1.9–2.1) | 15,346 → 68 | Parallel Seq Scan → Bitmap Heap Scan |
| All products, whole period | 123.0 ms (122.6–133.4) | 127.3 ms (125.9–136.9) | 15,232 → 15,232 | Parallel Seq Scan → Parallel Seq Scan |

The queries are in `analytics/benchmark.py`. Times on another computer will differ.
