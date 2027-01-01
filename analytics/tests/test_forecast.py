"""The forecasts use only the past, and the errors are calculated correctly."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from analytics import forecast as fc


def made_up(weeks=104, seed=1):
    generator = np.random.default_rng(seed)
    season = 200 + 80 * np.sin(np.arange(weeks) * 2 * np.pi / 52)
    values = season * generator.uniform(0.8, 1.2, weeks)
    values[[3, 55]] = 0  # closed at Christmas
    return pd.Series(values, index=pd.date_range("2009-12-07", periods=weeks, freq="7D"))


ALL = {**fc.METHODS, "Ridge": fc.ridge}


def test_later_weeks_never_change_a_forecast():
    sales = made_up()
    changed = sales.copy()
    changed.iloc[80:] *= 50
    for origin in (70, 75, 80):
        before = fc.run(sales, range(origin, origin + 1), ALL)["forecast"]
        after = fc.run(changed, range(origin, origin + 1), ALL)["forecast"]
        np.testing.assert_allclose(before, after)
    assert not np.allclose(fc.run(sales, range(81, 82), ALL)["forecast"], fc.run(changed, range(81, 82), ALL)["forecast"])


def test_the_choice_does_not_see_the_test(monkeypatch, capsys):
    sales, seen = made_up(), []
    original = fc.choose
    monkeypatch.setattr(fc, "connect", lambda reader: __import__("contextlib").nullcontext())
    monkeypatch.setattr(fc, "weekly_sales", lambda conn: sales)
    monkeypatch.setattr(fc, "choose", lambda part: seen.append(len(part)) or original(part))
    assert fc.main([]) == 0
    assert seen == [92] and "Test" not in capsys.readouterr().out


def test_simple_methods_by_hand():
    past = np.arange(1.0, 61.0)  # 60 weeks: 1, 2, ... 60
    assert fc.last_week(past).tolist() == [60] * 4
    assert fc.average_of_four_weeks(past).tolist() == [58.5] * 4
    assert fc.same_week_last_year(past).tolist() == [9, 10, 11, 12]  # week 61 - 52 = 9
    # Weeks 53 to 60 sum to 452, weeks 1 to 8 to 36.
    np.testing.assert_allclose(fc.last_year_adjusted(past), np.array([9, 10, 11, 12]) * 452 / 36)


def test_ridge_finds_constant_growth():
    year = made_up().to_numpy()[:52]
    past = np.concatenate([year, year * 1.1])[:90]
    np.testing.assert_allclose(fc.ridge(past), year[38:42] * 1.1)
    assert all(np.isfinite(method(made_up().to_numpy()[:70])).all() for method in ALL.values())


def test_errors_by_hand():
    rows = pd.DataFrame({"method": "x", "forecast": [110.0, 80.0, 50.0], "actual": [100.0, 100.0, 0.0]})
    found = fc.errors(rows).loc["x"]
    assert found["mae"] == pytest.approx(80 / 3) and found["wape"] == pytest.approx(0.4) and found["bias"] == pytest.approx(40 / 3)
