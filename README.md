# Half-Life birth registry

Every Solana pool the Half-Life capture saw within hours of its creation, one gzipped CSV
per capture run (`<UTC time>-<source>-<id>.csv.gz`). Columns: pool_address, pool_name, dex,
base_mint, quote_mint, created_at, discovered_at, age_hours_at_capture. Identity and timing
only; the study reads each token's history from the CoinGecko API when it is fitted.

Written by `python -m halflife capture` on the `main` branch. Not edited by hand.
