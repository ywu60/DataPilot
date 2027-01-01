"""A small workbook whose results can be checked by hand."""

from __future__ import annotations

from datetime import datetime

import openpyxl

from analytics.ingestion.source import HEADERS

NOV, DEC, LATE = datetime(2010, 11, 30, 9, 0), datetime(2010, 12, 1, 8, 26), datetime(2011, 12, 9, 9, 15)
MUG, TWICE = ("85123A", "MUG"), (536366, 22086, "LAMP", 1, DEC, 2.0, None, "France")
FIRST = [
    (489434, *MUG, 10, NOV, 2.55, 13085, "United Kingdom"),           # sale, 25.50
    (489434, *MUG, 10, NOV, 2.55, 13085, "United Kingdom"),           # equal line: kept, flagged
    ("C489435", *MUG, -4, NOV, 2.55, 13085, "United Kingdom"),        # return, -10.20
    (489436, "POST", "POSTAGE", 1, NOV, 18, None, "Unspecified"),     # charge, 18.00, no customer
    ("A489437", "B", "Adjust bad debt", 1, NOV, -100.5, None, "United Kingdom"),
    (489438, 22086, None, -3, NOV, 0, None, "United Kingdom"),        # lost stock
    (536365, "85123a ", "MUG", 2, DEC, 2.55, 17850, "United Kingdom"),  # also in the second sheet
    TWICE, TWICE,                                                       # twice in both sheets
]
SECOND = [
    (536365, "85123a ", "MUG", 2, DEC, 2.55, 17850, "United Kingdom"),  # sale, 5.10
    TWICE, TWICE,                                                       # sales, 2.00 each
    (536367, 22087, "BAG", 5, LATE, 0, 17850, "United Kingdom"),        # free
    (536368, "PADS", "PADS", 1, LATE, 0.001, 17850, "United Kingdom"),  # sale, 0.001, uncertain
    (536369, 23843, "BIRDIE", 80995, LATE, 2.08, 16446, "United Kingdom"),  # 168,469.60
    ("C536370", 23843, "BIRDIE", -80995, LATE, 2.08, 16446, "United Kingdom"),
]


def workbook(path, first=FIRST, second=SECOND, headers=HEADERS):
    book = openpyxl.Workbook()
    for sheet, rows in ((book.active, first), (book.create_sheet(), second)):
        for row in (headers, *rows):
            sheet.append(row)
    book.save(path)
    return path
