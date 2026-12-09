"""Build the survival dataset: one row per pool with duration, event, cause and launch traits.

Only traits known at launch (day 1) go into the model. Today's liquidity or holder count
would leak the outcome into the predictors and make the model look better than it is.
"""

from __future__ import annotations

import logging
from typing import Iterable

import numpy as np
import pandas as pd

from .client import CoinGeckoClient
from .config import DEFAULT_COHORTS, DEFAULT_RULES, CohortSpec, DeathRules
from .death import life_record
from .fetch import mint_authorities, pool_daily_history

log = logging.getLogger(__name__)

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT_MINT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"

# Traits used by the Cox model. Each is known on the token's first day.
MODEL_COVARIATES = [
    "log_day1_volume",
    "log_day1_range",
    "quote_is_stable",
    "dex_pumpswap",
    "dex_raydium",
    "dex_meteora",
    "dex_stonkfun",
    "weekend_launch",
]


def volume_band(day1_volume: float | None, spec: CohortSpec = DEFAULT_COHORTS) -> str:
    v = 0.0 if day1_volume is None or not np.isfinite(day1_volume) else day1_volume
    for name, lo, hi in spec.day1_volume_bands:
        if lo <= v < hi:
            return name
    return spec.day1_volume_bands[-1][0]


def dex_family(dex_id: str) -> str:
    d = (dex_id or "").lower()
    for family in ("pumpswap", "pump-fun", "raydium", "meteora", "orca", "stonkfun"):
        if family in d:
            return "pumpswap" if family in ("pumpswap", "pump-fun") else family
    return "other"


def add_traits(df: pd.DataFrame) -> pd.DataFrame:
    """Derive model covariates and cohort labels from raw life records."""
    out = df.copy()
    created = pd.to_datetime(out["created_at"], utc=True, errors="coerce")
    out["launch_week"] = created.dt.strftime("%G-W%V")
    out["launch_month"] = created.dt.strftime("%Y-%m")
    out["weekend_launch"] = created.dt.dayofweek.isin([5, 6]).astype(int)
    out["dex_family"] = out["dex"].map(dex_family)
    for fam in ("pumpswap", "raydium", "meteora", "stonkfun"):
        out[f"dex_{fam}"] = (out["dex_family"] == fam).astype(int)
    out["quote_is_stable"] = out["quote_mint"].isin([USDC_MINT, USDT_MINT]).astype(int)
    out["log_day1_volume"] = np.log10(out["day1_volume_usd"].fillna(0).clip(lower=0) + 1)
    out["log_day1_range"] = np.log10(out["day1_range"].fillna(0).clip(lower=0) + 1)
    out["volume_band"] = out["day1_volume_usd"].map(volume_band)
    return out


def build_lives(
    pools: pd.DataFrame,
    client: CoinGeckoClient,
    rules: DeathRules = DEFAULT_RULES,
    *,
    until_ts: int | None = None,
    with_mint_check: bool = False,
    progress_every: int = 100,
) -> pd.DataFrame:
    """Fetch each pool's history and turn it into a survival record."""
    rows = []
    for i, pool in enumerate(pools.itertuples(index=False), start=1):
        try:
            hist = pool_daily_history(client, pool.pool_address, pool.created_at, until_ts=until_ts)
            rec = life_record(hist, pool.created_at, pool.reserve_usd_now, rules)
        except Exception as exc:  # one bad pool must not stop a 6,000-pool run
            log.warning("skipping %s: %s", pool.pool_address, exc)
            continue
        row = {**pool._asdict(), **rec.__dict__}
        if with_mint_check and pool.base_mint:
            try:
                auth = mint_authorities(pool.base_mint)
                row["mint_authority_set"] = int(auth["mint_authority_set"])
                row["freeze_authority_set"] = int(auth["freeze_authority_set"])
            except Exception as exc:
                log.warning("mint check failed for %s: %s", pool.base_mint, exc)
        rows.append(row)
        if progress_every and i % progress_every == 0:
            log.info("%d / %d pools (%d API calls, %d cache hits)", i, len(pools), client.calls_made, client.cache_hits)
    lives = pd.DataFrame(rows)
    if lives.empty:
        return lives
    lives = lives[lives["days_observed"] > 0].reset_index(drop=True)
    return add_traits(lives)


def first_pool_per_token(pools: pd.DataFrame) -> pd.DataFrame:
    """One subject per token: its earliest pool, which marks the token's birth.

    Picking by today's liquidity instead would choose pools by their outcome."""
    ranked = pools.assign(_c=pd.to_datetime(pools["created_at"], utc=True, errors="coerce"))
    ranked = ranked.sort_values("_c", na_position="last").drop(columns="_c")
    return ranked.drop_duplicates("base_mint").reset_index(drop=True)


def select_columns(lives: pd.DataFrame, extra: Iterable[str] = ()) -> pd.DataFrame:
    keep = [
        "pool_address", "pool_name", "base_mint", "dex", "dex_family", "created_at",
        "launch_week", "launch_month", "volume_band", "duration_days", "event", "cause",
        "days_observed", "day1_volume_usd", *MODEL_COVARIATES, *extra,
    ]
    return lives[[c for c in dict.fromkeys(keep) if c in lives.columns]]
