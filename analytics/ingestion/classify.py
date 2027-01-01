"""Give every line exactly one status, one item type and any number of quality flags.

Nothing is removed here. Lines that should not count as sales stay, with the reason.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pandas as pd

STOCK_CODES = Path(__file__).resolve().parents[1] / "stock_codes.csv"

# The first status that fits is used, in this order.
STATUSES = {
    "overlap_copy": "The same line is also in the second sheet, which covers these days again",
    "accounting_adjustment": "Invoice number starts with A: bad debt, not a sale",
    "cancellation": "Invoice number starts with C: a return or a cancelled order",
    "stock_adjustment": "Price zero and negative quantity: damaged, lost or found stock",
    "zero_price": "Price zero and positive quantity: nothing was charged",
    "sale": "Positive quantity and positive price on a normal invoice",
    "unclassified": "None of the above. Must be empty",
}
FLAGS = {
    "missing_customer": "No customer ID",
    "missing_description": "No description",
    "repeated_line": "Another line of the same invoice is completely equal. Kept: the source does not say it is an error",
    "extreme_quantity": "1,000 units or more, in either direction",
    "unspecified_country": "Country is “Unspecified” or “European Community”",
    "untidy_stock_code": "Stock code has spaces or small letters",
    "sub_penny_price": "Price has a fraction of a penny",
    "positive_cancellation": "Cancellation with a positive quantity",
}
_LINE = ["invoice", "stock_code", "description", "quantity", "invoiced_at", "price_milli", "customer_id", "country"]


def classify(lines: pd.DataFrame) -> pd.DataFrame:
    lines = lines.copy()
    lines["value_milli"] = lines["quantity"] * lines["price_milli"]
    lines["copy_of_row"] = _overlap(lines)
    price, quantity = lines["price_milli"], lines["quantity"]
    copy, letter = lines["copy_of_row"].notna(), lines["invoice"].str[0].str.upper()

    status = pd.Series("unclassified", index=lines.index)
    # Written from the last rule to the first, so that earlier ones win.
    status[(price > 0) & (quantity > 0)] = "sale"
    status[(price == 0) & (quantity > 0)] = "zero_price"
    status[(price == 0) & (quantity < 0)] = "stock_adjustment"
    status[letter == "C"] = "cancellation"
    status[letter == "A"] = "accounting_adjustment"
    status[copy] = "overlap_copy"
    lines["status"] = status

    code = lines["stock_code"].str.strip().str.upper()
    lines["item_type"] = "uncertain"
    lines.loc[code.str.fullmatch(r"\d{5}[A-Z]{0,2}|(?:DCGS|SP)\w+"), "item_type"] = "merchandise"
    with STOCK_CODES.open(encoding="utf-8", newline="") as file:
        known = {row["stock_code"]: row["item_type"] for row in csv.DictReader(file)}
    lines["item_type"] = code.map(known).fillna(lines["item_type"]).astype(str)

    lines["missing_customer"] = lines["customer_id"].isna()
    lines["missing_description"] = lines["description"].fillna("").str.strip() == ""
    lines["repeated_line"] = lines[~copy].duplicated(_LINE).reindex(lines.index, fill_value=False)
    lines["extreme_quantity"] = quantity.abs() >= 1000
    lines["unspecified_country"] = lines["country"].isin(["Unspecified", "European Community"])
    lines["untidy_stock_code"] = code != lines["stock_code"]
    lines["sub_penny_price"] = price % 10 != 0
    lines["positive_cancellation"] = (letter == "C") & (quantity > 0)
    return lines


def overlap_period(lines: pd.DataFrame) -> pd.Series:
    """Lines of the first sheet on or after the first day of the second sheet."""
    second = lines.loc[lines["sheet_id"] == 2, "invoiced_at"]
    return (lines["sheet_id"] == 1) & (lines["invoiced_at"] >= second.min().normalize())


def _overlap(lines: pd.DataFrame) -> pd.Series:
    """For each repeated line of the first sheet, the row of its partner in the second.

    Every line needs its own equal partner: if a line is there twice, it must be there twice in
    the other sheet too. Lines without a partner are not marked, and so are never lost.
    """
    first, second = lines[overlap_period(lines)], lines[lines["sheet_id"] == 2]
    keys = [*_LINE, "nth"]
    first = first.assign(nth=first.groupby(_LINE, dropna=False).cumcount())
    second = second.assign(nth=second.groupby(_LINE, dropna=False).cumcount())
    found = first.reset_index().merge(second[[*keys, "source_row"]], on=keys, how="inner", suffixes=("", "_second"))
    return found.set_index("index")["source_row_second"].reindex(lines.index).astype("Int64")
