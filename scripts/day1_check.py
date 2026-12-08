"""Day-1 feasibility checks for Half-Life. Run this before anything else:

    python scripts/day1_check.py

It answers the one question the study depends on: does CoinGecko still return pools that
have died? It writes data/day1_report.json; paste that file's contents back to Claude.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from halflife import config  # noqa: E402
from halflife.client import CoinGeckoClient, CoinGeckoError  # noqa: E402
from halflife.death import life_record  # noqa: E402
from halflife.fetch import (  # noqa: E402
    megafilter_pages,
    mint_authorities,
    parse_megafilter_item,
    pool_daily_history,
    token_holder_history,
)

report: dict = {"checks": {}, "timings_s": {}}


def timed(name, fn, *args, **kwargs):
    t0 = time.monotonic()
    try:
        return fn(*args, **kwargs)
    finally:
        report["timings_s"][name] = round(time.monotonic() - t0, 2)


def verdict(name: str, ok: bool | None, detail: str):
    mark = {True: "PASS", False: "FAIL", None: "WARN"}[ok]
    print(f"[{mark}] {name}: {detail}")
    report["checks"][name] = {"result": mark, "detail": detail}


def main() -> int:
    client = CoinGeckoClient()
    print(f"Base URL: {client.base_url}  key set: {bool(client.api_key)}\n")

    # 0. Key works ---------------------------------------------------------------
    try:
        timed("ping", client.get, "/ping", use_cache=False)
        verdict("api_key", True, "ping ok")
    except Exception as exc:
        verdict("api_key", False, str(exc))
        return finish()

    # 1. Dead pools in an old cohort ----------------------------------------------
    old_items = []
    try:
        for page, items in timed(
            "megafilter_90d", lambda: list(megafilter_pages(client, 2160, 2184, max_pages=5, use_cache=False))
        ):
            old_items.extend(items)
    except CoinGeckoError as exc:
        verdict("megafilter_access", False, str(exc))
        return finish()
    pools = [parse_megafilter_item(i, "") for i in old_items]
    report["sample_old_pools"] = [p.__dict__ for p in pools[:5]]
    n = len(pools)
    drained = [p for p in pools if (p.reserve_usd_now or 0) < config.DEFAULT_RULES.min_liquidity_usd]
    quiet = [p for p in pools if (p.volume_24h_usd_now or 0) < config.DEFAULT_RULES.min_daily_volume_usd]
    if n == 0:
        verdict("dead_pools_returned", False, "Megafilter returned no pools born ~90 days ago")
    else:
        share = len(drained) / n
        ok = True if share >= 0.2 else (None if share > 0 else False)
        verdict(
            "dead_pools_returned",
            ok,
            f"{n} pools born ~90d ago in first 5 pages; {len(drained)} ({share:.0%}) have liquidity "
            f"< ${config.DEFAULT_RULES.min_liquidity_usd:,.0f}, {len(quiet)} have 24h volume < $100. "
            "A healthy share of near-dead pools means dead pools are NOT hidden.",
        )

    # 2. Page depth for one hour of births -----------------------------------------
    pages = 0
    count = 0
    for page, items in timed("megafilter_1h", lambda: list(megafilter_pages(client, 24, 25, max_pages=60, use_cache=False))):
        pages, count = page, count + len(items)
    verdict(
        "page_depth",
        None if pages >= 60 else True,
        f"1 hour of births (24-25h ago): {count} pools over {pages} pages"
        + (" -- hit the 60-page cap, use smaller windows or filters" if pages >= 60 else ""),
    )
    report["births_per_hour_sample"] = count

    # 3. OHLCV on a dead pool -----------------------------------------------------
    target = (drained or quiet or pools or [None])[0]
    if target:
        hist = timed("ohlcv", pool_daily_history, client, target.pool_address, target.created_at, use_cache=False)
        rec = life_record(hist, target.created_at, target.reserve_usd_now)
        zero_days = int((hist["volume_usd"] == 0).sum()) if not hist.empty else 0
        verdict(
            "ohlcv_dead_pool",
            True if len(hist) >= 60 else (None if len(hist) else False),
            f"pool {target.pool_address}: {len(hist)} daily candles, {zero_days} zero-volume days "
            f"(gap filling {'works' if zero_days else 'not seen'}); rules say event={rec.event}, "
            f"cause={rec.cause}, duration={rec.duration_days:.1f}d",
        )
        report["ohlcv_tail"] = hist.tail(10).astype(str).to_dict("records")

        # 4. Holders chart ------------------------------------------------------------
        try:
            holders = timed("holders_chart", token_holder_history, client, target.base_mint, use_cache=False)
            verdict("holders_chart", True if len(holders) else None, f"{len(holders)} points for {target.base_mint}")
        except Exception as exc:
            verdict("holders_chart", None, f"failed (optional signal): {exc}")

        # 5. Solana RPC ---------------------------------------------------------------
        try:
            auth = timed("solana_rpc", mint_authorities, target.base_mint)
            verdict("solana_rpc", True, json.dumps(auth))
        except Exception as exc:
            verdict("solana_rpc", None, f"failed (set SOLANA_RPC_URL to a Helius/Triton URL): {exc}")

    # 6. DEX ids seen, so dex_family mapping can be checked ---------------------------
    report["dex_ids_seen"] = sorted({p.dex for p in pools})
    print(f"\nDEX ids seen: {report['dex_ids_seen']}")
    return finish()


def finish() -> int:
    out = config.DATA_DIR / "day1_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str))
    print(f"\nTimings (s): {report['timings_s']}")
    print(f"Report written to {out}. Paste it back to Claude.")
    return 0 if all(c["result"] != "FAIL" for c in report["checks"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
