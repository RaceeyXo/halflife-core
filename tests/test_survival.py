import json

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from halflife.analysis import run_study, write_outputs
from halflife.dataset import MODEL_COVARIATES
from halflife.config import DEFAULT_RULES
from halflife.death import life_record
from halflife.score import SavedModel, status_label
from halflife.survival import concordance_index, cox_ph, kaplan_meier, logrank_test
from halflife.synthetic import TRUE_COEF, synthetic_lives


# ---------------------------------------------------------------- Kaplan-Meier
def test_km_hand_example():
    km = kaplan_meier([1, 2, 2, 3, 4, 5], [1, 1, 0, 1, 0, 1])
    assert km.timeline.tolist() == [1, 2, 3, 5]
    assert km.survival == pytest.approx([5 / 6, 2 / 3, 4 / 9, 0.0])
    assert km.at(0.5) == 1.0 and km.at(2.5) == pytest.approx(2 / 3)
    assert km.median() == 3
    lo, hi = km.ci_at(2)
    assert lo < 2 / 3 < hi


def test_km_no_deaths_is_flat():
    km = kaplan_meier([3, 4, 5], [0, 0, 0])
    assert km.at(10) == 1.0 and km.median() == float("inf")


# ---------------------------------------------------------------- log-rank
def test_logrank_matches_scipy():
    rng = np.random.default_rng(1)
    a, b = rng.exponential(10, 200), rng.exponential(14, 200)
    ca, cb = rng.random(200) < 0.8, rng.random(200) < 0.8
    t = np.r_[a, b]
    e = np.r_[ca, cb].astype(int)
    g = np.array(["a"] * 200 + ["b"] * 200)
    ours = logrank_test(t, e, g)
    ref = stats.logrank(
        stats.CensoredData(uncensored=a[ca], right=a[~ca]),
        stats.CensoredData(uncensored=b[cb], right=b[~cb]),
    )
    assert ours.statistic == pytest.approx(ref.statistic**2, rel=1e-6)
    assert ours.p_value == pytest.approx(ref.pvalue, rel=1e-6)


# ---------------------------------------------------------------- Cox
def test_cox_recovers_true_effects():
    lives = synthetic_lives(n=20_000, seed=3, study_days=400)
    cox = cox_ph(lives, "duration_days", "event", list(TRUE_COEF), penalizer=0.0)
    assert cox.converged
    for name, true in TRUE_COEF.items():
        est = cox.summary.loc[name, "coef"]
        se = cox.summary.loc[name, "se"]
        assert abs(est - true) < 4 * se + 0.03, (name, est, true, se)


def test_cox_score_matches_saved_model(tmp_path):
    lives = synthetic_lives(n=2000, seed=5)
    result = run_study(lives)
    write_outputs(result, lives, tmp_path)
    model = SavedModel.load(tmp_path / "model.json")
    cox = cox_ph(lives, "duration_days", "event", model.covariates)
    row = lives.iloc[0]
    traits = {c: row[c] for c in model.covariates}
    ours = model.survival_score(traits, age_days=2, horizon_days=7)["p_alive"]
    ref = cox.conditional_survival(np.array([[traits[c] for c in model.covariates]]), 2, 7)[0]
    assert ours == pytest.approx(ref, rel=1e-6)
    assert 0 <= ours <= 1


def test_concordance_perfect_and_random():
    t = np.arange(1, 101, dtype=float)
    e = np.ones(100, dtype=int)
    assert concordance_index(t, -t, e) == pytest.approx(1.0)
    assert concordance_index(t, t, e) == pytest.approx(0.0)


# ---------------------------------------------------------------- death rules
def _hist(close, volume, start="2026-09-01"):
    dates = pd.date_range(start, periods=len(close), freq="D", tz="UTC")
    close = np.asarray(close, float)
    return pd.DataFrame({"date": dates, "open": close, "high": close * 1.1, "low": close * 0.9,
                         "close": close, "volume_usd": volume})


def test_fade_death():
    vol = [50_000] * 10 + [20] * 10
    rec = life_record(_hist([1.0] * 20, vol), "2026-09-01T00:00:00Z")
    assert rec.event == 1 and rec.cause == "fade" and rec.duration_days == 10


def test_rug_beats_fade():
    close = [1.0] * 5 + [0.01] * 15
    vol = [50_000] * 6 + [0] * 14
    rec = life_record(_hist(close, vol), "2026-09-01T00:00:00Z")
    assert rec.event == 1 and rec.cause == "rug" and rec.duration_days == 5


def test_slow_collapse():
    close = np.geomspace(1.0, 0.01, 30)
    rec = life_record(_hist(close, [50_000] * 30), "2026-09-01T00:00:00Z")
    assert rec.event == 1 and rec.cause == "collapse"


def test_alive_is_censored():
    rec = life_record(_hist([1.0] * 30, [50_000] * 30), "2026-09-01T00:00:00Z")
    assert rec.event == 0 and rec.duration_days == 27.5  # the last 2 days are not confirmed yet


def test_recent_quiet_run_not_yet_dead():
    q = DEFAULT_RULES.quiet_days
    vol = [50_000] * 20 + [0] * (q - 1)  # one quiet day short: not enough to call it
    rec = life_record(_hist([1.0] * len(vol), vol), "2026-09-01T00:00:00Z")
    assert rec.event == 0
    vol = [50_000] * 20 + [0] * q  # a full quiet run: dead on its first day
    rec = life_record(_hist([1.0] * len(vol), vol), "2026-09-01T00:00:00Z")
    assert rec.event == 1 and rec.cause == "fade" and rec.duration_days == 20


def test_young_token_that_went_quiet_is_not_counted_as_a_survivor():
    """Quiet for 2 of its 4 days: not a death yet, and not evidence of two more days alive.
    Censored at mid day 1, its last confirmed day, not at day 4."""
    rec = life_record(_hist([1.0] * 4, [50_000, 50_000, 0, 0]), "2026-09-01T00:00:00Z")
    assert rec.event == 0 and rec.duration_days == 1.5 and rec.days_observed == 4


def test_every_rule_stops_at_the_last_confirmed_day():
    """A price collapse in the unconfirmed days is left out too, or recent deaths would be
    counted by cause."""
    rec = life_record(_hist([1.0, 1.0, 1.0, 0.01], [50_000] * 4), "2026-09-01T00:00:00Z")
    assert rec.event == 0 and rec.duration_days == 1.5


def test_survival_does_not_depend_on_how_recent_the_launch_is():
    """Same fate for every token (half go quiet on day 1), three launch days: each cohort
    must show the same day-1 survival."""
    for n_obs in (4, 5, 6):
        recs = [life_record(_hist([1.0] * n_obs, [9_000] + [v] * (n_obs - 1)), "2026-09-01T00:00:00Z") for v in (0, 9_000)]
        km = kaplan_meier([r.duration_days for r in recs], [r.event for r in recs])
        assert km.at(1) == pytest.approx(0.5)


# ---------------------------------------------------------------- study + export
def test_study_exports_valid_json(tmp_path):
    lives = synthetic_lives(n=3000)
    result = run_study(lives)
    hashes = write_outputs(result, lives, tmp_path)
    study = json.loads((tmp_path / "study.json").read_text())
    assert study["data_attribution"] == "Data by CoinGecko API"
    assert set(study["by_dex"]["groups"]) >= {"pumpswap", "raydium"}
    assert study["by_dex"]["logrank"]["p_value"] < 0.05
    assert 0.5 < study["validation"]["c_index_test"] <= 1
    assert len(hashes["study.json"]) == 64
    assert all(c in study["cox_all"]["model"]["covariates"] for c in MODEL_COVARIATES)


def test_status_labels():
    assert status_label(0.9, is_dead=True) == "dead"
    assert status_label(0.1, is_dead=False) == "critical"
    assert status_label(0.6, is_dead=False) == "alive"


def test_survival_not_reported_past_follow_up():
    from halflife.analysis import km_summary

    df = pd.DataFrame({"duration_days": [0.5, 1.0, 1.0, 1.0], "event": [1, 0, 0, 0]})
    s = km_summary(df)
    assert s["max_follow_up_days"] == 1.0
    assert s["survival_at"]["1"]["s"] == pytest.approx(0.75)
    assert all(s["survival_at"][h]["s"] is None for h in ("3", "7", "30", "90"))


def test_never_launched_token_is_stillborn():
    rec = life_record(_hist([1.0] * 5, [40, 10, 0, 0, 0]), "2026-09-01T00:00:00Z")
    assert rec.event == 1 and rec.cause == "stillborn" and rec.duration_days == 0.5


def test_day_zero_rug_with_volume_is_not_stillborn():
    rec = life_record(_hist([1.0, 0.01, 0.01, 0.01], [90_000, 500, 0, 0]), "2026-09-01T00:00:00Z")
    assert rec.cause == "rug"


def test_small_traits_left_out_and_tiny_dex_baseline_folded():
    from halflife.analysis import select_covariates

    n = 200
    rng = np.random.default_rng(0)
    df = pd.DataFrame({
        "event": (rng.random(n) < 0.5).astype(int),
        "log_day1_volume": rng.normal(size=n),
        "quote_is_stable": [1] * 3 + [0] * (n - 3),          # 3 tokens: too few
        "dex_pumpswap": [1] * 150 + [0] * 50,
        "dex_meteora": [0] * 150 + [1] * 48 + [0] * 2,         # baseline is only 2 tokens
    })
    kept, out = select_covariates(df, ["log_day1_volume", "quote_is_stable", "dex_pumpswap", "dex_meteora"])
    assert "quote_is_stable" in out and "quote_is_stable" not in kept
    assert "dex_pumpswap" in out and "baseline" in out["dex_pumpswap"]  # largest folded in
    assert kept == ["log_day1_volume", "dex_meteora"]


def test_published_files_are_byte_stable(tmp_path):
    """The study hash goes on Solana, so the file must hash the same on every OS: no CRLF."""
    import hashlib

    lives = synthetic_lives(n=300, seed=3)
    hashes = write_outputs(run_study(lives), lives, tmp_path)
    for name in ("study.json", "lives.csv"):
        raw = (tmp_path / name).read_bytes()
        assert b"\r" not in raw
        assert hashes[name] == hashlib.sha256(raw).hexdigest()
