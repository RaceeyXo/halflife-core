"""Synthetic token lives drawn from a known Cox model, for tests and for building the site
before real data arrives. Never present these numbers as findings."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .dataset import add_traits

# The true effects the fit should recover (log hazard ratios).
TRUE_COEF = {
    "log_day1_volume": -0.45,  # more day-1 volume, longer life
    "log_day1_range": 0.60,  # wild day-1 swings, shorter life
    "quote_is_stable": -0.30,
    "dex_pumpswap": 0.50,
    "dex_raydium": 0.10,
    "dex_meteora": -0.20,
    "dex_stonkfun": -0.40,  # illustrative only; real effect comes from the fit
    "weekend_launch": 0.15,
}


def synthetic_lives(n: int = 3000, seed: int = 7, study_days: int = 120) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    end = pd.Timestamp("2026-12-01", tz="UTC")
    created = end - pd.to_timedelta(rng.uniform(1, study_days, n), unit="D")
    dex = rng.choice(["pumpswap", "raydium", "meteora", "orca", "stonkfun"], n, p=[0.53, 0.25, 0.12, 0.06, 0.04])
    stable = rng.random(n) < 0.12
    day1_volume = 10 ** rng.normal(4.0, 0.9, n)
    day1_range = np.abs(rng.lognormal(0.0, 0.8, n))

    df = pd.DataFrame(
        {
            "pool_address": [f"SYNTH{i:06d}" for i in range(n)],
            "pool_name": [f"SYN{i} / SOL" for i in range(n)],
            "base_mint": [f"MINT{i:06d}" for i in range(n)],
            "quote_mint": np.where(
                stable, "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "So11111111111111111111111111111111111111112"
            ),
            "dex": dex,
            "created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "day1_volume_usd": day1_volume,
            "day1_range": day1_range,
        }
    )
    df = add_traits(df)

    # Weibull baseline with shape < 1: the hazard is highest right after launch.
    shape, scale = 0.7, 12.0
    eta = sum(df[c].to_numpy() * b for c, b in TRUE_COEF.items())
    eta = eta - eta.mean()
    u = rng.random(n)
    death_time = scale * (-np.log(u) / np.exp(eta)) ** (1 / shape)
    follow_up = ((end - pd.to_datetime(df["created_at"], utc=True)).dt.total_seconds() / 86400).to_numpy()

    died = death_time <= follow_up
    df["duration_days"] = np.round(np.where(died, np.maximum(death_time, 0.5), follow_up), 1)
    df["event"] = died.astype(int)
    df["days_observed"] = np.ceil(follow_up).astype(int)
    cause = rng.choice(["fade", "collapse", "rug"], n, p=[0.55, 0.25, 0.20])
    cause = np.where((df["duration_days"] < 2) & (rng.random(n) < 0.6), "rug", cause)
    df["cause"] = np.where(died, cause, None)
    return df
