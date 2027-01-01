# Results of the SQL analyses
Written by `python -m analytics.run_sql`. Do not edit by hand.

Money is in pounds and without charges such as postage. The queries are in `analytics/sql/`. [The metric catalog](../../docs/METRIC_CATALOG.md) explains the figures.

## 01. How did net sales change from month to month, and against the same month a year before?
`01_monthly_growth.sql`. SQL: LAG with offsets 1 and 12, NULLIF.

| month | net_sales | change_from_last_month_pct | change_from_last_year_pct |
|---|---|---|---|
| 2009-12 | 781542 |  |  |
| 2010-01 | 606385 | -22.4 |  |
| 2010-02 | 527160 | -13.1 |  |
| 2010-03 | 754677 | 43.2 |  |
| 2010-04 | 638969 | -15.3 |  |
| 2010-05 | 608351 | -4.8 |  |
| 2010-06 | 672972 | 10.6 |  |
| 2010-07 | 617764 | -8.2 |  |
| 2010-08 | 663642 | 7.4 |  |
| 2010-09 | 844100 | 27.2 |  |
| 2010-10 | 1072468 | 27.1 |  |
| 2010-11 | 1400559 | 30.6 |  |
| 2010-12 | 760324 | -45.7 | -2.7 |
| 2011-01 | 580407 | -23.7 | -4.3 |
| 2011-02 | 500510 | -13.8 | -5.1 |
| 2011-03 | 680582 | 36.0 | -9.8 |

16 of 24 rows. All are in `01_monthly_growth.csv`.

## 02. What is the trend of weekly sales without the noise of single weeks?
`02_weekly_trend.sql`. SQL: CTE, join to a calendar, window frame (ROWS BETWEEN).

| week_start | net_sales | average_of_four_weeks |
|---|---|---|
| 2009-12-07 | 226254 |  |
| 2009-12-14 | 250182 |  |
| 2009-12-21 | 49895 |  |
| 2009-12-28 | 0 | 131583 |
| 2010-01-04 | 165013 | 116273 |
| 2010-01-11 | 154257 | 92291 |
| 2010-01-18 | 143772 | 115761 |
| 2010-01-25 | 143343 | 151596 |
| 2010-02-01 | 119430 | 140200 |
| 2010-02-08 | 85755 | 123075 |
| 2010-02-15 | 164050 | 128145 |
| 2010-02-22 | 157925 | 131790 |
| 2010-03-01 | 160559 | 142072 |
| 2010-03-08 | 136546 | 154770 |
| 2010-03-15 | 163050 | 154520 |
| 2010-03-22 | 169955 | 157528 |

16 of 104 rows. All are in `02_weekly_trend.csv`.

## 03. How much do returns and cancellations take away from gross sales in each quarter?
`03_gross_to_net.sql`. SQL: Conditional aggregation (FILTER), GROUPING SETS for the total.

| quarter | complete | gross_sales | returns | net_sales | return_value_pct |
|---|---|---|---|---|---|
| 2009-Q4 | yes | 801103 | -19561 | 781542 | 2.44 |
| 2010-Q1 | yes | 1917929 | -29707 | 1888222 | 1.55 |
| 2010-Q2 | yes | 1993955 | -73663 | 1920292 | 3.69 |
| 2010-Q3 | yes | 2182836 | -57329 | 2125507 | 2.63 |
| 2010-Q4 | yes | 3311630 | -78279 | 3233351 | 2.36 |
| 2011-Q1 | yes | 1872077 | -110577 | 1761500 | 5.91 |
| 2011-Q2 | yes | 1996162 | -56026 | 1940136 | 2.81 |
| 2011-Q3 | yes | 2445353 | -51383 | 2393970 | 2.10 |
| 2011-Q4 | no | 3179909 | -243129 | 2936779 | 7.65 |
| All | no | 19700954 | -719656 | 18981298 | 3.65 |

## 04. How many products bring in 80% of gross sales?
`04_product_concentration.sql`. SQL: Running total, two CTEs, CASE classes (Pareto or ABC analysis).

| class | products | share_of_products_pct | gross_sales | share_of_sales_pct |
|---|---|---|---|---|
| A: first 80% of sales | 1031 | 21.8 | 15762709 | 80.0 |
| B: next 15% | 1263 | 26.7 | 2954212 | 15.0 |
| C: last 5% | 2430 | 51.4 | 984034 | 5.0 |

## 05. Which products look like top sellers only because cancelled orders are counted?
`05_misleading_top_sellers.sql`. SQL: Comparison of two rankings (RANK in the mart), HAVING-like filter on ranks.

| stock_code | description | gross_units | net_units | rank_gross_units | rank_net_units | return_value_pct |
|---|---|---|---|---|---|---|
| 84077 | WORLD WAR 2 GLIDERS ASSTD DESIGNS | 106379 | 104675 | 1 | 1 | 1.5 |
| 85099B | JUMBO BAG RED RETROSPOT | 97350 | 96137 | 2 | 2 | 1.2 |
| 21212 | PACK OF 72 RETROSPOT CAKE CASES | 94972 | 93862 | 3 | 3 | 1.1 |
| 85123A | WHITE HANGING HEART T-LIGHT HOLDER | 94839 | 91202 | 4 | 4 | 3.6 |
| 22197 | SMALL POPCORN HOLDER | 88537 | 87733 | 5 | 5 | 0.8 |
| 23843 | PAPER CRAFT , LITTLE BIRDIE | 80995 | 0 | 6 | 4706 | 100.0 |
| 84879 | ASSORTED COLOUR BIRD ORNAMENT | 80293 | 79782 | 7 | 6 | 0.6 |
| 23166 | MEDIUM CERAMIC TOP STORAGE JAR | 78033 | 3539 | 8 | 742 | 94.8 |
| 17003 | BROCADE RING PURSE | 70405 | 69665 | 9 | 7 | 1.5 |
| 21977 | PACK OF 60 PINK PAISLEY CAKE CASES | 56230 | 56011 | 10 | 8 | 0.4 |
| 84991 | 60 TEATIME FAIRY CAKE CASES | 54206 | 53856 | 11 | 9 | 0.7 |
| 15036 | ASSORTED COLOURS SILK FAN | 44272 | 43343 | 12 | 10 | 2.0 |

## 06. Which products with real sales volume lose most of their value to returns?
`06_products_with_most_returns.sql`. SQL: JOIN, GROUP BY with HAVING, derived measures.

| stock_code | description | sales_invoices | return_invoices | gross_sales | returns | return_value_pct |
|---|---|---|---|---|---|---|
| 23166 | MEDIUM CERAMIC TOP STORAGE JAR | 247 | 10 | 81701 | -77480 | 94.8 |
| 79323W | WHITE CHERRY LIGHTS | 349 | 124 | 18049 | -6421 | 35.6 |
| 79323P | PINK CHERRY LIGHTS | 265 | 86 | 13788 | -4021 | 29.2 |
| 21735 | TWO DOOR CURIO CABINET | 262 | 37 | 11113 | -2536 | 22.8 |
| 22655 | VINTAGE RED KITCHEN CABINET | 53 | 10 | 12845 | -2321 | 18.1 |
| 22273 | FELTCRAFT DOLL MOLLY | 810 | 8 | 20192 | -3563 | 17.6 |
| 22191 | IVORY DINER WALL CLOCK | 620 | 22 | 16284 | -2704 | 16.6 |
| 47566B | TEA TIME PARTY BUNTING | 874 | 11 | 27598 | -4491 | 16.3 |
| 71477 | COLOUR GLASS. STAR T-LIGHT HOLDER | 809 | 67 | 44708 | -7164 | 16.0 |
| 20971 | PINK BLUE FELT CRAFT TRINKET BOX | 1148 | 12 | 28642 | -4113 | 14.4 |
| 22838 | 3 TIER CAKE TIN RED AND CREAM | 271 | 21 | 13281 | -1817 | 13.7 |
| 21749 | LARGE RED RETROSPOT WINDMILL | 286 | 8 | 10981 | -1382 | 12.6 |
| 22333 | RETROSPOT PARTY BAG + STICKER SET | 697 | 22 | 15651 | -1948 | 12.4 |
| 84078A | SET/4 WHITE RETRO STORAGE CUBES | 328 | 20 | 43845 | -5188 | 11.8 |
| 22992 | REVOLVER WOODEN RULER | 348 | 8 | 10380 | -1193 | 11.5 |

## 07. Which countries explain the change in net sales between the two full years?
`07_growth_by_country.sql`. SQL: CTE with parameters, conditional aggregation, contribution to the total change.

| country | dec_2009_to_nov_2010 | dec_2010_to_nov_2011 | change | change_pct | points_of_total_growth |
|---|---|---|---|---|---|
| Australia | 29360 | 136990 | 107630 | 366.6 | 1.17 |
| EIRE | 343744 | 252540 | -91203 | -26.5 | -0.99 |
| France | 111463 | 175772 | 64309 | 57.7 | 0.70 |
| Japan | 4327 | 35537 | 31210 | 721.3 | 0.34 |
| Denmark | 45313 | 17891 | -27422 | -60.5 | -0.30 |
| Norway | 6121 | 29547 | 23427 | 382.7 | 0.25 |
| Germany | 174324 | 193964 | 19640 | 11.3 | 0.21 |
| Spain | 33098 | 51522 | 18424 | 55.7 | 0.20 |
| United Kingdom | 7919400 | 7902405 | -16995 | -0.2 | -0.18 |
| Belgium | 19955 | 35383 | 15427 | 77.3 | 0.17 |
| Sweden | 49202 | 35177 | -14025 | -28.5 | -0.15 |
| Switzerland | 40435 | 52505 | 12070 | 29.9 | 0.13 |

## 08. Which products gained and lost most between the two full years?
`08_growth_by_product.sql`. SQL: FULL OUTER JOIN, UNION ALL, ROW_NUMBER from both ends.

| direction | place | stock_code | description | dec_2009_to_nov_2010 | dec_2010_to_nov_2011 | change |
|---|---|---|---|---|---|---|
| gained | 1 | 23084 | RABBIT NIGHT LIGHT | 0 | 57139 | 57139 |
| gained | 2 | 47566 | PARTY BUNTING | 48854 | 97385 | 48530 |
| gained | 3 | 23298 | SPOTTY BUNTING | 0 | 41935 | 41935 |
| gained | 4 | 22502 | PICNIC BASKET WICKER SMALL | 9447 | 51041 | 41595 |
| gained | 5 | 23203 | JUMBO BAG VINTAGE DOILY | 0 | 39642 | 39642 |
| gained | 6 | 22720 | SET OF 3 CAKE TINS PANTRY DESIGN | 0 | 36365 | 36365 |
| gained | 7 | 23284 | DOORMAT KEEP CALM AND COME IN | 0 | 35007 | 35007 |
| gained | 8 | 22960 | JAM MAKING SET WITH JARS | 1302 | 34861 | 33559 |
| lost | 1 | 85123A | WHITE HANGING HEART T-LIGHT HOLDER | 152276 | 97464 | -54811 |
| lost | 2 | 37503 | TEA TIME CAKE STAND IN GIFT BOX | 24967 | -11 | -24977 |
| lost | 3 | 21843 | RED RETROSPOT CAKE STAND | 41035 | 17748 | -23287 |
| lost | 4 | 84347 | ROTATING SILVER ANGELS T-LIGHT HLDR | 44889 | 23441 | -21447 |
| lost | 5 | 21232 | STRAWBERRY CERAMIC TRINKET BOX | 32627 | 15033 | -17595 |
| lost | 6 | 84467 | ENGLISH ROSE DESIGN QUILTED THROW | 17398 | 0 | -17398 |
| lost | 7 | 21527 | RED RETROSPOT TRADITIONAL TEAPOT | 20258 | 3496 | -16761 |
| lost | 8 | 48138 | DOORMAT UNION FLAG | 41267 | 24896 | -16371 |

## 09. How much of the sales of known customers comes from the best tenth?
`09_customer_concentration.sql`. SQL: NTILE, nested window over an aggregate.

| customers_from_best_to_last_tenth | customers | net_sales | share_pct | running_share_pct |
|---|---|---|---|---|
| 1 | 586 | 10370787 | 63.2 | 63.2 |
| 2 | 586 | 2224062 | 13.6 | 76.7 |
| 3 | 585 | 1301333 | 7.9 | 84.7 |
| 4 | 585 | 848362 | 5.2 | 89.8 |
| 5 | 585 | 588343 | 3.6 | 93.4 |
| 6 | 585 | 417421 | 2.5 | 96.0 |
| 7 | 585 | 285424 | 1.7 | 97.7 |
| 8 | 585 | 195956 | 1.2 | 98.9 |
| 9 | 585 | 124415 | 0.8 | 99.7 |
| 10 | 585 | 57235 | 0.3 | 100.0 |

## 10. How many new customers buy again in later months?
`10_cohort_retention.sql`. SQL: Pivot with FILTER over the cohort mart.

| first_purchase | customers | month_1_pct | month_2_pct | month_3_pct | month_6_pct | month_12_pct |
|---|---|---|---|---|---|---|
| 2009-12 | 951 | 35.0 | 33.3 | 42.5 | 37.6 | 37.6 |
| 2010-01 | 368 | 21.5 | 32.1 | 31.5 | 26.9 | 22.8 |
| 2010-02 | 375 | 23.5 | 22.7 | 29.3 | 19.2 | 15.2 |
| 2010-03 | 441 | 19.0 | 23.1 | 24.3 | 24.7 | 20.0 |
| 2010-04 | 294 | 19.0 | 19.0 | 16.0 | 27.6 | 14.3 |
| 2010-05 | 255 | 15.7 | 16.9 | 17.6 | 21.2 | 15.3 |
| 2010-06 | 267 | 17.6 | 18.7 | 20.6 | 12.7 | 15.0 |
| 2010-07 | 185 | 15.7 | 18.4 | 29.7 | 11.4 | 13.0 |
| 2010-08 | 163 | 19.6 | 28.8 | 32.5 | 9.8 | 14.7 |
| 2010-09 | 239 | 23.0 | 23.4 | 13.0 | 13.8 | 22.6 |
| 2010-10 | 375 | 25.9 | 14.7 | 12.5 | 13.1 | 19.2 |
| 2010-11 | 326 | 17.5 | 9.5 | 9.5 | 12.9 | 25.2 |
| 2010-12 | 76 | 9.2 | 5.3 | 9.2 | 5.3 |  |
| 2011-01 | 72 | 16.7 | 22.2 | 19.4 | 15.3 |  |
| 2011-02 | 125 | 16.0 | 16.0 | 18.4 | 16.0 |  |
| 2011-03 | 179 | 17.9 | 21.8 | 20.1 | 20.7 |  |

16 of 24 rows. All are in `10_cohort_retention.csv`.

## 11. Which groups of customers exist, and what are they worth?
`11_customer_segments.sql`. SQL: Aggregates over the RFM mart, PERCENTILE_CONT for medians.

| segment | customers | share_of_customers_pct | net_sales | share_of_sales_pct | median_days_since_purchase | median_invoices |
|---|---|---|---|---|---|---|
| Loyal and recent | 1380 | 23.6 | 11372064 | 69.3 | 17.0 | 11.0 |
| In between | 1184 | 20.2 | 2225606 | 13.6 | 95.0 | 4.0 |
| Lapsed | 2056 | 35.1 | 1136428 | 6.9 | 418.0 | 1.0 |
| Loyal but lapsing | 289 | 4.9 | 920520 | 5.6 | 323.0 | 6.0 |
| Recent | 708 | 12.1 | 680458 | 4.1 | 24.0 | 3.0 |
| New or one-time, recent | 235 | 4.0 | 78262 | 0.5 | 30.0 | 1.0 |

## 12. How many of the best customers of the first year did not buy in the last six months?
`12_lost_good_customers.sql`. SQL: NTILE over one year, LEFT JOIN to find missing activity.

| now | best_customers_of_first_year | share_pct | their_net_sales_in_first_year |
|---|---|---|---|
| no purchase in the last 183 days | 141 | 16.6 | 739577 |
| still buying | 707 | 83.4 | 5194955 |

## 13. How many return lines fit an earlier sale to the same customer, and how fast do they follow?
`13_matching_returns.sql`. SQL: LATERAL join to the latest fitting sale, PERCENTILE_CONT, interval arithmetic.

| result | return_lines | share_of_lines_pct | returned_value | median_days | within_an_hour |
|---|---|---|---|---|---|
| 1 whole line returned | 5579 | 31.0 | 540936 | 8.1 | 976 |
| 2 part of a line returned | 10334 | 57.5 | 128956 | 11.1 | 241 |
| 3 no fitting sale in the data | 1728 | 9.6 | 43118 |  | 0 |
| 4 no customer ID | 332 | 1.8 | 6647 |  | 0 |

## 14. Is the average order value typical, or driven by a few large orders?
`14_order_value_by_country.sql`. SQL: PERCENTILE_CONT next to AVG, HAVING.

| country | sales_invoices | average_order_value | median_order_value | ninetieth_percentile |
|---|---|---|---|---|
| Netherlands | 216 | 2545.25 | 657.08 | 8445.50 |
| EIRE | 581 | 1073.66 | 694.66 | 1588.75 |
| Spain | 144 | 679.29 | 364.37 | 1569.94 |
| France | 598 | 520.55 | 360.07 | 966.79 |
| Germany | 753 | 509.76 | 360.30 | 1017.12 |
| United Kingdom | 36184 | 465.85 | 296.76 | 848.79 |
| Belgium | 143 | 398.69 | 301.56 | 790.43 |

## 15. When do customers order?
`15_weekday_and_hour.sql`. SQL: Join to the calendar, EXTRACT, share within a group.

| weekday_name | sales_invoices | share_of_invoices_pct | before_noon_pct | busiest_hour | gross_sales |
|---|---|---|---|---|---|
| Monday | 6245 | 15.8 | 34.1 | 12 | 3424545 |
| Tuesday | 7147 | 18.1 | 34.6 | 12 | 3888278 |
| Wednesday | 7115 | 18.0 | 34.2 | 12 | 3384306 |
| Thursday | 8167 | 20.7 | 29.9 | 12 | 4020054 |
| Friday | 5988 | 15.2 | 39.0 | 12 | 3172707 |
| Saturday | 30 | 0.1 | 23.3 | 13 | 9803 |
| Sunday | 4824 | 12.2 | 28.5 | 12 | 1801262 |

## 16. Where did every line of the original workbook go?
`16_line_reconciliation.sql`. SQL: ROLLUP with GROUPING over the reconciliation mart.

| used_for | detail | lines | line_value |
|---|---|---|---|
| gross sales | sale / merchandise | 1015071 | 19700954.44 |
| gross sales | subtotal | 1015071 | 19700954.44 |
| kept, but not in the sales figures | accounting_adjustment / charge | 6 | -147614.08 |
| kept, but not in the sales figures | cancellation / charge | 1191 | -745610.72 |
| kept, but not in the sales figures | cancellation / uncertain | 1 | -36.60 |
| kept, but not in the sales figures | sale / charge | 4565 | 821725.40 |
| kept, but not in the sales figures | sale / uncertain | 17 | 0.02 |
| kept, but not in the sales figures | stock_adjustment / charge | 2 | 0.00 |
| kept, but not in the sales figures | stock_adjustment / merchandise | 3391 | 0.00 |
| kept, but not in the sales figures | zero_price / charge | 49 | 0.00 |
| kept, but not in the sales figures | zero_price / merchandise | 2581 | 0.00 |
| kept, but not in the sales figures | zero_price / uncertain | 1 | 0.00 |
| kept, but not in the sales figures | subtotal | 11804 | -71535.98 |
| left out: repeated days | overlap_copy / charge | 100 | -24875.06 |
| left out: repeated days | overlap_copy / merchandise | 22423 | 402363.51 |
| left out: repeated days | subtotal | 22523 | 377488.45 |

16 of 19 rows. All are in `16_line_reconciliation.csv`.
