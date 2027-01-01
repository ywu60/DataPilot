"""Forecast weekly gross sales four weeks ahead and measure the errors.

Usage: python -m analytics.forecast [--test] [--output FOLDER]

The rules were fixed before the first run:
* Target: gross product sales of whole weeks (Monday to Sunday), as recorded, in pounds.
* Each forecast starts at the end of a week and covers the next four. It uses nothing later.
* The last 12 weeks are the test. Settings and the model are chosen on earlier weeks only, by the
  mean absolute error. Without --test, the test weeks are not even read.
* All methods are reported for the test, also if the chosen one is not the best there.
"""

from __future__ import annotations

import argparse
import json
import sys
import warnings
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from analytics.ingestion.load import LoadError, connect

ROOT = Path(__file__).resolve().parents[1]
HORIZON, YEAR, TEST_WEEKS, FIRST_ORIGIN = 4, 52, 12, 68
Method = Callable[[np.ndarray], np.ndarray]


def weekly_sales(conn: psycopg.Connection) -> pd.Series:
    """Gross sales of every whole week. Weeks without sales count as zero."""
    rows = conn.execute("""
        SELECT d.week_start, coalesce(sum(s.gross_sales), 0)::float
        FROM mart.dim_date d LEFT JOIN mart.mart_sales_daily s USING (date_day)
        GROUP BY d.week_start HAVING count(DISTINCT d.date_day) = 7 AND bool_and(d.is_observed) ORDER BY 1""").fetchall()
    return pd.Series([value for _, value in rows], index=pd.DatetimeIndex([week for week, _ in rows], name="week"))


# Each method gets the weeks up to the origin and returns the next four.

def last_week(past: np.ndarray) -> np.ndarray:
    return np.full(HORIZON, past[-1])


def average_of_four_weeks(past: np.ndarray) -> np.ndarray:
    return np.full(HORIZON, past[-4:].mean())


def same_week_last_year(past: np.ndarray) -> np.ndarray:
    return past[len(past) - YEAR:][:HORIZON].copy()


def last_year_adjusted(past: np.ndarray, weeks: int = 8) -> np.ndarray:
    """Last year's weeks, times the growth of the last ``weeks`` weeks against the year before."""
    before = past[-weeks - YEAR:-YEAR].sum()
    return same_week_last_year(past) * (past[-weeks:].sum() / before if before else 1)


def smoothing(past: np.ndarray) -> np.ndarray:
    """Exponential smoothing with a damped trend. Two years are too short for a yearly season."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fitted = ExponentialSmoothing(past, trend="add", damped_trend=True, initialization_method="estimated").fit()
    return np.maximum(fitted.forecast(HORIZON), 0)


def ridge(past: np.ndarray, strength: float = 1.0) -> np.ndarray:
    """Ridge regression of the growth against last year on the growth of recent weeks.

    The growth is log(week / same week last year). Weeks with zero sales (Christmas) are left out.
    One model for each distance, trained only on pairs whose target is already known.
    """
    growth = np.full(len(past), np.nan)
    valid = (past[YEAR:] > 0) & (past[:-YEAR] > 0)
    growth[YEAR:][valid] = np.log(past[YEAR:][valid] / past[:-YEAR][valid])

    def features(origin: int) -> list[float]:
        recent = growth[max(YEAR, origin - 8):origin]
        recent = recent[~np.isnan(recent)]
        return [recent[-1], recent[-4:].mean(), recent.mean()] if len(recent) else [np.nan] * 3

    result = same_week_last_year(past)
    now = np.array(features(len(past)))
    for step in range(HORIZON):
        rows = [(features(origin), growth[origin + step]) for origin in range(YEAR + 1, len(past) - step)]
        rows = [(x, y) for x, y in rows if not np.isnan([*x, y]).any()]
        x, y = np.array([x for x, _ in rows]), np.array([y for _, y in rows])
        mean, spread = x.mean(axis=0), x.std(axis=0)
        spread[spread == 0] = 1
        scaled = (x - mean) / spread
        weights = np.linalg.solve(scaled.T @ scaled + strength * len(y) * np.eye(3), scaled.T @ (y - y.mean()))
        result[step] *= np.exp(y.mean() + (now - mean) / spread @ weights)
    return result


METHODS: dict[str, Method] = {
    "Last week": last_week,
    "Average of four weeks": average_of_four_weeks,
    "Same week last year": same_week_last_year,
    "Last year, adjusted for growth": last_year_adjusted,
    "Exponential smoothing": smoothing,
}
STRENGTHS = (0.1, 1.0, 10.0)
SIMPLE = ("Last week", "Average of four weeks", "Same week last year")


def run(sales: pd.Series, origins: range, methods: dict[str, Method]) -> pd.DataFrame:
    """Every forecast of every method, with the value that really followed."""
    values, rows = sales.to_numpy(), []
    for origin in origins:
        for name, method in methods.items():
            for step, forecast in enumerate(method(values[:origin].copy())):
                rows.append((name, sales.index[origin - 1], sales.index[origin + step], step + 1, forecast, values[origin + step]))
    return pd.DataFrame(rows, columns=["method", "last_known_week", "week", "weeks_ahead", "forecast", "actual"])


def errors(forecasts: pd.DataFrame) -> pd.DataFrame:
    """Mean absolute error in pounds, the same as a share of sales (WAPE), and the mean error."""
    difference = forecasts["forecast"] - forecasts["actual"]
    table = forecasts.assign(absolute=difference.abs(), difference=difference).groupby("method", sort=False).agg(
        forecasts=("actual", "size"), mae=("absolute", "mean"), total=("absolute", "sum"), actual=("actual", "sum"), bias=("difference", "mean"))
    table["wape"] = table["total"] / table["actual"]
    return table[["forecasts", "mae", "wape", "bias"]].sort_values("mae")


def choose(sales: pd.Series) -> tuple[dict[str, Method], str, pd.DataFrame]:
    """Pick the strength of the ridge regression and then the method, without the test weeks."""
    origins = range(FIRST_ORIGIN, len(sales) - HORIZON + 1)
    variants = {f"Ridge regression ({strength:g})": (lambda past, s=strength: ridge(past, s)) for strength in STRENGTHS}
    best = errors(run(sales, origins, variants)).index[0]
    methods = {**METHODS, best: variants[best]}
    forecasts = run(sales, origins, methods)
    return methods, str(errors(forecasts).index[0]), forecasts


def band(forecasts: pd.DataFrame, method: str) -> tuple[float, float]:
    """The middle 80% of actual / forecast in the earlier weeks."""
    rows = forecasts[(forecasts["method"] == method) & (forecasts["forecast"] > 0)]
    low, high = np.quantile(rows["actual"] / rows["forecast"], [0.1, 0.9])
    return float(low), float(high)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analytics.forecast", description=__doc__.split("\n")[0])
    parser.add_argument("--test", action="store_true", help="also measure the last 12 weeks")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/forecast")
    options = parser.parse_args(arguments)
    try:
        with connect(reader=True) as conn:
            sales = weekly_sales(conn)
    except (LoadError, psycopg.Error) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    earlier = sales.iloc[:-TEST_WEEKS]
    methods, chosen, development = choose(earlier)
    print(f"{len(sales)} whole weeks. Earlier weeks until {earlier.index[-1].date()}, chosen: {chosen}")
    print(errors(development).round(3).to_string())
    if not options.test:
        return 0

    test = run(sales, range(len(earlier), len(sales) - HORIZON + 1), methods)
    low, high = band(development, chosen)
    picked = test[test["method"] == chosen]
    inside = ((picked["actual"] >= low * picked["forecast"]) & (picked["actual"] <= high * picked["forecast"])).mean()
    result = errors(test)
    best_simple = result.loc[list(SIMPLE), "mae"].idxmin()
    future = methods[chosen](sales.to_numpy())
    weeks = pd.date_range(sales.index[-1] + pd.Timedelta(weeks=1), periods=HORIZON, freq="7D")

    options.output.mkdir(parents=True, exist_ok=True)
    pd.concat([development.assign(part="earlier"), test.assign(part="test")]).round({"forecast": 2, "actual": 2}).to_csv(
        options.output / "forecasts.csv", index=False)
    pd.DataFrame({"week": weeks, "forecast": future, "low": low * future, "high": high * future}).round(
        {"forecast": 2, "low": 2, "high": 2}).to_csv(options.output / "next_weeks.csv", index=False)
    table = lambda frame: {name: {key: round(float(value), 4) for key, value in row.items()} for name, row in frame.iterrows()}
    summary = {
        "target": "gross product sales per week, GBP", "weeks": len(sales), "horizon_weeks": HORIZON,
        "first_week": str(sales.index[0].date()), "test_from": str(sales.index[-TEST_WEEKS].date()), "test_to": str(sales.index[-1].date()),
        "chosen_on_earlier_weeks": chosen, "earlier": table(errors(development)), "test": table(result),
        "test_by_weeks_ahead": {str(step): table(errors(rows)) for step, rows in test.groupby("weeks_ahead")},
        "best_simple_method_in_test": best_simple,
        "change_of_mae_against_best_simple": round(float(result.loc[chosen, "mae"] / result.loc[best_simple, "mae"] - 1), 4),
        "change_of_mae_against_last_week": round(float(result.loc[chosen, "mae"] / result.loc["Last week", "mae"] - 1), 4),
        "band": {"low": round(low, 4), "high": round(high, 4), "share_of_test_inside": round(float(inside), 4)},
    }
    (options.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("\nTest\n" + result.round(3).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
