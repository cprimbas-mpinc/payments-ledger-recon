"""Each injected break category is found, exactly, and nothing else is flagged."""

import pytest

from recon import engine
from recon.generate import generate
from tests.conftest import PERIOD, ids

CATEGORIES = [
    "MISSING_IN_LEDGER",
    "MISSING_AT_PROCESSOR",
    "AMOUNT_MISMATCH",
    "DUPLICATE_IN_LEDGER",
    "TIMING",
    "FEE_NOT_BOOKED",
    "FX_ROUNDING",
]


@pytest.mark.parametrize("category", CATEGORIES)
def test_category_matches_injected_manifest(con, data, category):
    assert data.manifest[category], "generator should inject at least one"
    assert ids(con, category) == data.manifest[category]


def test_no_unexpected_categories(con):
    found = {r[0] for r in con.execute("SELECT DISTINCT category FROM breaks").fetchall()}
    assert found == set(CATEGORIES)


def test_generator_is_deterministic():
    a, b = generate(PERIOD, seed=42), generate(PERIOD, seed=42)
    assert a.proc_rows == b.proc_rows and a.gl_rows == b.gl_rows
    assert generate(PERIOD, seed=43).proc_rows != a.proc_rows


def test_clean_data_matches_fully(clean, cfg):
    con = engine.reconcile(clean, PERIOD, cfg)
    assert con.execute("SELECT count(*) FROM breaks").fetchone()[0] == 0
    unmatched = "SELECT count(*) FROM disposition WHERE status NOT LIKE 'MATCHED%'"
    assert con.execute(unmatched).fetchone()[0] == 0


def test_tier3_fuzzy_matches_unreferenced_journals(con, data):
    rows = con.execute("SELECT txn_id FROM disposition WHERE status = 'MATCHED_FUZZY'").fetchall()
    assert {r[0] for r in rows} == data.manifest["FUZZY_MATCHED"]


def test_tier3_is_one_to_one(con):
    n, txns, lines = con.execute(
        "SELECT count(*), count(DISTINCT txn_id), count(DISTINCT gl_id) FROM t3"
    ).fetchone()
    assert n == txns == lines


def test_tier2_batch_within_tolerance_is_matched(con, data):
    (batch,) = data.manifest["BATCH_WITHIN_TOLERANCE"]
    outcome, variance = con.execute(
        "SELECT outcome, variance FROM t2 WHERE batch_id = ?", [batch]
    ).fetchone()
    assert outcome == "MATCHED" and float(variance) == pytest.approx(0.03)


def test_tier2_tolerance_comes_from_config(data, cfg):
    strict = {**cfg, "tolerances": {**cfg["tolerances"], "batch_total": 0.0}}
    con = engine.reconcile(data, PERIOD, strict)
    (batch,) = data.manifest["BATCH_WITHIN_TOLERANCE"]
    assert batch in ids(con, "AMOUNT_MISMATCH")


def test_fx_variance_on_usd_is_an_amount_mismatch(clean, cfg):
    gl = [list(g) for g in clean.gl_rows]
    usd_ids = {p[0] for p in clean.proc_rows if p[4] == "USD" and p[1] == "CARD"}
    target = next(g for g in gl if g[3] in usd_ids)
    target[6] = round(target[6] + 0.01, 2)
    clean.gl_rows = [tuple(g) for g in gl]
    con = engine.reconcile(clean, PERIOD, cfg)
    assert ids(con, "AMOUNT_MISMATCH") == {target[3]} and not ids(con, "FX_ROUNDING")


def test_every_break_has_reason_code_and_age(con):
    bad = con.execute(
        "SELECT count(*) FROM breaks WHERE reason_code IS NULL OR age_days IS NULL OR amount <= 0"
    ).fetchone()[0]
    assert bad == 0
