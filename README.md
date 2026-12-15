# halflife-core

**An actuarial life table for Solana tokens.** Half-Life measures how long Solana tokens
survive after launch, what kills them, and which launch traits predict an early death. It
uses survival analysis (Kaplan–Meier, log-rank, Cox proportional hazards) on CoinGecko
onchain data.

**Live site: [Half-Life Index](https://raceeyxo.github.io/halflife-core/)**, a public research
site for anyone who trades, lists or writes about new Solana tokens and wants base rates
instead of anecdotes. This repo holds both the engine and the site.

Built for **Long Tail: a CoinGecko API Hackathon on Solana** (1–15 Dec 2026). All code was
written from 8 Dec 2026.

> Powered by [CoinGecko API](https://www.coingecko.com/en/api/).

## Findings (study of 15 Dec 2026)

A hash sample of 11,098 Solana tokens launched 9-11 Dec 2026, followed to 15 Dec:

- **96.3% were dead within a day** of launch (95% CI 96.0-96.7%), and **99.1% within three
  days** (98.7-99.4%). A death here is three days in a row under $100 of trading, or a
  price collapse; most are quiet fades.
- **30% never really launched:** they never had a $100 day ("stillborn").
- **Venue matters.** Alive after one day: Raydium 9.0%, pump.fun/PumpSwap 3.6%, Meteora 1.6%
  (log-rank p < 10^-22).
- **Day-1 volume helps, up to a point.** Alive after one day: 2.6% under $10k of day-1
  volume, 14.9% at $10k-100k, 13.1% over $100k. In the Cox model each 10x more day-1 volume
  cuts the hazard by 43% (HR 0.57, 95% CI 0.56-0.59).

Full results: [study.json](docs/data/study.json), shown on the
[Half-Life Index](https://raceeyxo.github.io/halflife-core/).

### Screenshots

![Overview: headline, dead-within meters, births captured, median life](docs/screenshots/1-overview.png)
![Survival curve, causes of death, totals and launch venues](docs/screenshots/2-curve-causes-venues.png)
![Launch traits, launch-day volume and the Megafilter survivorship test](docs/screenshots/3-traits-volume-megafilter.png)

<img src="docs/screenshots/4-phone.png" alt="The site on a phone" width="260">

## How it works

1. **Capture births while they are young.** `GET /onchain/pools/megafilter` with
   `pool_created_hour_min/max` lists Solana pools born in a time window, but it stops
   listing pools as they go inactive. Against a cohort 2-24 hours old, births listed per
   minute were down 45-75% by day 7 and 99% by day 30 (single one-hour windows on 9 and 10
   Dec 2026; day 3 ranged from -30% to +15%, within the swing of launch rates between
   hours). A cohort read from Megafilter weeks later is mostly survivors.
   `scripts/day1_check.py` re-measures this. So `capture` runs every hour, fully pages
   each hour of births while it is a few hours old, and appends every pool to a birth
   registry (`data/registry/`, one compressed part file per capture run) with the age at which it was seen. Only pools captured
   within 24 hours of birth enter the study. Each token is represented by its earliest pool.
2. **Read each life.** `GET /onchain/networks/solana/pools/{pool}/ohlcv/day` gives daily
   price and volume from birth, and keeps serving pools Megafilter has dropped. CoinGecko
   sends no candle for a day without trades and none after a pool's last trade, so those
   days are filled with zero volume at the last close up to the data cut-off.
3. **Apply the death rules** (all published, all parameters in `halflife/config.py`):
   - **fade:** daily volume under $100 for 3 days in a row; death is the first quiet day.
     Three days rather than seven so that fade deaths among cohorts captured from 9 Dec 2026
     are observable before the 15 Dec cut-off. The cost, measured on 265 older pools: 10% of
     pools quiet for 3 days later traded over $1,000 on 3+ days, against 5% after 7 days.
   - **collapse:** close at or below 5% of its running peak.
   - **rug:** a collapse in which the price fell 80% or more in one day.
   - **stillborn:** a death by any rule above, in a token that never had a $100 day before
     it died. It never really launched; the death day is unchanged, only the cause differs.
   A fade takes 3 days to confirm, so each token's last 2 days are left out of the study, for
   every rule. A token not known to be dead by then is **right-censored** midway through its
   last confirmed day: it counts as alive up to there and no more. Counting the last 2 days
   would make tokens that had just gone quiet look like survivors, and recent launches look
   safer than older ones. A token enters once 2 of its days are confirmed, so one-day
   survival is observed for every token.
4. **Estimate survival.** Kaplan–Meier curves with 95% Greenwood bands (log(-log)
   transform), log-rank tests between cohorts, and a Cox model on launch traits.
5. **Validate out of time.** Fit on older tokens, test on newer ones: Harrell's C-index and
   a calibration table (predicted vs Kaplan–Meier observed survival, by decile). In the
   15 Dec study the model ranks tokens well (C-index 0.97, flattered because a token's
   launch-day volume also decides whether it is stillborn) but its probabilities are far
   too high: it predicts 30% one-day survival where 1.5% was observed. Read its scores as
   a ranking, not as odds.
6. **Score live tokens.** `model.json` holds the coefficients and Breslow baseline, so any
   token gets P(alive in 30 days | alive now at age a, traits) without refitting.

Only traits known on day 1 enter the model (day-1 volume, day-1 price range, quote token,
DEX, weekend launch). Today's liquidity or holder count would leak the outcome into the
predictors. A yes/no trait enters only if at least 10 tokens and 5 deaths sit on each side
of it; the DEX dummies share one baseline group, which must meet the same bar, or the
largest DEX family is folded into it. Traits left out are listed, with the reason, in
`study.json` under `traits_left_out`.

### How CoinGecko API is used

CoinGecko API supplies every market figure in the study: who was born, how each token
traded, and which pools it moved to. Without it there is no product.

| Endpoint | Powers |
| --- | --- |
| `/onchain/pools/megafilter` | Cohort discovery, pool age, DEX, current liquidity |
| `/onchain/networks/solana/pools/{pool}/ohlcv/day` | Each token's daily life history |
| `/onchain/networks/solana/tokens/{token}/pools` | All of a token's pools, so a launchpad graduate is not counted dead |
| `/onchain/networks/solana/pools/multi/{addresses}` | Current pool state, checked by `scripts/day1_check.py` |
| `/onchain/networks/solana/tokens/{token}/holders_chart` | Holder history (in the engine, not used by the published study) |

### How Solana is used

The study is built entirely on Solana onchain data: every pool created, every token mint and
every day of trading it follows is on Solana, read through CoinGecko API. Tokens are followed
by mint address across launchpads and DEXes (pump.fun, PumpSwap, Meteora, Raydium, Orca and
others), so a launchpad graduate keeps one life history.

The engine can also read mint and freeze authorities from Solana RPC (`collect --mint-check`)
and write a study's SHA-256 to Solana in a signed Memo transaction (`scripts/memo_hash.py`).
The site links the Memo when a study has one. The send and verify path was tested on
[devnet](https://explorer.solana.com/tx/3TJKWaP3zVa12qwgTckJXwAK1ab2KT56pJmz1FTwzuD6SSYoNr8dEBN1A5dJZJooy8BfjgQhoa7BSgnWSfSt9Wbt?cluster=devnet)
with an earlier pilot study.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # add your CoinGecko API key

python scripts/day1_check.py    # feasibility checks, writes data/day1_report.json
python -m halflife capture --from-hours 1 --to-hours 24        # backfill the last day of births
scripts\capture_hourly.cmd      # then hourly (Windows Task Scheduler), or cron the same command
python scripts/sync_registry.py pull     # merge births the cloud capture recorded
python -m halflife collect --registry data/registry --sample-fraction 0.05   # follow a hash sample
python -m halflife fit --horizon 1    # writes out/study.json, out/model.json
python -m pytest -q
```

Publish to the Half-Life Index site (`docs/`, served by GitHub Pages from the main branch):

```bash
python scripts/build_site.py                        # copies out/study.json + retention into docs/data
python scripts/build_site.py --memo-tx <signature>  # once the study hash is on Solana
python -m http.server --directory docs              # preview at http://localhost:8000
```

The `study` workflow (Actions → study → Run workflow) does the same follow-up and fit in the
cloud and leaves `study.json` and `model.json` as a run artifact.

### Capture without this machine

`.github/workflows/capture.yml` runs the capture hourly on GitHub Actions (pools born 1–12
hours ago, so a late or skipped run is caught by the next). It needs the repository secret
`COINGECKO_API_KEY`; set the variable `COINGECKO_KEY_TYPE` to `demo` for a demo key.

The registry lives on the `registry` branch as one gzipped part file per capture run, and
`data/registry` is a worktree of that branch. Every source pulls before it captures and
pushes its new part files after (`scripts/sync_registry.py`), so the laptop and the cloud
job fill one registry and a power cut loses nothing. Part files never change, so sources
never conflict; a pool keeps its earliest sighting. The registry holds identity and timing
only (no CoinGecko market figures).

```bash
python scripts/sync_registry.py setup    # once per machine
python scripts/sync_registry.py pull     # before collect, to get the cloud job's births
```

### Put the study hash on Solana

```bash
pip install -r requirements-memo.txt
python scripts/memo_hash.py                        # dry run: build, simulate, show fee and memo
python scripts/memo_hash.py --send                 # sign with ~/.config/solana/id.json and send
python scripts/memo_hash.py --verify <signature>   # anyone: check the memo against the site's study.json
```

The memo reads `Half-Life Index study sha256:<hash> <site>`, signed by the publishing wallet.
The fee is about 0.000005 SOL. `--send` then records the signature on the site.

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
  fetch.py      Megafilter capture and cohorts, pool OHLCV, holders, mint authorities
  registry.py   birth registry: pools captured young, hash sampling for follow-up
  death.py      daily history -> (duration, event, cause)
  dataset.py    survival dataset and launch traits
  survival.py   Kaplan-Meier, log-rank, Cox PH, C-index, calibration (numpy + scipy)
  analysis.py   the full study and JSON export
  score.py      score a live token from model.json
  synthetic.py  synthetic lives for tests and offline work
scripts/       day-1 checks, registry sync, site build, Solana memo
docs/          the Half-Life Index site (GitHub Pages)
tests/
```

Scores are statistics about past tokens, not predictions or financial advice.
