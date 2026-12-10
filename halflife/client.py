"""CoinGecko API client: disk cache, rate limit, retry with backoff.

Every response is cached to disk keyed by path and params, so a rerun costs no API calls
and the site keeps working after the free Analyst key expires on 31 Dec.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import requests

from . import config


class CoinGeckoError(RuntimeError):
    def __init__(self, status: int, path: str, body: str):
        super().__init__(f"CoinGecko {status} on {path}: {body[:300]}")
        self.status = status
        self.path = path


class CoinGeckoClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        key_header: str | None = None,
        cache_dir: Path | None = None,
        max_rpm: int | None = None,
        session: requests.Session | None = None,
    ):
        self.api_key = api_key if api_key is not None else config.CG_API_KEY
        self.base_url = (base_url or config.CG_BASE_URL).rstrip("/")
        self.key_header = key_header or config.CG_KEY_HEADER
        self.cache_dir = Path(cache_dir or config.CACHE_DIR)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = 60.0 / float(max_rpm or config.CG_MAX_RPM)
        self.session = session or requests.Session()
        self._last_call = 0.0
        self.calls_made = 0
        self.cache_hits = 0

    # ---- cache -------------------------------------------------------------
    def _cache_path(self, path: str, params: dict[str, Any]) -> Path:
        key = json.dumps([path, sorted(params.items())], default=str)
        digest = hashlib.sha256(key.encode()).hexdigest()[:24]
        safe = path.strip("/").replace("/", "_")[:80]
        return self.cache_dir / f"{safe}__{digest}.json"

    # ---- request -----------------------------------------------------------
    def get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        use_cache: bool = True,
        write_cache: bool = True,
        max_retries: int = 5,
    ) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        cache_file = self._cache_path(path, params)
        if use_cache and cache_file.exists():
            self.cache_hits += 1
            return json.loads(cache_file.read_text())

        if not self.api_key:
            raise RuntimeError("COINGECKO_API_KEY is not set. Copy .env.example to .env and add it.")

        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {self.key_header: self.api_key, "accept": "application/json"}
        delay = 2.0
        for attempt in range(max_retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
            try:
                resp = self.session.get(url, params=params, headers=headers, timeout=30)
            except requests.RequestException:  # dropped connections happen on long runs
                if attempt == max_retries:
                    raise
                time.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            self.calls_made += 1
            if resp.status_code == 200:
                data = resp.json()
                if write_cache:
                    cache_file.write_text(json.dumps(data))
                return data
            # Megafilter sometimes answers a valid request with a spurious 400 (seen 10 Dec
            # 2026: "include_unknown_honeypot_tokens", never sent); the same request then
            # succeeds. Retry a 400 twice before treating it as a real client error.
            transient_400 = resp.status_code == 400 and attempt < min(2, max_retries)
            if transient_400 or (resp.status_code in (429, 500, 502, 503, 504) and attempt < max_retries):
                retry_after = resp.headers.get("retry-after")
                time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else delay)
                delay = min(delay * 2, 60)
                continue
            raise CoinGeckoError(resp.status_code, path, resp.text)
        raise CoinGeckoError(-1, path, "retries exhausted")  # pragma: no cover


def solana_rpc(method: str, params: list[Any], url: str | None = None) -> Any:
    """Minimal JSON-RPC call to a Solana node."""
    resp = requests.post(
        url or config.SOLANA_RPC_URL,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        timeout=30,
    )
    resp.raise_for_status()
    body = resp.json()
    if "error" in body:
        raise RuntimeError(f"Solana RPC error: {body['error']}")
    return body["result"]
