"""Publish the study to the Half-Life Index site (docs/, served by GitHub Pages).

    python scripts/build_site.py                      # out/study.json + data/day1_report.json
    python scripts/build_site.py --memo-tx <signature> # after the study hash is on Solana

Copies study.json byte for byte, so the SHA-256 the site shows is the hash of the file it
serves, and extracts the Megafilter retention measurements from the day-1 report. Nothing
token-level (lives.csv) is published. It also writes registry.json: counts of the births
the capture recorded (pools per hour), from the registry folder.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def registry_summary(path: Path) -> dict | None:
    """Pools and tokens captured, and births per UTC hour, for the site's registry panel."""
    import sys

    import pandas as pd

    sys.path.insert(0, str(ROOT))
    from halflife import registry

    reg = registry.load(path)
    if reg.empty:
        return None
    born = pd.to_datetime(reg["created_at"], utc=True, errors="coerce").dropna()
    hours = born.dt.floor("h").value_counts().sort_index()
    # Whole hours only: the first and last hour of the registry are partly captured.
    hours = hours.iloc[1:-1].reindex(pd.date_range(hours.index[1], hours.index[-2], freq="h"), fill_value=0)
    return {
        "pools": int(len(reg)),
        "tokens": int(reg["base_mint"].nunique()),
        "first_birth": born.min().isoformat(),
        "last_birth": born.max().isoformat(),
        "births_per_hour": [{"hour": h.isoformat(), "pools": int(n)} for h, n in hours.items()],
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--study", default=str(ROOT / "out" / "study.json"))
    p.add_argument("--report", default=str(ROOT / "data" / "day1_report.json"))
    p.add_argument("--out", default=str(ROOT / "docs"))
    p.add_argument("--registry", default=str(ROOT / "data" / "registry"))
    p.add_argument("--memo-tx", default=None, help="Solana Memo transaction holding the study hash")
    args = p.parse_args()

    out = Path(args.out) / "data"
    out.mkdir(parents=True, exist_ok=True)

    study = Path(args.study).read_bytes()
    json.loads(study)  # refuse to publish a broken file
    (out / "study.json").write_bytes(study)
    digest = hashlib.sha256(study).hexdigest()

    retention = None
    report_path = Path(args.report)
    if report_path.exists():
        report = json.loads(report_path.read_text())
        if report.get("retention_by_age"):
            measured = datetime.fromtimestamp(report_path.stat().st_mtime, timezone.utc)
            retention = {
                "measured_at": measured.isoformat(timespec="minutes"),
                "by_age": report["retention_by_age"],
            }
    (out / "retention.json").write_bytes(json.dumps(retention, indent=2).encode("utf-8"))

    registry = registry_summary(Path(args.registry))
    if registry:
        (out / "registry.json").write_bytes(json.dumps(registry, indent=2).encode("utf-8"))

    meta = {
        "study_sha256": digest,
        "memo_tx": args.memo_tx,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
    }
    (out / "meta.json").write_bytes(json.dumps(meta, indent=2).encode("utf-8"))
    print(f"site data written to {out}; sha256(study.json) = {digest}")


if __name__ == "__main__":
    main()
