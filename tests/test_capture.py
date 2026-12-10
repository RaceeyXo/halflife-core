"""Young-cohort capture, the birth registry, and filling the days CoinGecko leaves out."""

import time

import pandas as pd

from halflife import registry
from halflife.death import life_record
from halflife.fetch import DAY, capture_births, fill_quiet_days, pool_daily_history


class FakeClient:
    """Serves canned responses by path; records every call."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []
        self.calls_made = 0

    def get(self, path, params=None, **kwargs):
        self.calls.append((path, dict(params or {}), kwargs))
        self.calls_made += 1
        return self.handler(path, params or {})


def _candle(day: str, close: float, volume: float):
    ts = int(pd.Timestamp(day, tz="UTC").timestamp())
    return [ts, close, close * 1.1, close * 0.9, close, volume]


def test_fill_quiet_days_extends_to_cutoff_with_zero_volume():
    raw = pd.DataFrame(
        [_candle("2026-11-30", 1.0, 5000), _candle("2026-12-02", 0.8, 300)],
        columns=["ts", "open", "high", "low", "close", "volume_usd"],
    )
    raw["date"] = pd.to_datetime(raw["ts"], unit="s", utc=True)
    until = int(pd.Timestamp("2026-12-09", tz="UTC").timestamp())
    out = fill_quiet_days(raw[["date", "open", "high", "low", "close", "volume_usd"]], until)
    assert out["date"].iloc[0] == pd.Timestamp("2026-11-30", tz="UTC")
    assert out["date"].iloc[-1] == pd.Timestamp("2026-12-08", tz="UTC")  # last complete day
    assert len(out) == 9
    gap = out[out["date"] == pd.Timestamp("2026-12-01", tz="UTC")].iloc[0]
    assert gap["volume_usd"] == 0 and gap["close"] == 1.0 and gap["high"] == 1.0
    assert (out["volume_usd"].iloc[3:] == 0).all() and (out["close"].iloc[3:] == 0.8).all()


def test_pool_that_stops_trading_dies_by_fade_not_censored():
    """CoinGecko returned 3 candles for a pool dropped from Megafilter. Before the fill, the
    pool looked alive and censored at day 3."""
    until = int(pd.Timestamp("2026-12-10", tz="UTC").timestamp())  # 3-9 Dec: 7 quiet days
    candles = [_candle("2026-12-02", 0.5, 150), _candle("2026-12-01", 0.9, 2000), _candle("2026-11-30", 1.0, 9000)]

    def handler(path, params):
        assert "ohlcv/day" in path
        if params["before_timestamp"] == until:
            return {"data": {"attributes": {"ohlcv_list": candles}}}
        return {"data": {"attributes": {"ohlcv_list": []}}}

    hist = pool_daily_history(FakeClient(handler), "POOL", "2026-11-30T18:00:00Z", until_ts=until)
    rec = life_record(hist, "2026-11-30T18:00:00Z")
    assert rec.event == 1 and rec.cause == "fade"
    assert rec.duration_days == 3.0  # first quiet day is 3 Dec
    assert rec.days_observed == 10


def test_capture_pages_each_hour_fully_without_cache_and_records_age():
    now = pd.Timestamp.now(tz="UTC")

    def item(addr, hours_ago):
        created = (now - pd.Timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {
            "id": f"solana_{addr}",
            "attributes": {"address": addr, "name": "X / SOL", "pool_created_at": created, "reserve_in_usd": "500"},
            "relationships": {"dex": {"data": {"id": "pump-fun"}}, "base_token": {"data": {"id": f"solana_M{addr}"}}},
        }

    pages = {1: {1: [item("A", 1.5), item("B", 1.6)], 2: [item("C", 1.7)]}, 2: {1: [item("D", 2.5)]}}

    def handler(path, params):
        return {"data": pages.get(params["pool_created_hour_min"], {}).get(params["page"], [])}

    client = FakeClient(handler)
    df = capture_births(client, 1, 3)
    assert sorted(df["pool_address"]) == ["A", "B", "C", "D"]
    assert df.set_index("pool_address").loc["D", "age_hours_at_capture"] > 2.4
    assert all(kw == {"use_cache": False, "write_cache": False} for _, _, kw in client.calls)
    assert [p["pool_created_hour_min"] for _, p, _ in client.calls][0] == 2  # oldest window first


def test_registry_appends_only_new_pools_and_keeps_first_capture(tmp_path):
    path = tmp_path / "registry.csv"
    first = pd.DataFrame({"pool_address": ["A", "B"], "base_mint": ["m1", "m2"], "age_hours_at_capture": [1.5, 2.0]})
    again = pd.DataFrame({"pool_address": ["B", "C"], "base_mint": ["m2", "m3"], "age_hours_at_capture": [3.0, 1.2]})
    assert registry.append(first, path) == (2, 2)
    assert registry.append(again, path) == (1, 3)
    reg = registry.load(path)
    assert list(reg["pool_address"]) == ["A", "B", "C"]
    assert reg.set_index("pool_address").loc["B", "age_hours_at_capture"] == 2.0


def test_study_pools_filters_capture_age_and_samples_deterministically():
    reg = pd.DataFrame(
        {
            "pool_address": [f"P{i}" for i in range(4000)],
            "base_mint": [f"M{i}" for i in range(4000)],
            "age_hours_at_capture": [10.0] * 3000 + [80.0] * 1000,
        }
    )
    a = registry.study_pools(reg, 48, 0.25)
    b = registry.study_pools(reg, 48, 0.25)
    assert (a["age_hours_at_capture"] <= 48).all()
    assert list(a["pool_address"]) == list(b["pool_address"])
    assert 0.2 < len(a) / 3000 < 0.3
    assert len(registry.study_pools(reg, 48, 1.0)) == 3000
