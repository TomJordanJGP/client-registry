import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))


@pytest.fixture(scope="session")
def bqds():
    """(client, dataset name) for a fresh registry dataset, deleted after the test run."""
    import create_dataset
    from registry import bq, config

    cl = bq.client()
    name = f"client_registry_test_{uuid.uuid4().hex[:8]}"
    create_dataset.build(cl, name)
    yield cl, name
    cl.delete_dataset(config.ds(name), delete_contents=True, not_found_ok=True)
