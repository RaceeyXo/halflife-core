"""Data fetchers: cohort discovery (Megafilter), pool life histories (OHLCV), holders, mint state.

Endpoints (CoinGecko Pro / Analyst):
  GET /onchain/pools/megafilter
  GET /onchain/networks/solana/pools/{pool}/ohlcv/day
  GET /onchain/networks/solana/tokens/{token}/holders_chart
Solana RPC:
  getAccountInfo (jsonParsed) on the token mint
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Iterator

import pandas as pd

from . import config
from .client import CoinGeckoClient, solana_rpc

DAY = 86_400
SIX_MONTHS = 180 * DAY  # one OHLCV call covers at most about 6 months


@dataclass
class PoolRecord:
    pool_address: str
    pool_name: str
    dex: str
    base_mint: str
    quote_mint: str
    created_at: str  # ISO 8601, UTC
    reserve_usd_now: float | None
    fdv_usd_now: float | None
    volume_24h_usd_now: float | None
    discovered_at: str


def _strip_network(identifier: str | None) -> str:
    """CoinGecko ids look like 'solana_<address>'."""
    if not identifier:
        return ""
    prefix = f"{config.NETWORK}_"
    return identifier[len(prefix):] if identifier.startswith(prefix) else identifier


def _f(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def parse_megafilter_item(item: dict[str, Any], discovered_at: str) -> PoolRecord:
    attrs = item.get("attributes", {})
    rel = item.get("relationships", {})
    vol = attrs.get("volume_usd") or {}
    return PoolRecord(
        pool_address=attrs.get("address") or _strip_network(item.get("id")),
        pool_name=attrs.get("name", ""),
        dex=(rel.get("dex", {}).get("data") or {}).get("id", ""),
        base_mint=_strip_network((rel.get("base_token", {}).get("data") or {}).get("id")),
        quote_mint=_strip_network((rel.get("quote_token", {}).get("data") or {}).get("id")),
        created_at=attrs.get("pool_created_at", ""),
        reserve_usd_now=_f(attrs.get("reserve_in_usd")),
        fdv_usd_now=_f(attrs.get("fdv_usd")),
        volume_24h_usd_now=_f(vol.get("h24")),
        discovered_at=discovered_at,
    )


def megafilter_pages(
    client: CoinGeckoClient,
    created_hour_min: int,
    created_hour_max: int,
    *,
    max_pages: int = 500,
    extra: dict[str, Any] | None = None,
    use_cache: bool = True,
    write_cache: bool = True,
) -> Iterator[tuple[int, list[dict[str, Any]]]]:
    """Yield (page, items) for Solana pools created between `created_hour_min` and
    `created_hour_max` hours ago, newest first. Stops at the first empty page."""
    for page in range(1, max_pages + 1):
        params = {
            "networks": config.NETWORK,
            "pool_created_hour_min": created_hour_min,
            "pool_created_hour_max": created_hour_max,
            "sort": "pool_created_at_desc",
            "include": "base_token,quote_token,dex",
            "page": page,
            **(extra or {}),
        }
        body = client.get("/onchain/pools/megafilter", params, use_cache=use_cache, write_cache=write_cache)
        items = body.get("data") or []
        if not items:
            return
        yield page, items


def capture_births(
    client: CoinGeckoClient,
    hours_ago_from: int,
    hours_ago_to: int,
    *,
    max_pages_per_hour: int = 1000,
) -> pd.DataFrame:
    """Every Solana pool Megafilter lists as born in each one-hour window between
    `hours_ago_from` and `hours_ago_to`, newest window first, read live and fully paged.

    Megafilter stops listing pools as they go inactive: on 9-10 Dec 2026, births listed per
    minute were down 45-75% by day 7 and 99% by day 30 (scripts/day1_check.py re-measures). So a cohort must be captured while it is young and
    then followed by pool address (pool OHLCV keeps serving dropped pools). Each record
    keeps the age at which it was captured, so a study can admit only pools captured
    before the dropping starts.
    """
    frames = [df for _, df in iter_capture_windows(client, hours_ago_from, hours_ago_to, max_pages_per_hour=max_pages_per_hour)]
    if not frames:
        return pd.DataFrame(columns=[*PoolRecord.__dataclass_fields__, "age_hours_at_capture"])
    return pd.concat(frames, ignore_index=True).drop_duplicates("pool_address").reset_index(drop=True)


def iter_capture_windows(
    client: CoinGeckoClient,
    hours_ago_from: int,
    hours_ago_to: int,
    *,
    max_pages_per_hour: int = 1000,
) -> Iterator[tuple[int, pd.DataFrame]]:
    """Yield (hours_ago, pools) one fully paged hour-window at a time, newest first, so a
    caller can save each window before the next one is fetched.

    Windows are "hours ago" relative to each request, and paging a window takes minutes.
    Going newest first, that drift makes consecutive windows overlap (duplicates are
    dropped). Going oldest first it opened a gap of births at every window boundary."""
    for lo in range(hours_ago_from, hours_ago_to):
        seen_at = datetime.now(timezone.utc)
        recs = [
            parse_megafilter_item(item, seen_at.isoformat())
            for _, items in megafilter_pages(
                client, lo, lo + 1, max_pages=max_pages_per_hour, use_cache=False, write_cache=False
            )
            for item in items
        ]
        df = pd.DataFrame([asdict(r) for r in recs if r.pool_address])
        if df.empty:
            continue
        df = df.drop_duplicates("pool_address")
        created = pd.to_datetime(df["created_at"], utc=True, errors="coerce")
        df["age_hours_at_capture"] = ((seen_at - created).dt.total_seconds() / 3600).round(2)
        yield lo, df.reset_index(drop=True)


def discover_cohort(
    client: CoinGeckoClient,
    born_hours_ago_min: int,
    born_hours_ago_max: int,
    *,
    window_hours: int = 1,
    max_pages_per_window: int = 500,
    use_cache: bool = True,
) -> pd.DataFrame:
    """All Solana pools born in [min, max] hours ago, fetched in small windows so a
    page cap on Megafilter cannot silently truncate the cohort."""
    now = datetime.now(timezone.utc).isoformat()
    seen: dict[str, PoolRecord] = {}
    for lo in range(born_hours_ago_min, born_hours_ago_max, window_hours):
        hi = min(lo + window_hours, born_hours_ago_max)
        for _, items in megafilter_pages(
            client, lo, hi, max_pages=max_pages_per_window, use_cache=use_cache
        ):
            for item in items:
                rec = parse_megafilter_item(item, now)
                if rec.pool_address:
                    seen.setdefault(rec.pool_address, rec)
    return pd.DataFrame([asdict(r) for r in seen.values()])


def pool_daily_history(
    client: CoinGeckoClient,
    pool_address: str,
    created_at: str | None = None,
    *,
    until_ts: int | None = None,
    use_cache: bool = True,
) -> pd.DataFrame:
    """Daily OHLCV for a pool from birth (or as far back as CoinGecko has it) to `until_ts`.

    CoinGecko returns no candle for a day without trades, even with
    `include_empty_intervals`, and stops entirely after a pool's last trade. Those days
    are filled here, up to the last complete day before `until_ts`, with zero volume at
    the previous close. Without this a pool that stopped trading would look alive and
    censored at its last trade instead of dead by the fade rule.
    Returns columns: date (UTC, normalised), open, high, low, close, volume_usd.
    """
    until_ts = _cutoff(until_ts)
    raw = pool_candles(client, pool_address, created_at, until_ts=until_ts, use_cache=use_cache)
    return raw if raw.empty else fill_quiet_days(raw, until_ts)


def _cutoff(until_ts: int | None) -> int:
    # Default to today's UTC midnight so reruns on the same day hit the cache.
    return int(until_ts or (int(time.time()) // DAY) * DAY)


def pool_candles(
    client: CoinGeckoClient,
    pool_address: str,
    created_at: str | None = None,
    *,
    until_ts: int | None = None,
    token: str | None = None,
    use_cache: bool = True,
) -> pd.DataFrame:
    """The daily candles CoinGecko has for a pool before `until_ts`, unfilled. With `token`,
    prices are for that token (base or quote side of the pool)."""
    until_ts = _cutoff(until_ts)
    birth_ts = int(pd.Timestamp(created_at).timestamp()) if created_at else 0
    rows: list[list[float]] = []
    before = until_ts
    for _ in range(40):  # 40 x 6 months is far more than any Solana pool's life
        params = {
            "aggregate": 1,
            "before_timestamp": before,
            "limit": 1000,
            "currency": "usd",
            "include_empty_intervals": "true",
        }
        if token:
            params["token"] = token
        body = client.get(
            f"/onchain/networks/{config.NETWORK}/pools/{pool_address}/ohlcv/day", params, use_cache=use_cache
        )
        batch = ((body.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        if not batch:
            break
        rows.extend(batch)
        oldest = min(int(r[0]) for r in batch)
        if oldest <= birth_ts or oldest >= before:
            break
        before = oldest
    if not rows:
        return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume_usd"])
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume_usd"])
    df = df.drop_duplicates("ts").sort_values("ts")
    df["date"] = pd.to_datetime(df["ts"], unit="s", utc=True).dt.normalize()
    if birth_ts:
        df = df[df["ts"] >= birth_ts - DAY]
    df = df[df["ts"] < until_ts]
    return df[["date", "open", "high", "low", "close", "volume_usd"]].reset_index(drop=True)


def token_pools(client: CoinGeckoClient, mint: str) -> list[tuple[str, str]]:
    """(pool address, created_at) for the token's top pools on any DEX, including pools
    born after it graduated from its launchpad."""
    body = client.get(f"/onchain/networks/{config.NETWORK}/tokens/{mint}/pools", {"page": 1}, use_cache=False, write_cache=False)
    out = []
    for item in body.get("data") or []:
        attrs = item.get("attributes", {})
        addr = attrs.get("address") or _strip_network(item.get("id"))
        if addr:
            out.append((addr, attrs.get("pool_created_at") or ""))
    return out


def token_daily_history(
    client: CoinGeckoClient,
    mint: str,
    pool_addresses: list[str],
    created_at: str | None = None,
    *,
    until_ts: int | None = None,
    use_cache: bool = True,
) -> pd.DataFrame:
    """One daily history for a token across all its pools.

    Launchpad tokens move pools when they graduate (pump-fun to pumpswap, meteora-dbc to
    meteora-damm-v2, ...), after which the launch pool goes quiet. Judged on its launch pool
    alone, every graduate would look dead. Daily volume is summed over pools; the day's
    price and range come from that day's busiest pool, priced in the token itself.
    """
    until_ts = _cutoff(until_ts)
    parts = [
        pool_candles(client, addr, created_at, until_ts=until_ts, token=mint, use_cache=use_cache)
        for addr in dict.fromkeys(pool_addresses)
    ]
    parts = [p for p in parts if not p.empty]
    if not parts:
        return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume_usd"])
    allc = pd.concat(parts, ignore_index=True)
    allc[["open", "high", "low", "close", "volume_usd"]] = allc[["open", "high", "low", "close", "volume_usd"]].astype(float)
    busiest = allc.loc[allc.groupby("date")["volume_usd"].idxmax()].set_index("date")
    busiest["volume_usd"] = allc.groupby("date")["volume_usd"].sum()
    return fill_quiet_days(busiest.reset_index(), until_ts)


def fill_quiet_days(df: pd.DataFrame, until_ts: int) -> pd.DataFrame:
    """Reindex daily candles to every day from the first candle to the last complete day
    before `until_ts`. Missing days get zero volume and a flat candle at the last close."""
    df = df.drop_duplicates("date").set_index("date").sort_index().astype(float)
    last_day = pd.Timestamp(until_ts - DAY, unit="s", tz="UTC").normalize()
    days = pd.date_range(df.index[0], max(df.index[-1], last_day), freq="D")
    out = df.reindex(days)
    filled = out["close"].isna()
    out["close"] = out["close"].ffill()
    for col in ("open", "high", "low"):
        out.loc[filled, col] = out.loc[filled, "close"]
    out["volume_usd"] = out["volume_usd"].fillna(0.0)
    return out.rename_axis("date").reset_index()


def current_reserves(client: CoinGeckoClient, pool_addresses: list[str], batch: int = 30) -> dict[str, float | None]:
    """Today's liquidity (USD) per pool, 30 pools per call. Works for pools Megafilter has
    dropped. Pools the endpoint does not return map to None."""
    out: dict[str, float | None] = {a: None for a in pool_addresses}
    for i in range(0, len(pool_addresses), batch):
        chunk = pool_addresses[i : i + batch]
        body = client.get(
            f"/onchain/networks/{config.NETWORK}/pools/multi/{','.join(chunk)}", {}, use_cache=False, write_cache=False
        )
        for item in body.get("data") or []:
            attrs = item.get("attributes", {})
            addr = attrs.get("address") or _strip_network(item.get("id"))
            if addr in out:
                out[addr] = _f(attrs.get("reserve_in_usd"))
    return out


def token_holder_history(
    client: CoinGeckoClient, mint: str, days: str = "max", *, use_cache: bool = True
) -> pd.DataFrame:
    """Holder counts over time (beta endpoint). Weekly points for days='max'."""
    body = client.get(
        f"/onchain/networks/{config.NETWORK}/tokens/{mint}/holders_chart",
        {"days": days},
        use_cache=use_cache,
    )
    pts = ((body.get("data") or {}).get("attributes") or {}).get("token_holders_list") or []
    df = pd.DataFrame(pts, columns=["ts", "holders"])
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["ts"], utc=True, errors="coerce")
    return df[["date", "holders"]].sort_values("date").reset_index(drop=True)


def mint_authorities(mint: str, rpc_url: str | None = None) -> dict[str, Any]:
    """Whether the mint and freeze authorities are still set, read from Solana.

    Note: this is the state today. A revoked authority cannot be restored, so 'set today'
    implies 'set at launch'; 'revoked today' may have happened after launch.
    """
    result = solana_rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}], rpc_url)
    value = (result or {}).get("value") or {}
    parsed = ((value.get("data") or {}).get("parsed") or {}).get("info") or {}
    return {
        "mint": mint,
        "program": value.get("owner"),
        "mint_authority_set": parsed.get("mintAuthority") is not None,
        "freeze_authority_set": parsed.get("freezeAuthority") is not None,
        "decimals": parsed.get("decimals"),
    }
