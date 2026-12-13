"""Exceptions CSV, markdown summary, and control evidence."""

from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from recon.controls import ControlResult


def _table(headers: list[str], rows: list[tuple]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(str(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def write_exceptions(con: duckdb.DuckDBPyConnection, out: Path) -> Path:
    path = out / "exceptions.csv"
    cur = con.execute("SELECT * FROM breaks")
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([c[0] for c in cur.description])
        writer.writerows(cur.fetchall())
    return path


def summary_markdown(con: duckdb.DuckDBPyConnection, period: str, results: list[ControlResult]) -> str:
    total, total_amt = con.execute(
        "SELECT count(*), coalesce(sum(gross_amount), 0) FROM disposition"
    ).fetchone()
    matched, matched_amt = con.execute(
        "SELECT count(*), coalesce(sum(gross_amount), 0) FROM disposition WHERE status LIKE 'MATCHED%'"
    ).fetchone()
    tiers = con.execute(
        """SELECT status, count(*), printf('%,.2f', sum(gross_amount))
           FROM disposition WHERE status LIKE 'MATCHED%' GROUP BY status ORDER BY status"""
    ).fetchall()
    cats = con.execute(
        """SELECT category, count(*), printf('%,.2f', sum(amount)), max(age_days)
           FROM breaks GROUP BY category ORDER BY sum(amount) DESC"""
    ).fetchall()
    aging = con.execute(
        """SELECT age_bucket, count(*), printf('%,.2f', sum(amount))
           FROM breaks GROUP BY age_bucket ORDER BY min(age_days)"""
    ).fetchall()
    pct = matched / total if total else 0.0
    pct_amt = float(matched_amt) / float(total_amt) if total_amt else 0.0
    overall = "PASS" if all(r.passed for r in results) else "FAIL"
    return "\n\n".join(
        [
            f"# Reconciliation summary: {period}",
            (
                f"- Processor transactions in scope: **{total:,}** (${float(total_amt):,.2f})\n"
            f"- Matched: **{matched:,}** ({pct:.2%} of count, {pct_amt:.2%} of dollars)\n"
            f"- Open breaks: **{sum(c[1] for c in cats):,}**\n"
            f"- Controls: **{overall}**"
            ),
            "## Matched by tier\n\n" + _table(["Status", "Transactions", "Gross $"], tiers),
            "## Breaks by category\n\n"
            + _table(["Category", "Items", "Value $", "Oldest (days)"], cats),
            "## Break aging (days from item date to period end)\n\n"
            + _table(["Bucket", "Items", "Value $"], aging),
            "## Controls\n\n"
            + _table(
                ["ID", "Control", "Expected", "Actual", "Result"],
                [(r.control_id, r.name, r.expected, r.actual, r.status) for r in results],
            ),
        ]
    ) + "\n"


def write_evidence(
    out: Path, period: str, results: list[ControlResult], inputs_sha256: str, config_sha256: str
) -> tuple[Path, Path]:
    run_at = datetime.now(UTC).isoformat(timespec="seconds")
    csv_path, md_path = out / "control_evidence.csv", out / "control_evidence.md"
    with csv_path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["run_at_utc", "period", "inputs_sha256", "config_sha256", "control_id", "control",
             "expected", "actual", "result"]
        )
        for r in results:
            writer.writerow(
                [run_at, period, inputs_sha256, config_sha256, r.control_id, r.name,
                 r.expected, r.actual, r.status]
            )
    md_path.write_text(
        f"# Control evidence: {period}\n\n"
        f"- Run at (UTC): {run_at}\n- Inputs SHA-256: `{inputs_sha256}`\n"
        f"- Config SHA-256: `{config_sha256}`\n\n"
        + _table(
            ["ID", "Control", "Expected", "Actual", "Result"],
            [(r.control_id, r.name, r.expected, r.actual, r.status) for r in results],
        )
        + "\n"
    )
    return csv_path, md_path
