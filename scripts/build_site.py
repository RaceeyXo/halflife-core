"""Publish the study to the Half-Life Index site (docs/, served by GitHub Pages).

    python scripts/build_site.py                      # out/study.json + data/day1_report.json
    python scripts/build_site.py --memo-tx <signature> # after the study hash is on Solana

Copies study.json byte for byte, so the SHA-256 the site shows is the hash of the file it
serves, and extracts the Megafilter retention measurements from the day-1 report. Nothing
token-level (lives.csv) is published.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--study", default=str(ROOT / "out" / "study.json"))
    p.add_argument("--report", default=str(ROOT / "data" / "day1_report.json"))
    p.add_argument("--out", default=str(ROOT / "docs"))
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

    meta = {
        "study_sha256": digest,
        "memo_tx": args.memo_tx,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
    }
    (out / "meta.json").write_bytes(json.dumps(meta, indent=2).encode("utf-8"))
    print(f"site data written to {out}; sha256(study.json) = {digest}")


if __name__ == "__main__":
    main()
