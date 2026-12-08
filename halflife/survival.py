"""Survival analysis in plain numpy and scipy: Kaplan-Meier with Greenwood confidence
bands, the log-rank test, the Cox proportional-hazards model (Breslow ties), predicted
and conditional survival, calibration and Harrell's concordance index.

Written without `lifelines` so it runs anywhere numpy and scipy do. The tests check it
against hand-worked examples.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import stats

Z95 = 1.959963984540054


# ---------------------------------------------------------------------------- Kaplan-Meier
@dataclass
class KMResult:
    timeline: np.ndarray  # distinct event times
    survival: np.ndarray  # S(t) just after each time
    lower: np.ndarray  # 95% CI, log(-log) transform
    upper: np.ndarray
    at_risk: np.ndarray
    events: np.ndarray
    n: int
    n_events: int

    def at(self, t: float) -> float:
        """S(t): survival probability at time t (step function, right-continuous)."""
        idx = np.searchsorted(self.timeline, t, side="right") - 1
        return 1.0 if idx < 0 else float(self.survival[idx])

    def ci_at(self, t: float) -> tuple[float, float]:
        idx = np.searchsorted(self.timeline, t, side="right") - 1
        return (1.0, 1.0) if idx < 0 else (float(self.lower[idx]), float(self.upper[idx]))

    def median(self) -> float:
        """First time S(t) <= 0.5; inf when the curve never gets there."""
        hit = np.where(self.survival <= 0.5)[0]
        return float(self.timeline[hit[0]]) if hit.size else float("inf")

    def median_ci(self) -> tuple[float, float]:
        """95% CI for the median (Brookmeyer-Crowley style: where the band crosses 0.5)."""
        lo = np.where(self.lower <= 0.5)[0]
        hi = np.where(self.upper <= 0.5)[0]
        return (
            float(self.timeline[lo[0]]) if lo.size else float("inf"),
            float(self.timeline[hi[0]]) if hi.size else float("inf"),
        )

    def to_frame(self) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "t": self.timeline,
                "survival": self.survival,
                "lower": self.lower,
                "upper": self.upper,
                "at_risk": self.at_risk,
                "events": self.events,
            }
        )


def kaplan_meier(durations, events, alpha: float = 0.05) -> KMResult:
    t = np.asarray(durations, dtype=float)
    e = np.asarray(events, dtype=int)
    if t.size == 0:
        raise ValueError("no subjects")
    times = np.unique(t[e == 1])
    at_risk = np.array([(t >= s).sum() for s in times], dtype=float)
    d = np.array([((t == s) & (e == 1)).sum() for s in times], dtype=float)
    factors = 1.0 - d / at_risk
    surv = np.cumprod(factors)

    z = stats.norm.ppf(1 - alpha / 2)
    with np.errstate(divide="ignore", invalid="ignore"):
        greenwood = np.cumsum(d / (at_risk * (at_risk - d)))
        log_s = np.log(surv)
        se_theta = np.sqrt(greenwood) / np.abs(log_s)
        lower = surv ** np.exp(z * se_theta)
        upper = surv ** np.exp(-z * se_theta)
    # Where S = 1 or S = 0 the transform is undefined: the band collapses to the point.
    lower = np.where(np.isfinite(lower), lower, surv)
    upper = np.where(np.isfinite(upper), upper, surv)
    return KMResult(times, surv, lower, upper, at_risk, d, int(t.size), int(e.sum()))


# ---------------------------------------------------------------------------- log-rank
@dataclass
class LogRankResult:
    statistic: float
    df: int
    p_value: float
    observed: dict
    expected: dict


def logrank_test(durations, events, groups) -> LogRankResult:
    """k-sample log-rank test of equal survival across groups."""
    t = np.asarray(durations, dtype=float)
    e = np.asarray(events, dtype=int)
    g = np.asarray(groups)
    labels = list(pd.unique(g))
    k = len(labels)
    if k < 2:
        raise ValueError("need at least two groups")
    O = np.zeros(k)
    E = np.zeros(k)
    V = np.zeros((k, k))
    for s in np.unique(t[e == 1]):
        at_risk = t >= s
        n = at_risk.sum()
        died = (t == s) & (e == 1)
        d = died.sum()
        nj = np.array([(at_risk & (g == lab)).sum() for lab in labels], dtype=float)
        dj = np.array([(died & (g == lab)).sum() for lab in labels], dtype=float)
        O += dj
        E += d * nj / n
        if n > 1:
            c = d * (n - d) / (n - 1) / n
            V += c * (np.diag(nj) - np.outer(nj, nj) / n)
    diff = (O - E)[:-1]
    stat = float(diff @ np.linalg.pinv(V[:-1, :-1]) @ diff)
    df = k - 1
    return LogRankResult(
        stat, df, float(stats.chi2.sf(stat, df)),
        dict(zip(map(str, labels), O.tolist())), dict(zip(map(str, labels), E.tolist())),
    )


# ---------------------------------------------------------------------------- Cox PH
@dataclass
class CoxResult:
    covariates: list[str]
    coef: np.ndarray  # on the original covariate scale
    se: np.ndarray
    mean: np.ndarray
    baseline_times: np.ndarray
    baseline_cumhaz: np.ndarray  # Breslow estimate at the covariate means
    log_likelihood: float
    n: int
    n_events: int
    converged: bool
    iterations: int
    penalizer: float = 0.0
    summary: pd.DataFrame = field(default_factory=pd.DataFrame)

    def _partial_hazard(self, X) -> np.ndarray:
        X = np.atleast_2d(np.asarray(X, dtype=float))
        return np.exp((X - self.mean) @ self.coef)

    def cumulative_hazard_at(self, t) -> np.ndarray:
        t = np.atleast_1d(np.asarray(t, dtype=float))
        idx = np.searchsorted(self.baseline_times, t, side="right") - 1
        return np.where(idx >= 0, self.baseline_cumhaz[np.clip(idx, 0, None)], 0.0)

    def survival_at(self, X, t: float) -> np.ndarray:
        """S(t | x) for each row of X."""
        return np.exp(-self.cumulative_hazard_at(t)[0] * self._partial_hazard(X))

    def conditional_survival(self, X, age, horizon: float) -> np.ndarray:
        """P(alive at age + horizon | alive at age, x): the live survival score."""
        age = np.atleast_1d(np.asarray(age, dtype=float))
        ph = self._partial_hazard(X)
        h_now = self.cumulative_hazard_at(age)
        h_later = self.cumulative_hazard_at(age + horizon)
        return np.exp(-(h_later - h_now) * ph)


def cox_ph(
    df: pd.DataFrame,
    duration_col: str,
    event_col: str,
    covariates: list[str],
    *,
    penalizer: float = 1e-4,
    max_iter: int = 50,
    tol: float = 1e-9,
) -> CoxResult:
    """Cox proportional-hazards model, Breslow tie handling, fitted by Newton-Raphson.

    Covariates are standardised for the fit and coefficients are reported on the original
    scale. A small ridge penalty keeps the fit finite when a trait perfectly separates
    outcomes in a small sample.
    """
    data = df[[duration_col, event_col, *covariates]].dropna()
    t = data[duration_col].to_numpy(dtype=float)
    e = data[event_col].to_numpy(dtype=int)
    X = data[covariates].to_numpy(dtype=float)
    n, p = X.shape
    mean = X.mean(axis=0)
    sd = X.std(axis=0)
    sd[sd == 0] = 1.0
    Z = (X - mean) / sd

    order = np.argsort(-t, kind="mergesort")  # longest first: cumsums give risk sets
    t_s, e_s, Z_s = t[order], e[order], Z[order]
    event_times = np.unique(t_s[e_s == 1])
    # Last index (in descending order) of each event time = end of its risk set.
    last_idx = np.searchsorted(-t_s, -event_times, side="right") - 1

    def loglik_grad_hess(beta):
        eta = Z_s @ beta
        w = np.exp(eta - eta.max())
        S0 = np.cumsum(w)
        S1 = np.cumsum(w[:, None] * Z_s, axis=0)
        S2 = np.cumsum(w[:, None, None] * Z_s[:, :, None] * Z_s[:, None, :], axis=0)
        ll, grad, hess = 0.0, np.zeros(p), np.zeros((p, p))
        for s, j in zip(event_times, last_idx):
            mask = (t_s == s) & (e_s == 1)
            d = mask.sum()
            zbar = S1[j] / S0[j]
            ll += eta[mask].sum() - d * (np.log(S0[j]) + eta.max())
            grad += Z_s[mask].sum(axis=0) - d * zbar
            hess -= d * (S2[j] / S0[j] - np.outer(zbar, zbar))
        ll -= 0.5 * penalizer * beta @ beta
        grad -= penalizer * beta
        hess -= penalizer * np.eye(p)
        return ll, grad, hess

    beta = np.zeros(p)
    ll, grad, hess = loglik_grad_hess(beta)
    converged, it = False, 0
    for it in range(1, max_iter + 1):
        step = np.linalg.solve(hess, grad)
        new_beta = beta - step
        new_ll, new_grad, new_hess = loglik_grad_hess(new_beta)
        halvings = 0
        while new_ll < ll - 1e-12 and halvings < 20:  # step halving keeps the ascent stable
            step /= 2
            new_beta = beta - step
            new_ll, new_grad, new_hess = loglik_grad_hess(new_beta)
            halvings += 1
        beta, ll, grad, hess = new_beta, new_ll, new_grad, new_hess
        if np.abs(step).max() < tol or abs(grad).max() < tol:
            converged = True
            break

    cov_std = np.linalg.inv(-hess)
    coef = beta / sd
    se = np.sqrt(np.diag(cov_std)) / sd

    # Breslow baseline cumulative hazard at the covariate means.
    w = np.exp(Z_s @ beta)
    S0 = np.cumsum(w)
    d_at = np.array([((t_s == s) & (e_s == 1)).sum() for s in event_times])
    cumhaz = np.cumsum(d_at / S0[last_idx])

    zval = coef / se
    pval = 2 * stats.norm.sf(np.abs(zval))
    summary = pd.DataFrame(
        {
            "coef": coef,
            "se": se,
            "hazard_ratio": np.exp(coef),
            "hr_lower_95": np.exp(coef - Z95 * se),
            "hr_upper_95": np.exp(coef + Z95 * se),
            "z": zval,
            "p": pval,
        },
        index=covariates,
    )
    return CoxResult(
        covariates, coef, se, mean, event_times, cumhaz, float(ll), n, int(e.sum()),
        converged, it, penalizer, summary,
    )


# ---------------------------------------------------------------------------- validation
def concordance_index(durations, risk_scores, events) -> float:
    """Harrell's C: the share of comparable pairs where the higher-risk token died first.
    0.5 = no better than chance, 1.0 = perfect ordering."""
    t = np.asarray(durations, dtype=float)
    r = np.asarray(risk_scores, dtype=float)
    e = np.asarray(events, dtype=int)
    concordant = 0.0
    comparable = 0.0
    for i in np.where(e == 1)[0]:
        later = t > t[i]  # j outlived i, so i should carry the higher risk
        comparable += later.sum()
        concordant += (r[i] > r[later]).sum() + 0.5 * (r[i] == r[later]).sum()
    return float(concordant / comparable) if comparable else float("nan")


def calibration_table(predicted_survival, durations, events, horizon: float, bins: int = 10) -> pd.DataFrame:
    """Group tokens by predicted P(alive at horizon) and compare with the Kaplan-Meier
    observed survival in each group, which handles censored tokens correctly."""
    df = pd.DataFrame(
        {"pred": np.asarray(predicted_survival, dtype=float), "t": durations, "e": events}
    )
    df["bin"] = pd.qcut(df["pred"], q=min(bins, df["pred"].nunique()), duplicates="drop")
    rows = []
    for b, grp in df.groupby("bin", observed=True):
        km = kaplan_meier(grp["t"], grp["e"])
        lo, hi = km.ci_at(horizon)
        rows.append(
            {
                "bin": str(b),
                "n": len(grp),
                "predicted": float(grp["pred"].mean()),
                "observed": km.at(horizon),
                "observed_lower": lo,
                "observed_upper": hi,
            }
        )
    return pd.DataFrame(rows)
