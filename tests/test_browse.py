import pandas as pd

from views.browse import search_rows


def test_search_is_plain_text_any_column_any_case():
    df = pd.DataFrame({"name": ["St. Mary (Havering)", "Fife Council", None], "id": [1, 22, 3]})
    assert search_rows(df, "mary (hav").index.tolist() == [0]       # brackets are not a pattern
    assert search_rows(df, "22").index.tolist() == [1]               # numbers searched too
    assert search_rows(df, "  ").equals(df)
    assert search_rows(df, ".").index.tolist() == [0]
