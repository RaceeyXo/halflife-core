"""Run the full study on a survival dataset and export JSON for the site, Graveyard and
Mortician.

Validation is out-of-time: the model is fitted on tokens born earlier and scored on
tokens born later, so the calibration plot shows how it does on tokens it has not seen.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import DEFAULT_RULES, DeathRules
from .dataset import MODEL_COVARIATES
from .survival import (
    CoxResult,
    calibration_table,
    concordance_index,
    cox_ph,
    kaplan_meier,
    logrank_test,
)

HORIZONS = (1, 3, 7, 30, 90)


def _finite(x: float) -> float | None:
    return float(x) if x is not None and np.isfinite(x) else None


def _clean(obj: Any) -> Any:
    """Make results JSON-safe: NaN and infinity become null, numpy types become Python."""
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        return float(obj) if np.isfinite(obj) else None
    return obj


def km_summary(df: pd.DataFrame, horizons=HORIZONS, max_points: int = 400) -> dict[str, Any]:
    km = kaplan_meier(df["duration_days"], df["event"])
    curve = km.to_frame()
    if len(curve) > max_points:  # thin the curve for the site, keep the ends
        keep = np.unique(np.linspace(0, len(curve) - 1, max_points).round().astype(int))
        curve = curve.iloc[keep]
    med_lo, med_hi = km.median_ci()
    # Kaplan-Meier says nothing past the longest follow-up; a horizon beyond it is
    # reported as unknown rather than as the last value carried forward.
    max_follow_up = float(df["duration_days"].max())
    return {
        "n": km.n,
        "deaths": km.n_events,
        "censored": km.n - km.n_events,
        "max_follow_up_days": max_follow_up,
        "median_days": _finite(km.median()),
        "median_ci": [_finite(med_lo), _finite(med_hi)],
        "survival_at": {
            str(h): (
                {"s": km.at(h), "lower": km.ci_at(h)[0], "upper": km.ci_at(h)[1]}
                if h <= max_follow_up
                else {"s": None, "lower": None, "upper": None}
            )
            for h in horizons
        },
        "curve": curve[["t", "survival", "lower", "upper", "at_risk"]].round(5).to_dict("records"),
    }


def by_group(df: pd.DataFrame, col: str, min_n: int = 30) -> dict[str, Any]:
    counts = df[col].value_counts()
    keep = counts[counts >= min_n].index
    sub = df[df[col].isin(keep)]
    out: dict[str, Any] = {
        "groups": {str(g): km_summary(grp) for g, grp in sub.groupby(col)},
    }
    if len(keep) >= 2:
        lr = logrank_test(sub["duration_days"], sub["event"], sub[col])
        out["logrank"] = {"statistic": lr.statistic, "df": lr.df, "p_value": lr.p_value}
    return out


def causes_of_death(df: pd.DataFrame, bins=(0, 1, 3, 7, 14, 30, 60, 90, 180, 10_000)) -> list[dict]:
    dead = df[df["event"] == 1].copy()
    if dead.empty:
        return []
    labels = [f"{a}-{b}" for a, b in zip(bins[:-1], bins[1:])]
    dead["age_bin"] = pd.cut(dead["duration_days"], bins=list(bins), labels=labels, right=False)
    table = dead.pivot_table(index="age_bin", columns="cause", values="event", aggfunc="count", observed=False).fillna(0)
    return [{"age_days": str(idx), **{k: int(v) for k, v in row.items()}} for idx, row in table.iterrows()]


def time_split(df: pd.DataFrame, train_share: float = 0.7) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Older tokens train the model, newer ones test it."""
    created = pd.to_datetime(df["created_at"], utc=True, errors="coerce")
    cut = created.quantile(train_share)
    return df[created <= cut], df[created > cut]


def cox_payload(cox: CoxResult) -> dict[str, Any]:
    s = cox.summary.reset_index().rename(columns={"index": "trait"})
    return {
        "n": cox.n,
        "deaths": cox.n_events,
        "converged": cox.converged,
        "traits": s.replace([np.inf, -np.inf], np.nan).round(6).to_dict("records"),
        "model": {  # enough to score any token without refitting
            "covariates": cox.covariates,
            "coef": cox.coef.tolist(),
            "mean": cox.mean.tolist(),
            "baseline_times": cox.baseline_times.tolist(),
            "baseline_cumhaz": cox.baseline_cumhaz.tolist(),
        },
    }


def run_study(
    lives: pd.DataFrame,
    rules: DeathRules = DEFAULT_RULES,
    covariates: list[str] | None = None,
    calibration_horizon: float = 7.0,
) -> dict[str, Any]:
    covariates = [c for c in (covariates or MODEL_COVARIATES) if c in lives.columns and lives[c].nunique() > 1]
    result: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data_attribution": "Data by CoinGecko API",
        "rules": rules.__dict__,
        "overall": km_summary(lives),
        "by_dex": by_group(lives, "dex_family"),
        "by_volume_band": by_group(lives, "volume_band"),
        "by_launch_week": by_group(lives, "launch_week"),
        "causes_of_death": causes_of_death(lives),
    }

    if covariates:
        result["cox_all"] = cox_payload(cox_ph(lives, "duration_days", "event", covariates))
        train, test = time_split(lives)
        if len(train) >= 50 and len(test) >= 50 and test["event"].sum() >= 10:
            cox = cox_ph(train, "duration_days", "event", covariates)
            X_test = test[covariates].to_numpy(dtype=float)
            risk = np.log(cox._partial_hazard(X_test))
            pred = cox.survival_at(X_test, calibration_horizon)
            result["validation"] = {
                "train_n": len(train),
                "test_n": len(test),
                "c_index_test": concordance_index(test["duration_days"], risk, test["event"]),
                "horizon_days": calibration_horizon,
                "calibration": calibration_table(pred, test["duration_days"], test["event"], calibration_horizon).round(4).to_dict("records"),
            }
    return result


def write_outputs(result: dict[str, Any], lives: pd.DataFrame, out_dir: Path) -> dict[str, str]:
    """Write study.json, model.json and lives.csv, and return their SHA-256 hashes.
    The study hash is what goes into the weekly Solana Memo attestation."""
    out_dir.mkdir(parents=True, exist_ok=True)
    study = json.dumps(_clean(result), indent=2, default=str, allow_nan=False)
    (out_dir / "study.json").write_text(study)
    if "cox_all" in result:
        (out_dir / "model.json").write_text(json.dumps(result["cox_all"]["model"]))
    lives.to_csv(out_dir / "lives.csv", index=False)
    return {name: hashlib.sha256((out_dir / name).read_bytes()).hexdigest() for name in ("study.json", "lives.csv")}
