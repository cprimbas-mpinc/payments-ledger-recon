"""CLI: python -m recon run --period 2026-11 --out reports/"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from recon import controls, engine, report
from recon.config import load_config
from recon.generate import generate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="recon")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="generate synthetic data, reconcile, run controls, report")
    run.add_argument("--period", required=True, help="accounting period, YYYY-MM")
    run.add_argument("--out", default="reports", help="output directory")
    run.add_argument("--config", default="config/recon.yml")
    run.add_argument("--seed", type=int, default=42)
    run.add_argument("--clean", action="store_true", help="generate data with no injected breaks")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    data = generate(args.period, seed=args.seed, inject_breaks=not args.clean)
    con = engine.reconcile(data, args.period, cfg)
    results = controls.run_controls(con, cfg)

    report.write_exceptions(con, out)
    summary = report.summary_markdown(con, args.period, results)
    (out / "summary.md").write_text(summary)
    config_hash = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()
    report.write_evidence(out, args.period, results, engine.inputs_hash(con), config_hash)
    print(summary)

    try:
        controls.enforce(results)
    except controls.ControlFailure as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0
