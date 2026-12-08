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
        body = client.get("/onchain/pools/megafilter", params, use_cache=use_cache)
        items = body.get("data") or []
        if not items:
            return
        yield page, items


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

    Gaps are filled by CoinGecko (`include_empty_intervals`) with the previous close and
    zero volume, which is exactly what the fade rule needs.
    Returns columns: date (UTC, normalised), open, high, low, close, volume_usd.
    """
    # Default to today's UTC midnight so reruns on the same day hit the cache.
    until_ts = int(until_ts or (int(time.time()) // DAY) * DAY)
    birth_ts = int(pd.Timestamp(created_at).timestamp()) if created_at else 0
    rows: list[list[float]] = []
    before = until_ts
    for _ in range(40):  # 40 x 6 months is far more than any Solana pool's life
        body = client.get(
            f"/onchain/networks/{config.NETWORK}/pools/{pool_address}/ohlcv/day",
            {
                "aggregate": 1,
                "before_timestamp": before,
                "limit": 1000,
                "currency": "usd",
                "include_empty_intervals": "true",
            },
            use_cache=use_cache,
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
    return df[["date", "open", "high", "low", "close", "volume_usd"]].reset_index(drop=True)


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
