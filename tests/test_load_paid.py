from datetime import date

import pandas as pd
import pytest

from load_paid import COLUMNS, plan

TODAY = date(2026, 12, 14)


def sheet(rows):
    return pd.DataFrame(rows, columns=list(COLUMNS), dtype=str)


def test_plan_sets_tier_from_the_end_date_and_keeps_blanks_blank():
    p = plan(sheet([("1", "Organisation", "2026-04-01", "2027-03-31"),
                    ("2", "organisation", "2026-06-01", "2026-11-30"),
                    ("3", None, None, None),
                    ("4", "advert", "2026-01-01", "2026-12-14")]), TODAY)
    assert p[1] == {"tier": "paid", "paid_basis": "organisation", "paid_from": date(2026, 4, 1),
                    "paid_until": date(2027, 3, 31)}
    assert p[2]["tier"] == "organic" and p[2]["paid_until"] == date(2026, 11, 30)    # ended: dates kept
    assert p[3] == {"tier": "paid", "paid_basis": None, "paid_from": None, "paid_until": None}
    assert p[4]["tier"] == "paid"                                                     # its last day is today


def test_plan_refuses_a_repeated_id():
    with pytest.raises(ValueError, match="more than once"):
        plan(sheet([("1", "organisation", None, None), ("1", "advert", None, None)]), TODAY)
