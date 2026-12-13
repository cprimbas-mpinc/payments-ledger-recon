"""Load inputs into DuckDB and run the SQL matching pipeline."""

from __future__ import annotations

import hashlib

import duckdb

from recon import queries
from recon.generate import Dataset, period_bounds


def load(con: duckdb.DuckDBPyConnection, data: Dataset) -> None:
    con.execute(queries.SCHEMA)
    con.executemany("INSERT INTO proc_txn VALUES (?, ?, ?, ?, ?, ?, ?)", data.proc_rows)
    con.executemany("INSERT INTO gl_line VALUES (?, ?, ?, ?, ?, ?, ?)", data.gl_rows)


def run_matching(con: duckdb.DuckDBPyConnection, period: str, cfg: dict) -> None:
    start, end = period_bounds(period)
    tol = cfg["tolerances"]
    con.execute(
        """CREATE OR REPLACE TABLE params AS
           SELECT ?::DATE AS period_start, ?::DATE AS period_end, ?::DATE AS as_of,
                  ?::DECIMAL(18,2) AS fx_tol, ?::DECIMAL(18,2) AS batch_tol, ?::INTEGER AS fuzzy_days""",
        [start, end, end, tol["fx_rounding"], tol["batch_total"], tol["fuzzy_date_window_days"]],
    )
    for statement in queries.PIPELINE:
        con.execute(statement)


def inputs_hash(con: duckdb.DuckDBPyConnection) -> str:
    """SHA-256 over both input tables in a stable order, recorded in the control evidence."""
    digest = hashlib.sha256()
    for table, key in (("proc_txn", "txn_id"), ("gl_line", "gl_id")):
        for row in con.execute(f"SELECT * FROM {table} ORDER BY {key}").fetchall():
            digest.update(repr(row).encode())
    return digest.hexdigest()


def reconcile(data: Dataset, period: str, cfg: dict) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(":memory:")
    load(con, data)
    run_matching(con, period, cfg)
    return con
