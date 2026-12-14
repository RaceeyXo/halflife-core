"""Settings for Half-Life. Every threshold here is a published parameter, not a hidden choice."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # dotenv is optional
    pass

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("HALFLIFE_DATA_DIR", ROOT / "data"))
CACHE_DIR = DATA_DIR / "cache"

# CoinGecko. The hackathon Analyst key is a Pro key, so the Pro base URL is the default.
CG_API_KEY = os.getenv("COINGECKO_API_KEY", "")
CG_KEY_TYPE = os.getenv("COINGECKO_KEY_TYPE", "pro")  # "pro" or "demo"
CG_BASE_URL = (
    "https://pro-api.coingecko.com/api/v3"
    if CG_KEY_TYPE == "pro"
    else "https://api.coingecko.com/api/v3"
)
CG_KEY_HEADER = "x-cg-pro-api-key" if CG_KEY_TYPE == "pro" else "x-cg-demo-api-key"
CG_MAX_RPM = int(os.getenv("COINGECKO_MAX_RPM", "400"))  # stay under the 500 RPM Analyst limit

SOLANA_RPC_URL = os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
NETWORK = "solana"


@dataclass(frozen=True)
class DeathRules:
    """A token is dead on the first day that any rule fires. Death is permanent."""

    # Rule 1 (fade): daily USD volume below this for `quiet_days` days in a row.
    # 3 days, not 7, so fade deaths among cohorts captured from 9 Dec 2026 can be observed
    # before the 15 Dec cut-off. Cost, measured on 265 older pools: 10% of pools quiet for
    # 3 days later had 3+ days over $1,000, against 5% after 7 quiet days.
    min_daily_volume_usd: float = 100.0
    quiet_days: int = 3
    # Rule 2 (collapse): close price at or below this fraction of the running peak close.
    collapse_fraction: float = 0.05
    # A collapse counts as a rug when the price falls this far within a single day.
    rug_one_day_drop: float = 0.80
    # Cause "stillborn": whichever rule fired, the token never had a day with at least
    # `min_daily_volume_usd` of volume up to its death. The death day is unchanged.


# A token enters the study only once this many of its days are confirmed (see death.py), so
# one-day survival is observed for every token. The cut depends on launch date alone.
MIN_CONFIRMED_DAYS = 2


@dataclass(frozen=True)
class CohortSpec:
    """Bands of day-1 USD volume used to group tokens. Fixed before looking at outcomes.

    Day-1 volume is used rather than liquidity because pool OHLCV has volume history but
    no liquidity history, and Megafilter's liquidity is today's value. Grouping by today's
    value would leak the outcome into the cohort.
    """

    day1_volume_bands: tuple[tuple[str, float, float], ...] = field(
        default=(
            ("day1_vol_under_10k", 0.0, 10_000.0),
            ("day1_vol_10k_100k", 10_000.0, 100_000.0),
            ("day1_vol_over_100k", 100_000.0, float("inf")),
        )
    )


@dataclass(frozen=True)
class ModelSpec:
    """Which launch traits may enter the Cox model. A yes/no trait needs at least this many
    tokens, and deaths among them, on each side (with and without the trait); below that
    its effect cannot be estimated and it is left out, with the reason in study.json."""

    min_trait_tokens: int = 10
    min_trait_deaths: int = 5


DEFAULT_RULES = DeathRules()
DEFAULT_MODEL = ModelSpec()
DEFAULT_COHORTS = CohortSpec()
