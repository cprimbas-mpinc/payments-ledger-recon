import pytest

from recon import engine
from recon.config import load_config
from recon.generate import generate

PERIOD = "2026-11"


@pytest.fixture(scope="session")
def cfg():
    return load_config(None)


@pytest.fixture(scope="session")
def data():
    return generate(PERIOD, seed=42)


@pytest.fixture(scope="session")
def con(data, cfg):
    return engine.reconcile(data, PERIOD, cfg)


@pytest.fixture()
def clean():
    return generate(PERIOD, seed=7, inject_breaks=False)


def ids(con, category):
    rows = con.execute("SELECT item_id FROM breaks WHERE category = ?", [category]).fetchall()
    return {r[0] for r in rows}
