"""Seeded synthetic data: processor settlements, GL journal lines, and injected breaks.

Everything here is fabricated. The generator returns a manifest of the breaks it injected
so tests can assert the engine finds exactly those items and nothing else.
"""

from __future__ import annotations

import calendar
import random
from dataclasses import dataclass, field
from datetime import date, timedelta

CLEARING = "1200-CLEARING"
FEES = "6100-FEES"
PROCESSORS = ("CARD", "WALLET", "BNPL")  # WALLET is booked to the ledger at payout/batch level


@dataclass
class Dataset:
    proc_rows: list[tuple]
    gl_rows: list[tuple]
    manifest: dict[str, set[str]] = field(default_factory=dict)


def period_bounds(period: str) -> tuple[date, date]:
    year, month = (int(p) for p in period.split("-"))
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def generate(period: str, seed: int = 42, inject_breaks: bool = True) -> Dataset:
    rng = random.Random(seed)
    start, end = period_bounds(period)
    proc: list[dict] = []
    for day in range(28):
        d = start + timedelta(days=day)
        for p in PROCESSORS:
            for i in range(rng.randint(5, 9)):
                gross = round(rng.uniform(5, 400), 2)
                proc.append(
                    {
                        "txn_id": f"{p}-{d:%Y%m%d}-{i:03d}",
                        "processor": p,
                        "batch_id": f"{p}-B{d:%Y%m%d}",
                        "settle_date": d,
                        "currency": "EUR" if p == "BNPL" and i % 4 == 0 else "USD",
                        "gross": gross,
                        "fee": round(gross * 0.029 + 0.30, 2),
                    }
                )

    gl: list[dict] = []
    seq = iter(range(1, 10**7))

    def post(processor, account, txn_ref, batch_ref, posting_date, amount):
        gl.append(
            {
                "gl_id": f"JL{next(seq):07d}",
                "processor": processor,
                "account": account,
                "txn_ref": txn_ref,
                "batch_ref": batch_ref,
                "posting_date": posting_date,
                "amount": round(amount, 2),
            }
        )

    batches: dict[str, list[dict]] = {}
    for t in proc:
        batches.setdefault(t["batch_id"], []).append(t)
        if t["processor"] != "WALLET":
            post(t["processor"], CLEARING, t["txn_id"], t["batch_id"], t["settle_date"], t["gross"])
    for batch_id, txns in batches.items():
        first = txns[0]
        if first["processor"] == "WALLET":
            total = sum(t["gross"] for t in txns)
            post("WALLET", CLEARING, None, batch_id, first["settle_date"], total)
        post(first["processor"], FEES, None, batch_id, first["settle_date"], sum(t["fee"] for t in txns))

    manifest: dict[str, set[str]] = {
        k: set()
        for k in (
            "MISSING_IN_LEDGER",
            "MISSING_AT_PROCESSOR",
            "AMOUNT_MISMATCH",
            "DUPLICATE_IN_LEDGER",
            "TIMING",
            "FEE_NOT_BOOKED",
            "FX_ROUNDING",
            "FUZZY_MATCHED",
            "BATCH_WITHIN_TOLERANCE",
        )
    }
    if inject_breaks:
        by_ref = {g["txn_ref"]: g for g in gl if g["txn_ref"]}
        card = [t for t in proc if t["processor"] == "CARD"]
        picks = rng.sample(card, 18)
        for t in picks[0:5]:  # never booked
            gl.remove(by_ref[t["txn_id"]])
            manifest["MISSING_IN_LEDGER"].add(t["txn_id"])
        for t in picks[5:8]:  # booked at the wrong amount
            by_ref[t["txn_id"]]["amount"] = round(t["gross"] + 5.00, 2)
            manifest["AMOUNT_MISMATCH"].add(t["txn_id"])
        for t in picks[8:11]:  # booked twice
            post("CARD", CLEARING, t["txn_id"], t["batch_id"], t["settle_date"], t["gross"])
            manifest["DUPLICATE_IN_LEDGER"].add(gl[-1]["gl_id"])
        for t in picks[11:14]:  # booked in the following period
            by_ref[t["txn_id"]]["posting_date"] = end + timedelta(days=2)
            manifest["TIMING"].add(t["txn_id"])
        for t in picks[14:18]:  # manual journal with no reference: only amount + date to go on
            g = by_ref[t["txn_id"]]
            g["txn_ref"], g["batch_ref"] = None, None
            g["posting_date"] = t["settle_date"] + timedelta(days=1)
            manifest["FUZZY_MATCHED"].add(t["txn_id"])
        for t in rng.sample([t for t in proc if t["currency"] == "EUR"], 3):
            by_ref[t["txn_id"]]["amount"] = round(t["gross"] + 0.01, 2)
            manifest["FX_ROUNDING"].add(t["txn_id"])
        for n in range(3):  # ledger entries the processor never reported
            post("CARD", CLEARING, f"ORPHAN-{n:03d}", None, start + timedelta(days=5 + n), 9001.11 + n)
            manifest["MISSING_AT_PROCESSOR"].add(gl[-1]["gl_id"])
        card_batches = sorted({t["batch_id"] for t in card})
        for batch_id in rng.sample(card_batches, 2):
            gl[:] = [g for g in gl if not (g["account"] == FEES and g["batch_ref"] == batch_id)]
            manifest["FEE_NOT_BOOKED"].add(batch_id)
        wallet_lines = [g for g in gl if g["processor"] == "WALLET" and g["account"] == CLEARING]
        off, near = rng.sample(wallet_lines, 2)
        off["amount"] = round(off["amount"] - 25.00, 2)
        manifest["AMOUNT_MISMATCH"].add(off["batch_ref"])
        near["amount"] = round(near["amount"] + 0.03, 2)
        manifest["BATCH_WITHIN_TOLERANCE"].add(near["batch_ref"])

    return Dataset(
        proc_rows=[tuple(t.values()) for t in proc],
        gl_rows=[tuple(g.values()) for g in gl],
        manifest=manifest,
    )
