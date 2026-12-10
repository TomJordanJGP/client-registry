import pytest

from registry import bq, config

pytestmark = pytest.mark.bq


def test_dataset_has_tables_lock_row_and_starting_lists(bqds):
    cl, ds = bqds
    import create_dataset
    create_dataset.build(cl, ds)                       # a rerun must not add anything twice
    for table in ("client_list", "client_mapping", "client_details", "change_log"):
        assert bq.count(cl, ds, table) == 0
    assert bq.count(cl, ds, "write_lock") == 1
    assert bq.count(cl, ds, "capture_methods") == len(config.STARTING_CAPTURE_METHODS)
    assert bq.count(cl, ds, "output_feeds") == len(config.STARTING_OUTPUT_FEEDS)
