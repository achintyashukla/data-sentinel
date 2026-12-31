import duckdb
import pytest

from datasentinel.synth import build_warehouse


@pytest.fixture(scope="session")
def make_db(tmp_path_factory):
    root = tmp_path_factory.mktemp("wh")
    cache = {}

    def _make(scenario=None, seed=1):
        key = (scenario, seed)
        if key not in cache:
            path = root / f"{scenario or 'healthy'}_{seed}.duckdb"
            sc = build_warehouse(path, scenario, seed=seed)
            cache[key] = (path, sc)
        path, sc = cache[key]
        return duckdb.connect(str(path), read_only=True), sc

    return _make
