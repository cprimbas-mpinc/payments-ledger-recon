"""Config loading: YAML overrides merged onto safe defaults."""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

DEFAULTS: dict = {
    "tolerances": {"fx_rounding": 0.02, "batch_total": 0.05, "fuzzy_date_window_days": 3},
    "controls": {"min_match_rate": 0.90, "max_ledger_duplicates": 0},
}


def load_config(path: str | Path | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    if path and Path(path).exists():
        loaded = yaml.safe_load(Path(path).read_text()) or {}
        for section, values in loaded.items():
            cfg.setdefault(section, {}).update(values or {})
    return cfg
