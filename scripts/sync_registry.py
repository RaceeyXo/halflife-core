"""Keep the birth registry on GitHub, so capture survives this machine being off.

data/registry is a git worktree of the repo's `registry` branch. Every capture source (this
laptop, the hourly GitHub Actions job) pulls the branch before it captures and pushes the
part files it wrote afterwards. Part files have unique names and never change, so pulls and
pushes from several sources never conflict, and registry.load merges them.

    python scripts/sync_registry.py setup          # once per machine: create the worktree
    python scripts/sync_registry.py pull           # fetch parts other sources wrote
    python scripts/sync_registry.py push --source local
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REG = ROOT / "data" / "registry"
BRANCH = "registry"
README = """# Half-Life birth registry

Every Solana pool the Half-Life capture saw within hours of its creation, one gzipped CSV
per capture run (`<UTC time>-<source>-<id>.csv.gz`). Columns: pool_address, pool_name, dex,
base_mint, quote_mint, created_at, discovered_at, age_hours_at_capture. Identity and timing
only; the study reads each token's history from the CoinGecko API when it is fitted.

Written by `python -m halflife capture` on the `main` branch. Not edited by hand.
"""


def git(*args: str, cwd: Path = REG, check: bool = True) -> subprocess.CompletedProcess:
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and res.returncode != 0:
        sys.exit(f"git {' '.join(args)} failed:\n{res.stderr.strip()}")
    return res


def is_worktree() -> bool:
    return (REG / ".git").exists()


def setup() -> None:
    if is_worktree():
        return
    if REG.exists() and any(REG.iterdir()):
        sys.exit(f"{REG} holds files but is not a worktree of '{BRANCH}': move them aside first")
    git("worktree", "prune", cwd=ROOT, check=False)
    has_remote = git("fetch", "-q", "origin", BRANCH, cwd=ROOT, check=False).returncode == 0
    if has_remote:
        git("worktree", "add", "-q", "-B", BRANCH, str(REG), f"origin/{BRANCH}", cwd=ROOT)
        git("branch", "-q", f"--set-upstream-to=origin/{BRANCH}", BRANCH)
    else:
        git("worktree", "add", "-q", "--orphan", "-b", BRANCH, str(REG), cwd=ROOT)
        (REG / "README.md").write_bytes(README.encode("utf-8"))
        git("add", "README.md")
        git("commit", "-q", "-m", "Start the birth registry")
    print(f"registry worktree ready at {REG} on branch {BRANCH}")


def pull() -> None:
    setup()
    if git("ls-remote", "--exit-code", "origin", BRANCH, check=False).returncode == 0:
        git("pull", "-q", "--rebase", "origin", BRANCH)
    print(f"registry: {len(list(REG.glob('*.csv.gz')))} part files")


def push(source: str) -> None:
    setup()
    git("add", "--", ":(glob)*.csv.gz")
    staged = git("diff", "--cached", "--name-only").stdout.split()
    if staged:
        git("commit", "-q", "-m", f"Add {len(staged)} capture part file(s) from {source}")
    for _ in range(4):  # another source may have pushed in between: rebase and retry
        if git("push", "-q", "origin", f"HEAD:{BRANCH}", check=False).returncode == 0:
            print(f"registry: pushed {len(staged)} new part file(s)")
            return
        git("pull", "-q", "--rebase", "origin", BRANCH)
    sys.exit("registry push failed after 4 attempts")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["setup", "pull", "push"])
    ap.add_argument("--source", default="local")
    args = ap.parse_args()
    {"setup": setup, "pull": pull, "push": lambda: push(args.source)}[args.action]()


if __name__ == "__main__":
    main()
