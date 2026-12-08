# halflife-core

**An actuarial life table for Solana tokens.** Half-Life measures how long Solana tokens
survive after launch, what kills them, and which launch traits predict an early death. It
uses survival analysis (Kaplan–Meier, log-rank, Cox proportional hazards) on CoinGecko
onchain data.

This repo is the shared engine. Three separate products are built on it:

| Product | Track | What it adds |
| --- | --- | --- |
| Half-Life Index | Analytics, Data & Media | Public research site and weekly Solana Mortality Report |
| Graveyard | Seeker Mobile Apps | Finds dead tokens in a wallet and closes their accounts to reclaim SOL rent |
| Mortician | AI Agents | An agent that watches births and deaths and serves survival scores, paid in USDC via x402 |

Built for **Long Tail: a CoinGecko API Hackathon on Solana** (1–15 Dec 2026). All code was
written from 8 Dec 2026.

> Data by CoinGecko API.

## How it works

1. **Find cohorts.** `GET /onchain/pools/megafilter` with `pool_created_hour_min/max` lists
   every Solana pool born in a time window, fetched one hour at a time so a page cap cannot
   truncate a cohort. Each token is represented by its earliest pool.
2. **Read each life.** `GET /onchain/networks/solana/pools/{pool}/ohlcv/day` with
   `include_empty_intervals=true` gives daily price and volume from birth.
3. **Apply the death rules** (all published, all parameters in `halflife/config.py`):
   - **fade:** daily volume under $100 for 7 days in a row; death is the first quiet day.
   - **collapse:** close at or below 5% of its running peak.
   - **rug:** a collapse in which the price fell 80% or more in one day.
   - **drained:** liquidity today under $1,000 with no other rule fired; death is the day
     after the last day with real volume.
   A token still alive at the cut-off is **right-censored**: it counts as alive for the days
   observed and no more.
4. **Estimate survival.** Kaplan–Meier curves with 95% Greenwood bands (log(-log)
   transform), log-rank tests between cohorts, and a Cox model on launch traits.
5. **Validate out of time.** Fit on older tokens, test on newer ones: Harrell's C-index and
   a calibration table (predicted vs Kaplan–Meier observed survival, by decile).
6. **Score live tokens.** `model.json` holds the coefficients and Breslow baseline, so any
   token gets P(alive in 30 days | alive now at age a, traits) without refitting.

Only traits known on day 1 enter the model (day-1 volume, day-1 price range, quote token,
DEX, weekend launch). Today's liquidity or holder count would leak the outcome into the
predictors.

### CoinGecko endpoints used

| Endpoint | Powers |
| --- | --- |
| `/onchain/pools/megafilter` | Cohort discovery, pool age, DEX, current liquidity |
| `/onchain/networks/solana/pools/{pool}/ohlcv/day` | Each token's daily life history |
| `/onchain/networks/solana/tokens/{token}/holders_chart` | Holder decay (optional signal) |

### How Solana is used

Every pool, token and trade is Solana onchain data. Mint and freeze authorities are read
from Solana RPC. Each published study's SHA-256 is written to Solana in a Memo transaction,
so past numbers cannot be edited quietly.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # add your CoinGecko API key

python scripts/day1_check.py    # feasibility checks, writes data/day1_report.json
python -m halflife collect --from-hours 720 --to-hours 2880 --limit 500   # born 30-120 days ago
python -m halflife fit          # writes out/study.json, out/model.json
python -m pytest -q
```

No API key? Build against synthetic data (drawn from a known Cox model, **not real**):

```bash
python -m halflife sample
python -m halflife fit --lives data/sample/lives_synthetic.csv --out data/sample/out
```

Every API response is cached under `data/cache/`, so reruns cost no calls.

## Layout

```
halflife/
  config.py     death rules, cohort bands, API settings
  client.py     CoinGecko client: disk cache, rate limit, retry
  fetch.py      Megafilter cohorts, pool OHLCV, holders, mint authorities
  death.py      daily history -> (duration, event, cause)
  dataset.py    survival dataset and launch traits
  survival.py   Kaplan-Meier, log-rank, Cox PH, C-index, calibration (numpy + scipy)
  analysis.py   the full study and JSON export
  score.py      score a live token from model.json
  synthetic.py  synthetic lives for tests and offline work
scripts/day1_check.py
tests/
```

Scores are statistics about past tokens, not predictions or financial advice.
