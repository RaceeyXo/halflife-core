"""The birth registry: every pool captured while young, kept with when it was first seen.

Megafilter forgets dead pools within days, so the registry, not Megafilter, is the record
of who was born. It is a folder of part files, one per capture run, holding only the pools
that run saw first. Part files never change once written, so several capture sources (this
machine, a GitHub Actions runner) can each add theirs and the folders merge by copying.
A pool keeps its first sighting: its earliest discovery, at its youngest age.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config

DEFAULT_PATH = config.DATA_DIR / "registry"
_DTYPES = {"pool_address": str, "base_mint": str, "quote_mint": str}
# A birth record holds identity and timing only: on-chain facts plus when we saw the pool.
# Market figures at capture (liquidity, FDV, volume) are not used by the study, which reads
# each token's history later, and leaving them out keeps the registry free to publish.
COLUMNS = [
    "pool_address", "pool_name", "dex", "base_mint", "quote_mint",
    "created_at", "discovered_at", "age_hours_at_capture",
]


def _parts(path: Path) -> list[Path]:
    if path.is_file():  # a single-file registry, as written before part files
        return [path]
    if not path.is_dir():
        return []
    return sorted([*path.glob("*.csv"), *path.glob("*.csv.gz")])


def load(path: Path = DEFAULT_PATH) -> pd.DataFrame:
    parts = _parts(Path(path))
    frames = [pd.read_csv(p, dtype=_DTYPES) for p in parts]
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    # Overlapping runs and sources see the same pool; the first sighting wins.
    if "discovered_at" in df:
        df = df.assign(_seen=pd.to_datetime(df["discovered_at"], utc=True, errors="coerce"))
        df = df.sort_values("_seen", kind="stable", na_position="last").drop(columns="_seen")
    return df.drop_duplicates("pool_address", keep="first").reset_index(drop=True)


def append(captured: pd.DataFrame, path: Path = DEFAULT_PATH, source: str = "local") -> tuple[int, int]:
    """Write the pools not already in the registry as a new part file.
    Returns (new pools, registry size)."""
    path = Path(path)
    known_df = load(path)
    known = set(known_df.get("pool_address", pd.Series(dtype=str)))
    if captured.empty:
        return 0, len(known)
    new = captured[~captured["pool_address"].isin(known)]
    new = new[[c for c in COLUMNS if c in new.columns]]
    if not new.empty:
        path.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        part = path / f"{stamp}-{source}-{uuid.uuid4().hex[:6]}.csv.gz"
        new.to_csv(part, index=False, compression="gzip", lineterminator="\n")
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
