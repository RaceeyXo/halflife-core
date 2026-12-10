"""The birth registry: every pool captured while young, kept with when it was first seen.

Megafilter forgets dead pools within days, so the registry, not Megafilter, is the record
of who was born. Captures append to it; a pool keeps its first capture (youngest age).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd

from . import config

DEFAULT_PATH = config.DATA_DIR / "registry.csv"


def load(path: Path = DEFAULT_PATH) -> pd.DataFrame:
    path = Path(path)
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_csv(path, dtype={"pool_address": str, "base_mint": str, "quote_mint": str})
    # Overlapping capture runs can append the same pool twice; the first sighting wins.
    return df.drop_duplicates("pool_address", keep="first").reset_index(drop=True)


def append(captured: pd.DataFrame, path: Path = DEFAULT_PATH) -> tuple[int, int]:
    """Add pools not already in the registry. Returns (new pools, registry size)."""
    path = Path(path)
    if captured.empty:
        return 0, len(load(path))
    known = set(load(path).get("pool_address", pd.Series(dtype=str)))
    new = captured[~captured["pool_address"].isin(known)]
    if not new.empty:
        path.parent.mkdir(parents=True, exist_ok=True)
        new.to_csv(path, mode="a", header=not path.exists(), index=False)
    return len(new), len(known) + len(new)


def in_sample(key: str, fraction: float) -> bool:
    """Deterministic, outcome-blind sampling by hash, so the same tokens are followed on
    every rerun and the choice cannot depend on how a token turned out."""
    if fraction >= 1:
        return True
    h = int(hashlib.sha256(str(key).encode()).hexdigest()[:12], 16)
    return h / 16**12 < fraction


def study_pools(
    registry: pd.DataFrame, max_capture_age_hours: float, sample_fraction: float
) -> pd.DataFrame:
    """All registry pools of the tokens eligible for follow-up. A token is eligible when its
    earliest pool (its launch) was captured young enough that Megafilter had not yet
    dropped any of its cohort, and its mint falls in the hash sample. Deciding per token,
    not per pool, keeps a young graduation pool from standing in for an old token's birth."""
    if registry.empty:
        return registry
    created = pd.to_datetime(registry["created_at"], utc=True, errors="coerce")
    launch = registry.assign(_c=created).sort_values("_c").drop_duplicates("base_mint")
    ok = launch[
        (launch["age_hours_at_capture"] <= max_capture_age_hours)
        & launch["base_mint"].map(lambda m: in_sample(m, sample_fraction))
    ]["base_mint"]
    return registry[registry["base_mint"].isin(set(ok))].reset_index(drop=True)
