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
    # Newest first: drift while paging then overlaps windows instead of leaving gaps.
    assert [p["pool_created_hour_min"] for _, p, _ in client.calls][0] == 1


def test_registry_appends_only_new_pools_and_keeps_first_capture(tmp_path):
    path = tmp_path / "registry"
    first = pd.DataFrame({"pool_address": ["A", "B"], "base_mint": ["m1", "m2"],
                          "discovered_at": ["2026-12-10T10:00:00+00:00"] * 2, "age_hours_at_capture": [1.5, 2.0]})
    again = pd.DataFrame({"pool_address": ["B", "C"], "base_mint": ["m2", "m3"],
                          "discovered_at": ["2026-12-10T11:00:00+00:00"] * 2, "age_hours_at_capture": [3.0, 1.2]})
    assert registry.append(first, path) == (2, 2)
    assert registry.append(again, path, source="gha") == (1, 3)
    parts = sorted(p.name for p in path.iterdir())
    assert len(parts) == 2 and all(p.endswith(".csv.gz") for p in parts)
    assert sum("-gha-" in p for p in parts) == 1 and sum("-local-" in p for p in parts) == 1
    reg = registry.load(path)
    assert sorted(reg["pool_address"]) == ["A", "B", "C"]
    assert reg.set_index("pool_address").loc["B", "age_hours_at_capture"] == 2.0


def test_registry_merges_sources_keeping_earliest_sighting(tmp_path):
    """Part files from two machines, copied into one folder: the earliest sighting wins,
    whichever file sorts first."""
    path = tmp_path / "registry"
    late = pd.DataFrame({"pool_address": ["A"], "base_mint": ["m1"],
                         "discovered_at": ["2026-12-10T12:00:00+00:00"], "age_hours_at_capture": [3.5]})
    early = pd.DataFrame({"pool_address": ["A"], "base_mint": ["m1"],
                          "discovered_at": ["2026-12-10T10:00:00+00:00"], "age_hours_at_capture": [1.5]})
    path.mkdir()
    late.to_csv(path / "20261210T000000Z-local-a.csv.gz", index=False, compression="gzip")
    early.to_csv(path / "20261210T120000Z-gha-b.csv.gz", index=False, compression="gzip")
    reg = registry.load(path)
    assert len(reg) == 1 and reg.iloc[0]["age_hours_at_capture"] == 1.5


def test_registry_reads_a_legacy_single_file(tmp_path):
    legacy = tmp_path / "registry.csv"
    pd.DataFrame({"pool_address": ["A", "A"], "base_mint": ["m", "m"],
                  "discovered_at": ["2026-12-10T10:00:00+00:00"] * 2}).to_csv(legacy, index=False)
    assert len(registry.load(legacy)) == 1


def test_study_pools_filters_capture_age_and_samples_deterministically():
    reg = pd.DataFrame(
        {
            "pool_address": [f"P{i}" for i in range(4000)],
            "base_mint": [f"M{i}" for i in range(4000)],
            "created_at": ["2026-12-09T10:00:00Z"] * 4000,
            "age_hours_at_capture": [10.0] * 3000 + [80.0] * 1000,
        }
    )
    a = registry.study_pools(reg, 48, 0.25)
    b = registry.study_pools(reg, 48, 0.25)
    assert (a["age_hours_at_capture"] <= 48).all()
    assert list(a["pool_address"]) == list(b["pool_address"])
    assert 0.2 < len(a) / 3000 < 0.3
    assert len(registry.study_pools(reg, 48, 1.0)) == 3000


def test_study_pools_decides_per_token_by_launch_pool():
    """A young graduation pool must not make an old token eligible, and an eligible token
    keeps all its pools."""
    reg = pd.DataFrame(
        {
            "pool_address": ["OLD_LAUNCH", "OLD_GRAD", "NEW_LAUNCH", "NEW_GRAD"],
            "base_mint": ["OLD", "OLD", "NEW", "NEW"],
            "created_at": ["2026-12-01T00:00:00Z", "2026-12-09T00:00:00Z", "2026-12-09T00:00:00Z", "2026-12-09T05:00:00Z"],
            "age_hours_at_capture": [200.0, 2.0, 2.0, 1.5],
        }
    )
    out = registry.study_pools(reg, 24, 1.0)
    assert sorted(out["pool_address"]) == ["NEW_GRAD", "NEW_LAUNCH"]


def _ohlcv_handler(candles_by_pool, listed_by_mint, reserves):
    def handler(path, params):
        if path.endswith("/pools") and "/tokens/" in path:
            mint = path.split("/tokens/")[1].split("/")[0]
            return {"data": [{"attributes": {"address": a, "pool_created_at": c}} for a, c in listed_by_mint.get(mint, [])]}
        if "/pools/multi/" in path:
            addrs = path.split("/pools/multi/")[1].split(",")
            return {"data": [{"attributes": {"address": a, "reserve_in_usd": str(reserves[a])}} for a in addrs if a in reserves]}
        if "ohlcv/day" in path:
            pool = path.split("/pools/")[1].split("/")[0]
            first = params["before_timestamp"] == UNTIL
            return {"data": {"attributes": {"ohlcv_list": candles_by_pool.get(pool, []) if first else []}}}
        raise AssertionError(path)

    return handler


UNTIL = int(pd.Timestamp("2026-12-12", tz="UTC").timestamp())


def _launch(pool, mint, created, dex="pump-fun"):
    return {"pool_address": pool, "pool_name": "X / SOL", "dex": dex, "base_mint": mint,
            "quote_mint": "So11111111111111111111111111111111111111112", "created_at": created,
            "reserve_usd_now": 50.0, "fdv_usd_now": None, "volume_24h_usd_now": None, "discovered_at": ""}


def test_graduated_token_is_alive_not_faded():
    """Launch pool goes quiet on graduation day; trading continues on pumpswap."""
    days = [f"2026-12-{d:02d}" for d in range(1, 12)]
    curve = [_candle(days[0], 1.0, 20000), _candle(days[1], 2.0, 30000)]  # graduates on day 2
    amm = [_candle(d, 2.0 + i * 0.1, 50000) for i, d in enumerate(days[1:])]
    from halflife.dataset import build_lives

    client = FakeClient(_ohlcv_handler(
        {"CURVE": curve, "AMM": amm},
        {"GRAD": [("AMM", "2026-12-02T03:00:00Z"), ("CURVE", "2026-12-01T00:10:00Z")]},
        {"AMM": 80000.0, "CURVE": 0.0},
    ))
    pools = pd.DataFrame([_launch("CURVE", "GRAD", "2026-12-01T00:10:00Z")])
    lives = build_lives(pools, client, until_ts=UNTIL, progress_every=0)
    row = lives.iloc[0]
    assert row["event"] == 0 and row["days_observed"] == 11
    assert row["n_pools"] == 2 and row["reserve_usd_now"] == 80000.0
    assert row["dex_family"] == "pumpswap" and row["dex"] == "pump-fun"  # launch traits kept
    assert all(p.get("token") == "GRAD" for path, p, _ in client.calls if "ohlcv" in path)

    # Judged on its launch pool alone, the same token would be dead by fade.
    alone = build_lives(pools, FakeClient(_ohlcv_handler({"CURVE": curve}, {}, {"CURVE": 0.0})), until_ts=UNTIL, progress_every=0)
    assert alone.iloc[0]["event"] == 1 and alone.iloc[0]["cause"] == "fade"


def test_token_with_older_pool_than_capture_is_left_out():
    client = FakeClient(_ohlcv_handler(
        {"P": [_candle("2026-12-05", 1.0, 5000)]},
        {"M": [("P", "2026-12-05T00:00:00Z"), ("OLDER", "2026-11-01T00:00:00Z")]},
        {"P": 5000.0},
    ))
    from halflife.dataset import build_lives

    lives = build_lives(pd.DataFrame([_launch("P", "M", "2026-12-05T00:00:00Z")]), client, until_ts=UNTIL, progress_every=0)
    assert lives.empty


def test_capture_exits_nonzero_when_a_window_fails_but_keeps_saved_windows(tmp_path, monkeypatch):
    """The scheduler must see a failed capture (a missing key once looked like a success)."""
    from types import SimpleNamespace

    import pytest

    from halflife import __main__ as cli

    def windows(*_):
        yield 1, pd.DataFrame({"pool_address": ["A"], "base_mint": ["m"]})
        raise RuntimeError("COINGECKO_API_KEY is not set")

    monkeypatch.setattr(cli, "CoinGeckoClient", lambda: SimpleNamespace(calls_made=0))
    monkeypatch.setattr(cli, "iter_capture_windows", windows)
    args = SimpleNamespace(registry=str(tmp_path / "registry"), from_hours=1, to_hours=3, source="gha")
    with pytest.raises(SystemExit) as exc:
        cli.cmd_capture(args)
    assert exc.value.code == 1
    assert list(registry.load(tmp_path / "registry")["pool_address"]) == ["A"]
