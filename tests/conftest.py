import shutil

import duckdb
import pytest

from siteproof.data import build


@pytest.fixture(scope="session")
def shop(tmp_path_factory):
    return build(tmp_path_factory.mktemp("data") / "shop.duckdb", seed=7)


@pytest.fixture()
def con(shop, tmp_path):
    # A copy, because DuckDB won't open one file twice in a process with different safety settings.
    connection = duckdb.connect(str(shutil.copy(shop, tmp_path / "copy.duckdb")), read_only=True)
    yield connection
    connection.close()
