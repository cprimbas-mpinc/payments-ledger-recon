"""Controls over the reconciliation itself. A failed control raises; it is never just logged."""

from __future__ import annotations

from dataclasses import dataclass

import duckdb


@dataclass(frozen=True)
class ControlResult:
    control_id: str
    name: str
    passed: bool
    expected: str
    actual: str

    @property
    def status(self) -> str:
        return "PASS" if self.passed else "FAIL"


class ControlFailure(RuntimeError):
    def __init__(self, failed: list[ControlResult]):
        self.failed = failed
        super().__init__("Control failure: " + "; ".join(f"{c.control_id} {c.name}" for c in failed))


def _one(con: duckdb.DuckDBPyConnection, sql: str):
    return con.execute(sql).fetchone()[0]


def completeness_count(con) -> ControlResult:
    """Every in-scope processor transaction lands in the disposition exactly once."""
    src = _one(con, "SELECT count(*) FROM src")
    rows = _one(con, "SELECT count(*) FROM disposition")
    distinct = _one(con, "SELECT count(DISTINCT txn_id) FROM disposition")
    return ControlResult(
        "C01", "Completeness: record count ties source to recon",
        src == rows == distinct, f"{src} source rows", f"{rows} rows / {distinct} distinct",
    )


def completeness_amount(con) -> ControlResult:
    """Dollar total in equals dollar total dispositioned (catches join fan-out and drops)."""
    src = _one(con, "SELECT coalesce(sum(gross_amount), 0) FROM src")
    out = _one(con, "SELECT coalesce(sum(gross_amount), 0) FROM disposition")
    return ControlResult(
        "C02", "Completeness: gross amount ties source to recon", src == out, f"{src}", f"{out}"
    )


def source_unique_keys(con) -> ControlResult:
    dupes = _one(
        con,
        "SELECT count(*) FROM (SELECT txn_id FROM proc_txn GROUP BY txn_id HAVING count(*) > 1)",
    )
    return ControlResult(
        "C03", "Validity: processor transaction IDs are unique", dupes == 0,
        "0 duplicated IDs", f"{dupes} duplicated IDs",
    )


def match_rate(con, cfg: dict) -> ControlResult:
    floor = float(cfg["controls"]["min_match_rate"])
    total = _one(con, "SELECT count(*) FROM disposition")
    matched = _one(con, "SELECT count(*) FROM disposition WHERE status LIKE 'MATCHED%'")
    rate = matched / total if total else 0.0
    return ControlResult(
        "C04", "Threshold: match rate at or above configured floor", rate >= floor,
        f">= {floor:.2%}", f"{rate:.2%}",
    )


def ledger_duplicates(con, cfg: dict) -> ControlResult:
    limit = int(cfg["controls"]["max_ledger_duplicates"])
    n = _one(con, "SELECT count(*) FROM breaks WHERE category = 'DUPLICATE_IN_LEDGER'")
    return ControlResult(
        "C05", "No duplicate ledger postings above configured limit", n <= limit,
        f"<= {limit}", f"{n}",
    )


def breaks_classified(con) -> ControlResult:
    n = _one(con, "SELECT count(*) FROM breaks WHERE category IS NULL OR reason_code IS NULL")
    return ControlResult(
        "C06", "Every break carries a category and reason code", n == 0,
        "0 unclassified", f"{n} unclassified",
    )


def run_controls(con: duckdb.DuckDBPyConnection, cfg: dict) -> list[ControlResult]:
    return [
        completeness_count(con),
        completeness_amount(con),
        source_unique_keys(con),
        match_rate(con, cfg),
        ledger_duplicates(con, cfg),
        breaks_classified(con),
    ]


def enforce(results: list[ControlResult]) -> None:
    failed = [r for r in results if not r.passed]
    if failed:
        raise ControlFailure(failed)
