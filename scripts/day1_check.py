"""Feasibility checks for Half-Life. Run before a study and whenever the data looks odd:

    python scripts/day1_check.py

The study depends on three things, each checked here against the live API:
  1. Which pools Megafilter lists, and for how long. It stops listing pools as they go
     inactive, so cohorts must be captured young (`python -m halflife capture`).
  2. Pool OHLCV, priced in the token, for any pool including dropped ones, with the days
     CoinGecko leaves out (no trades) filled in by us.
  3. The token pools and multi-pool endpoints used to follow graduates and read today's
     liquidity, and the capture job that keeps the birth registry growing.

Writes data/day1_report.json. Uses about 300-400 API calls, mostly to page birth windows.
Exit code 1 if a check the registry-based study needs has failed.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from halflife import config, registry  # noqa: E402
from halflife.client import CoinGeckoClient, CoinGeckoError  # noqa: E402
from halflife.dataset import dex_family  # noqa: E402
from halflife.death import life_record  # noqa: E402
from halflife.fetch import (  # noqa: E402
    current_reserves,
    fill_quiet_days,
    megafilter_pages,
    mint_authorities,
    parse_megafilter_item,
    pool_candles,
    token_holder_history,
    token_pools,
)

# Birth windows to compare, in hours ago. 2h is before any dropping we have seen.
RETENTION_AGES = (2, 72, 168, 720)
# Old cohorts count as complete if they keep this share of the young listing rate.
RETENTION_OK = 0.9
MAX_PAGES = 1000  # far above any hour of Solana births; a window must end on its own

report: dict = {"checks": {}, "timings_s": {}}


def timed(name, fn, *args, **kwargs):
    t0 = time.monotonic()
    try:
        return fn(*args, **kwargs)
    finally:
        report["timings_s"][name] = round(time.monotonic() - t0, 2)


def verdict(name: str, ok: bool | None, detail: str, *, blocking: bool = True):
    """ok: True PASS, False FAIL, None WARN. Only blocking FAILs set the exit code."""
    mark = {True: "PASS", False: "FAIL", None: "WARN"}[ok]
    print(f"[{mark}] {name}: {detail}")
    report["checks"][name] = {"result": mark, "detail": detail, "blocking": blocking}


def page_window(client: CoinGeckoClient, hours_ago: int) -> tuple[list, int, bool]:
    """All pools listed as born `hours_ago`..`hours_ago`+1 hours ago: (items, pages, ended)."""
    items, pages = [], 0
    for page, batch in megafilter_pages(
        client, hours_ago, hours_ago + 1, max_pages=MAX_PAGES, use_cache=False, write_cache=False
    ):
        items.extend(batch)
        pages = page
    return items, pages, pages < MAX_PAGES


def listing_rate(items: list) -> tuple[float | None, float]:
    """Pools listed per minute of births covered, and the minutes covered. A window rarely
    spans a full clock hour, so rates are compared per minute rather than per window."""
    created = pd.to_datetime([i["attributes"].get("pool_created_at") for i in items], utc=True, errors="coerce").dropna()
    if len(created) < 2:
        return None, 0.0
    minutes = max((created.max() - created.min()).total_seconds() / 60, 1.0)
    return len(created) / minutes, minutes


def main() -> int:
    client = CoinGeckoClient()
    print(f"Base URL: {client.base_url}  key set: {bool(client.api_key)}\n")

    # 0. Key works ---------------------------------------------------------------
    try:
        timed("ping", client.get, "/ping", use_cache=False, write_cache=False)
        verdict("api_key", True, "ping ok")
    except Exception as exc:
        verdict("api_key", False, str(exc))
        return finish()

    # 1. Megafilter retention by age, and complete pagination -------------------------
    windows: dict[int, list] = {}
    rates: dict[int, float | None] = {}
    report["retention_by_age"] = []
    for age in RETENTION_AGES:
        try:
            items, pages, ended = timed(f"megafilter_{age}h", page_window, client, age)
        except CoinGeckoError as exc:
            verdict("megafilter_access", False, str(exc))
            return finish()
        rate, minutes = listing_rate(items)
        windows[age], rates[age] = items, rate
        pools = [parse_megafilter_item(i, "") for i in items]
        quiet = sum((p.volume_24h_usd_now or 0) < config.DEFAULT_RULES.min_daily_volume_usd for p in pools)
        row = {"hours_ago": age, "pools": len(items), "pages": pages, "ended": ended,
               "minutes_covered": round(minutes, 1), "per_minute": None if rate is None else round(rate, 2),
               "share_quiet_24h": round(quiet / len(pools), 3) if pools else None}
        report["retention_by_age"].append(row)
        print(f"  {age:>4}h old: {len(items):>5} pools over {minutes:5.1f} min of births "
              f"({row['per_minute']} /min), {pages} pages, quiet {row['share_quiet_24h']}")

    young_items, young_ended = windows[RETENTION_AGES[0]], report["retention_by_age"][0]["ended"]
    verdict(
        "pagination_complete",
        bool(young_items) and young_ended,
        f"a {RETENTION_AGES[0]}h-old hour of births paged to its end: {len(young_items)} pools, "
        f"{report['retention_by_age'][0]['pages']} pages, no page cap hit"
        if young_ended else f"hit {MAX_PAGES} pages without reaching the end",
    )

    base = rates[RETENTION_AGES[0]]
    if not base:
        verdict("megafilter_retention", None, "no young births listed; cannot measure retention")
    else:
        kept = {age: (rates[age] or 0) / base for age in RETENTION_AGES[1:]}
        report["retention_share"] = {str(a): round(v, 3) for a, v in kept.items()}
        oldest_ok = all(v >= RETENTION_OK for v in kept.values())
        verdict(
            "megafilter_retention",
            oldest_ok,
            "listing rate vs a 2h-old cohort: "
            + ", ".join(f"{a // 24}d {v:.0%}" for a, v in kept.items())
            + (". Old cohorts are complete." if oldest_ok else
               ". Megafilter drops inactive pools, so cohorts read days later are survivor-biased; "
               "the study must use the young-capture registry."),
            blocking=False,  # the study no longer reads old cohorts from Megafilter
        )

    # 2. OHLCV: raw candles vs filled history, priced in the token ----------------------
    old_pools = [parse_megafilter_item(i, "") for i in windows[RETENTION_AGES[2]]]
    target = next((p for p in old_pools if (p.volume_24h_usd_now or 0) < config.DEFAULT_RULES.min_daily_volume_usd), None)
    target = target or (old_pools[0] if old_pools else None)
    if target:
        until = (int(time.time()) // 86_400) * 86_400
        raw = timed("ohlcv", pool_candles, client, target.pool_address, target.created_at,
                    until_ts=until, token=target.base_mint, use_cache=False)
        filled = fill_quiet_days(raw, until) if not raw.empty else raw
        rec = life_record(filled, target.created_at, target.reserve_usd_now)
        verdict(
            "ohlcv_quiet_days",
            bool(len(raw)),
            f"pool {target.pool_address} ({target.dex}, born {target.created_at[:10]}): CoinGecko sent "
            f"{len(raw)} daily candles; filled to {len(filled)} days up to the cut-off "
            f"({len(filled) - len(raw)} days without trades added). Rules say event={rec.event}, "
            f"cause={rec.cause}, duration={rec.duration_days:.1f}d",
        )
        report["ohlcv_tail"] = filled.tail(10).astype(str).to_dict("records")

        try:
            holders = timed("holders_chart", token_holder_history, client, target.base_mint, use_cache=False)
            verdict("holders_chart", True if len(holders) else None, f"{len(holders)} points for {target.base_mint}", blocking=False)
        except Exception as exc:
            verdict("holders_chart", None, f"failed (optional signal): {exc}", blocking=False)

        try:
            auth = timed("solana_rpc", mint_authorities, target.base_mint)
            verdict("solana_rpc", True, json.dumps(auth), blocking=False)
        except Exception as exc:
            verdict("solana_rpc", None, f"failed (set SOLANA_RPC_URL to a Helius/Triton URL): {exc}", blocking=False)
    else:
        verdict("ohlcv_quiet_days", False, "no pool available to test")

    # 3. Graduation lookup and today's liquidity ----------------------------------------
    young = [parse_megafilter_item(i, "") for i in young_items]
    grad = next((p for p in young if p.dex in ("pumpswap", "meteora-damm-v2", "raydium")), young[0] if young else None)
    if grad:
        try:
            listed = timed("token_pools", token_pools, client, grad.base_mint)
            verdict("token_pools", bool(listed),
                    f"{len(listed)} pools listed for {grad.base_mint} (registry pool {grad.pool_address} on {grad.dex})")
        except Exception as exc:
            verdict("token_pools", False, str(exc))
        try:
            sample = [p.pool_address for p in young[:30]]
            res = timed("pools_multi", current_reserves, client, sample)
            got = sum(v is not None for v in res.values())
            verdict("current_liquidity", got > 0, f"today's liquidity returned for {got}/{len(sample)} pools")
        except Exception as exc:
            verdict("current_liquidity", False, str(exc))

    # 4. The capture job and the registry -------------------------------------------------
    reg = registry.load()
    if reg.empty:
        verdict("capture_running", False, "no birth registry yet: run `python -m halflife capture --from-hours 1 --to-hours 24`")
    else:
        seen = pd.to_datetime(reg["discovered_at"], utc=True, errors="coerce").max()
        lag_h = (datetime.now(timezone.utc) - seen).total_seconds() / 3600
        born = pd.to_datetime(reg["created_at"], utc=True, errors="coerce").dropna().sort_values()
        recent = born[born >= born.max() - pd.Timedelta(hours=24)]
        verdict("capture_running", lag_h <= 2, f"registry {len(reg)} pools; last capture {lag_h:.1f}h ago")
        gaps = recent.diff().dt.total_seconds() / 60
        holes = gaps[gaps > 5]
        verdict(
            "capture_gaps",
            None if len(holes) else True,
            f"{len(holes)} gaps over 5 min between consecutive births in the last 24h captured"
            + (f" (largest {holes.max():.1f} min, ending {recent[holes.idxmax()]:%d %b %H:%M} UTC). Missed "
               "births shrink the cohort but are chosen by birth minute, not outcome." if len(holes) else ""),
            blocking=False,
        )

    # 5. DEX ids among young births, so dex_family mapping can be checked -------------------
    dex_ids = sorted({p.dex for p in young})
    report["dex_ids_seen"] = {d: dex_family(d) for d in dex_ids}
    unmapped = [d for d, f in report["dex_ids_seen"].items() if f == "other"]
    print(f"\nDEX ids seen (id -> family): {report['dex_ids_seen']}")
    if unmapped:
        print(f"Mapped to 'other': {unmapped}")
    return finish()


def finish() -> int:
    out = config.DATA_DIR / "day1_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str))
    print(f"\nTimings (s): {report['timings_s']}")
    print(f"Report written to {out}.")
    failed = [n for n, c in report["checks"].items() if c["result"] == "FAIL" and c.get("blocking", True)]
    if failed:
        print(f"Blocking failures: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
