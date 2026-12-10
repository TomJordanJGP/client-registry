import pandas as pd
import pytest

from load_statuses import statuses_from_sheet


def sheet(rows):
    return pd.DataFrame(rows, columns=["Jobiqo ID", "Proposed status"])


def test_labels_become_codes_whatever_the_dash_or_case():
    got = statuses_from_sheet(sheet([(1, "Active"), (2, "Dissolved - still posting"),
                                     (3, "Dissolved – still posting"), (4, "dormant"), (5, "Merged")]))
    assert got == {1: "active", 2: "dissolved_posting", 3: "dissolved_posting", 4: "dormant", 5: "merged"}


@pytest.mark.parametrize("rows", [[(1, "Active"), (1, "Dormant")], [(None, "Active")], [(1, "Retired")]])
def test_repeated_or_blank_ids_and_unknown_statuses_are_refused(rows):
    with pytest.raises(ValueError):
        statuses_from_sheet(sheet(rows))
