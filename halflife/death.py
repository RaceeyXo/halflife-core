"""Turn a pool's daily history into one survival record: how long it lived, whether it died,
and what killed it.

Time zero is the pool's creation day. A token still alive at the last observed day is
right-censored: it counts as alive for the days observed and no more.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import DEFAULT_RULES, DeathRules


@dataclass
class LifeRecord:
    duration_days: float  # days from birth to death, or to the last observed day if censored
    event: int  # 1 = died, 0 = still alive at the data cut-off (censored)
    cause: str | None  # "fade", "collapse", "rug", "drained", "stillborn" or None
    birth_date: pd.Timestamp | None
    death_date: pd.Timestamp | None
    days_observed: int
    peak_close: float | None
    day1_volume_usd: float | None
    day1_range: float | None  # (high - low) / low on day 1, a launch-volatility trait


def _first_quiet_run(volume: np.ndarray, threshold: float, run: int) -> int | None:
    """Index where the first run of `run` consecutive days with volume < threshold starts."""
    quiet = volume < threshold
    count = 0
    for i, q in enumerate(quiet):
        count = count + 1 if q else 0
        if count == run:
            return i - run + 1
    return None


def _first_collapse(close: np.ndarray, fraction: float) -> int | None:
    """Index of the first day the close is at or below `fraction` of the running peak."""
    valid = np.where(np.isfinite(close) & (close > 0), close, np.nan)
    if np.all(np.isnan(valid)):
        return None
    peak = np.fmax.accumulate(np.nan_to_num(valid, nan=0.0))
    hit = np.where((peak > 0) & (valid <= fraction * peak))[0]
    return int(hit[0]) if hit.size else None


def life_record(
    history: pd.DataFrame,
    created_at: str | pd.Timestamp | None = None,
    reserve_usd_now: float | None = None,
    rules: DeathRules = DEFAULT_RULES,
) -> LifeRecord:
    """Apply the death rules to one pool's daily history (columns: date, high, low, close,
    volume_usd). The earliest rule to fire sets the death day."""
    if history is None or history.empty:
        return LifeRecord(0.0, 0, None, None, None, 0, None, None, None)

    h = history.sort_values("date").reset_index(drop=True)
    birth = pd.Timestamp(created_at).tz_convert("UTC").normalize() if created_at else h["date"].iloc[0]
    if birth.tzinfo is None:
        birth = birth.tz_localize("UTC")
    h = h[h["date"] >= birth].reset_index(drop=True)
    if h.empty:
        return LifeRecord(0.0, 0, None, birth, None, 0, None, None, None)

    day_index = ((h["date"] - birth).dt.days).to_numpy()
    volume = h["volume_usd"].fillna(0.0).to_numpy(dtype=float)
    close = h["close"].to_numpy(dtype=float)
    n_obs = int(day_index[-1]) + 1

    candidates: list[tuple[int, str]] = []

    fade = _first_quiet_run(volume, rules.min_daily_volume_usd, rules.quiet_days)
    if fade is not None:
        candidates.append((fade, "fade"))

    collapse = _first_collapse(close, rules.collapse_fraction)
    if collapse is not None:
        prev = close[collapse - 1] if collapse > 0 else np.nan
        one_day = (prev - close[collapse]) / prev if prev and prev > 0 else 0.0
        candidates.append((collapse, "rug" if one_day >= rules.rug_one_day_drop else "collapse"))

    if not candidates and reserve_usd_now is not None and reserve_usd_now < rules.min_liquidity_usd:
        active = np.where(volume >= rules.min_daily_volume_usd)[0]
        drained_at = int(active[-1]) + 1 if active.size else 0
        drained_at = min(drained_at, len(h) - 1)
        candidates.append((drained_at, "drained"))

    peak = float(np.nanmax(close)) if np.isfinite(close).any() else None
    d1 = h.iloc[0]
    d1_range = (
        float((d1["high"] - d1["low"]) / d1["low"])
        if "high" in h and "low" in h and d1["low"] and d1["low"] > 0
        else None
    )

    if candidates:
        idx, cause = min(candidates, key=lambda c: c[0])
        # A token that never traded the minimum daily volume before it died never really
        # launched. Same death day; its own cause, so abandoned launches are not read as
        # rugs or drains.
        if not (volume[: idx + 1] >= rules.min_daily_volume_usd).any():
            cause = "stillborn"
        death_day = int(day_index[idx])
        # A token that dies on its first day lived a fraction of a day, not zero.
        duration = max(float(death_day), 0.5)
        return LifeRecord(
            duration, 1, cause, birth, birth + pd.Timedelta(days=death_day), n_obs,
            peak, float(volume[0]), d1_range,
        )
    return LifeRecord(float(n_obs), 0, None, birth, None, n_obs, peak, float(volume[0]), d1_range)
