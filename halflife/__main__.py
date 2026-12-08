"""Half-Life command line.

    python -m halflife collect --from-hours 720 --to-hours 2880   # pools born 30-120 days ago
    python -m halflife fit                                          # study.json + model.json
    python -m halflife sample                                       # synthetic data, no API key
    python -m halflife score --model out/model.json --age 3 --traits '{"log_day1_volume": 4.2, ...}'
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import pandas as pd

from . import config
from .analysis import run_study, write_outputs
from .client import CoinGeckoClient
from .dataset import build_lives, first_pool_per_token, select_columns
from .fetch import discover_cohort
from .score import SavedModel


def cmd_collect(args) -> None:
    client = CoinGeckoClient()
    pools = discover_cohort(client, args.from_hours, args.to_hours, window_hours=args.window_hours)
    logging.info("discovered %d pools", len(pools))
    pools = first_pool_per_token(pools)
    if args.limit:
        pools = pools.head(args.limit)
    pools.to_csv(config.DATA_DIR / "pools.csv", index=False)
    lives = build_lives(pools, client, with_mint_check=args.mint_check)
    select_columns(lives, extra=["mint_authority_set", "freeze_authority_set"]).to_csv(
        config.DATA_DIR / "lives.csv", index=False
    )
    logging.info("%d lives written; %d API calls, %d cache hits", len(lives), client.calls_made, client.cache_hits)


def cmd_fit(args) -> None:
    lives = pd.read_csv(args.lives)
    result = run_study(lives, calibration_horizon=args.horizon)
    hashes = write_outputs(result, lives, Path(args.out))
    o = result["overall"]
    print(f"{o['n']} tokens, {o['deaths']} deaths, median life {o['median_days']} days")
    for h, v in o["survival_at"].items():
        print(f"  alive at {h:>3}d: {v['s']:.1%}  (95% CI {v['lower']:.1%}-{v['upper']:.1%})")
    if "validation" in result:
        print(f"  out-of-time C-index: {result['validation']['c_index_test']:.3f}")
    print(f"sha256(study.json) = {hashes['study.json']}  <- goes in the Solana Memo")


def cmd_sample(args) -> None:
    from .synthetic import synthetic_lives

    lives = synthetic_lives(n=args.n, seed=args.seed)
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    lives.to_csv(path, index=False)
    print(f"wrote {len(lives)} synthetic lives to {path} (NOT real data)")


def cmd_score(args) -> None:
    model = SavedModel.load(args.model)
    print(json.dumps(model.survival_score(json.loads(args.traits), args.age, args.horizon), indent=2))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="halflife")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="discover a cohort and build survival records")
    c.add_argument("--from-hours", type=int, default=720, help="born at least this many hours ago")
    c.add_argument("--to-hours", type=int, default=2880, help="born at most this many hours ago")
    c.add_argument("--window-hours", type=int, default=1)
    c.add_argument("--limit", type=int, default=0, help="cap the number of tokens (0 = all)")
    c.add_argument("--mint-check", action="store_true", help="also read mint/freeze authority from Solana")
    c.set_defaults(func=cmd_collect)

    f = sub.add_parser("fit", help="run the study and export JSON")
    f.add_argument("--lives", default=str(config.DATA_DIR / "lives.csv"))
    f.add_argument("--out", default="out")
    f.add_argument("--horizon", type=float, default=7.0, help="calibration horizon in days")
    f.set_defaults(func=cmd_fit)

    s = sub.add_parser("sample", help="write a synthetic dataset for building the site offline")
    s.add_argument("--n", type=int, default=3000)
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--out", default="data/sample/lives_synthetic.csv")
    s.set_defaults(func=cmd_sample)

    sc = sub.add_parser("score", help="score one token from a saved model")
    sc.add_argument("--model", default="out/model.json")
    sc.add_argument("--traits", required=True, help="JSON object of covariate values")
    sc.add_argument("--age", type=float, required=True, help="token age in days")
    sc.add_argument("--horizon", type=float, default=30)
    sc.set_defaults(func=cmd_score)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
