import duckdb
import pytest

from siteproof.data import build


@pytest.fixture(scope="session")
def shop(tmp_path_factory):
    return build(tmp_path_factory.mktemp("data") / "shop.duckdb", seed=7)


@pytest.fixture()
def con(shop):
    connection = duckdb.connect(str(shop), read_only=True)
    yield connection
    connection.close()
