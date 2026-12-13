"""Each control passes on good data and fails on the specific defect it exists to catch."""

import pytest

from recon import controls, engine
from recon.cli import main
from tests.conftest import PERIOD


def by_id(results):
    return {r.control_id: r for r in results}


def test_all_controls_pass_on_clean_data(clean, cfg):
    results = controls.run_controls(engine.reconcile(clean, PERIOD, cfg), cfg)
    assert all(r.passed for r in results)
    controls.enforce(results)


def test_completeness_controls_catch_join_fan_out(clean, cfg):
    # A second batch-level ledger line for one wallet batch fans out the tier 2 join.
    line = next(g for g in clean.gl_rows if g[1] == "WALLET" and g[2] == "1200-CLEARING")
    clean.gl_rows.append(("JLDUP", *line[1:]))
    res = by_id(controls.run_controls(engine.reconcile(clean, PERIOD, cfg), cfg))
    assert not res["C01"].passed and not res["C02"].passed


def test_source_unique_key_control_fails_on_duplicate_txn_id(clean, cfg):
    clean.proc_rows.append(clean.proc_rows[0])
    res = by_id(controls.run_controls(engine.reconcile(clean, PERIOD, cfg), cfg))
    assert not res["C03"].passed


def test_match_rate_control_uses_configured_floor(con, cfg):
    assert controls.match_rate(con, cfg).passed
    strict = {**cfg, "controls": {**cfg["controls"], "min_match_rate": 0.999}}
    assert not controls.match_rate(con, strict).passed


def test_ledger_duplicate_control_fails_on_injected_duplicates(con, cfg):
    assert not controls.ledger_duplicates(con, cfg).passed
    lenient = {**cfg, "controls": {**cfg["controls"], "max_ledger_duplicates": 10}}
    assert controls.ledger_duplicates(con, lenient).passed


def test_breaks_classified_control(con):
    assert controls.breaks_classified(con).passed


def test_enforce_raises_and_names_the_failed_control(con, cfg):
    with pytest.raises(controls.ControlFailure) as exc:
        controls.enforce(controls.run_controls(con, cfg))
    assert "C05" in str(exc.value)


def test_cli_writes_reports_and_exits_nonzero_on_control_failure(tmp_path):
    assert main(["run", "--period", PERIOD, "--out", str(tmp_path)]) == 2
    for name in ("exceptions.csv", "summary.md", "control_evidence.csv", "control_evidence.md"):
        assert (tmp_path / name).stat().st_size > 0
    evidence = (tmp_path / "control_evidence.csv").read_text()
    assert "inputs_sha256" in evidence and "FAIL" in evidence and "PASS" in evidence


def test_cli_exits_zero_on_clean_data(tmp_path):
    assert main(["run", "--period", PERIOD, "--out", str(tmp_path), "--clean"]) == 0


def test_inputs_hash_changes_when_inputs_change(clean, cfg):
    before = engine.inputs_hash(engine.reconcile(clean, PERIOD, cfg))
    clean.gl_rows.pop()
    assert engine.inputs_hash(engine.reconcile(clean, PERIOD, cfg)) != before
