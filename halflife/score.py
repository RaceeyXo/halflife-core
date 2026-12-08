"""Score a live token from a saved model.json, without refitting. This is the function the
site's token lookup, Graveyard and Mortician all call."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass
class SavedModel:
    covariates: list[str]
    coef: np.ndarray
    mean: np.ndarray
    baseline_times: np.ndarray
    baseline_cumhaz: np.ndarray

    @classmethod
    def load(cls, path: str | Path) -> "SavedModel":
        m = json.loads(Path(path).read_text())
        return cls(
            m["covariates"],
            np.asarray(m["coef"], float),
            np.asarray(m["mean"], float),
            np.asarray(m["baseline_times"], float),
            np.asarray(m["baseline_cumhaz"], float),
        )

    def _H(self, t: float) -> float:
        idx = np.searchsorted(self.baseline_times, t, side="right") - 1
        return float(self.baseline_cumhaz[idx]) if idx >= 0 else 0.0

    def relative_risk(self, traits: dict[str, float]) -> float:
        """How many times faster than an average token this one dies (hazard ratio)."""
        x = np.array([float(traits[c]) for c in self.covariates])
        return float(np.exp((x - self.mean) @ self.coef))

    def survival_score(self, traits: dict[str, float], age_days: float, horizon_days: float = 30) -> dict:
        """P(alive in `horizon_days` | alive now at `age_days`, traits).

        Beyond the last observed death time the baseline is flat, so long horizons on old
        tokens are optimistic; `extrapolated` flags that case.
        """
        rr = self.relative_risk(traits)
        p = float(np.exp(-(self._H(age_days + horizon_days) - self._H(age_days)) * rr))
        return {
            "age_days": age_days,
            "horizon_days": horizon_days,
            "p_alive": p,
            "relative_risk": rr,
            "extrapolated": bool(age_days + horizon_days > self.baseline_times[-1]),
        }


def status_label(p_alive_30d: float, is_dead: bool) -> str:
    """Graveyard's three states. Only 'dead' tokens are ever offered for burning."""
    if is_dead:
        return "dead"
    if p_alive_30d < 0.25:
        return "critical"  # critical, not dead: never offered for burning
    return "alive"
