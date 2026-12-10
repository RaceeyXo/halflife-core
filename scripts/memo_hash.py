"""Put the published study's SHA-256 on Solana in a Memo transaction, and check one.

The Memo is a timestamped public record that this exact study.json existed when it was
sent: anyone can hash the file the site serves and compare it to the memo on-chain.

    pip install -r requirements-memo.txt
    python scripts/memo_hash.py                       # dry run: build, simulate, show the fee
    python scripts/memo_hash.py --send                # sign with your wallet and send
    python scripts/memo_hash.py --verify <signature>  # check a memo against docs/data/study.json

The wallet is a Solana CLI keypair file (a JSON array of 64 numbers), by default
~/.config/solana/id.json; it must hold a little SOL for the fee (about 0.000005 SOL).
The script never prints or stores the key. After --send it records the signature on the
site with build_site.py --memo-tx.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from halflife import config  # noqa: E402

STUDY = ROOT / "docs" / "data" / "study.json"
META = ROOT / "docs" / "data" / "meta.json"
SITE = "https://raceeyxo.github.io/halflife-core/"
MEMO_PROGRAM = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"  # SPL Memo v2
RPC = {"mainnet": config.SOLANA_RPC_URL, "devnet": "https://api.devnet.solana.com"}
EXPLORER = {"mainnet": "https://explorer.solana.com/tx/{}", "devnet": "https://explorer.solana.com/tx/{}?cluster=devnet"}


def rpc(url: str, method: str, params: list) -> dict:
    r = requests.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=30)
    r.raise_for_status()
    body = r.json()
    if "error" in body:
        raise RuntimeError(f"{method}: {body['error'].get('message', body['error'])}")
    return body["result"]


def study_hash() -> str:
    """The hash of the file the site serves, checked against what the site claims."""
    digest = hashlib.sha256(STUDY.read_bytes()).hexdigest()
    claimed = json.loads(META.read_text(encoding="utf-8")).get("study_sha256")
    if claimed != digest:
        sys.exit(f"docs/data/meta.json claims {claimed} but study.json hashes to {digest}: run build_site.py")
    return digest


def memo_text(digest: str) -> str:
    return f"Half-Life Index study sha256:{digest} {SITE}"


def build(keypair_path: Path, url: str, memo: str):
    from solders.hash import Hash
    from solders.instruction import AccountMeta, Instruction
    from solders.keypair import Keypair
    from solders.message import Message
    from solders.pubkey import Pubkey
    from solders.transaction import Transaction

    try:
        kp = Keypair.from_bytes(bytes(json.loads(keypair_path.read_text())))
    except (OSError, ValueError) as exc:
        sys.exit(f"cannot read a Solana keypair from {keypair_path}: {type(exc).__name__}")
    blockhash = rpc(url, "getLatestBlockhash", [{"commitment": "finalized"}])["value"]["blockhash"]
    # The wallet signs the memo, so the record says who published it.
    ix = Instruction(Pubkey.from_string(MEMO_PROGRAM), memo.encode("utf-8"), [AccountMeta(kp.pubkey(), True, False)])
    msg = Message.new_with_blockhash([ix], kp.pubkey(), Hash.from_string(blockhash))
    tx = Transaction([kp], msg, Hash.from_string(blockhash))
    return kp.pubkey(), msg, base64.b64encode(bytes(tx)).decode()


def send(args: argparse.Namespace) -> None:
    url = RPC[args.cluster]
    digest = study_hash()
    memo = memo_text(digest)
    payer, msg, raw = build(Path(args.keypair).expanduser(), url, memo)
    balance = rpc(url, "getBalance", [str(payer)])["value"] / 1e9
    fee = (rpc(url, "getFeeForMessage", [base64.b64encode(bytes(msg)).decode()])["value"] or 0) / 1e9
    print(f"cluster:  {args.cluster}\nwallet:   {payer}\nbalance:  {balance:.9f} SOL\nfee:      {fee:.9f} SOL\nmemo:     {memo}")
    sim = rpc(url, "simulateTransaction", [raw, {"encoding": "base64", "commitment": "confirmed"}])["value"]
    if sim.get("err") in ("AccountNotFound", "InvalidAccountForFee") or balance < fee:
        sys.exit(f"the wallet has {balance:.9f} SOL on {args.cluster}: fund it with a little SOL first (fee {fee:.9f} SOL)")
    if sim.get("err"):
        sys.exit(f"simulation failed: {sim['err']}\n" + "\n".join(sim.get("logs") or []))
    print("simulation: ok")
    if not args.send:
        print("dry run: nothing sent. Add --send to sign and send it.")
        return
    sig = rpc(url, "sendTransaction", [raw, {"encoding": "base64", "preflightCommitment": "confirmed"}])
    print(f"sent:     {sig}")
    for _ in range(60):
        status = rpc(url, "getSignatureStatuses", [[sig]])["value"][0]
        if status and status.get("err"):
            sys.exit(f"transaction failed: {status['err']}")
        if status and status.get("confirmationStatus") in ("confirmed", "finalized"):
            break
        time.sleep(2)
    else:
        sys.exit(f"not confirmed after 2 minutes; check {EXPLORER[args.cluster].format(sig)}")
    print(f"confirmed: {EXPLORER[args.cluster].format(sig)}")
    if args.cluster == "mainnet":
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_site.py"), "--memo-tx", sig], check=True)
        print("site updated: commit and push docs/data/meta.json to publish the link")


def memos_in(tx: dict) -> list[str]:
    """Memo texts in a jsonParsed transaction: top-level memo instructions, and memos another
    program wrote on the way (inner instructions)."""
    ixs = list(tx["transaction"]["message"]["instructions"])
    ixs += [ix for inner in tx["meta"].get("innerInstructions") or [] for ix in inner["instructions"]]
    return [ix["parsed"] for ix in ixs if ix.get("programId") == MEMO_PROGRAM and isinstance(ix.get("parsed"), str)]


def carries(memos: list[str], digest: str) -> bool:
    """True when a memo names this exact hash as a whole word (not a prefix of a longer one)."""
    return any(f"sha256:{digest}" in m.split() for m in memos)


def verify(args: argparse.Namespace) -> None:
    url = RPC[args.cluster]
    digest = study_hash()
    tx = None
    for _ in range(10):  # a just-sent transaction can take a few seconds to be served
        tx = rpc(url, "getTransaction", [args.verify, {"encoding": "jsonParsed", "commitment": "confirmed",
                                                        "maxSupportedTransactionVersion": 1}])
        if tx:
            break
        time.sleep(3)
    if not tx:
        sys.exit("transaction not found on " + args.cluster)
    if tx["meta"].get("err"):
        sys.exit(f"transaction failed on-chain: {tx['meta']['err']}")
    memos = memos_in(tx)
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(tx["blockTime"])) if tx.get("blockTime") else "unknown"
    signer = tx["transaction"]["message"]["accountKeys"][0]["pubkey"]
    print(f"memo:     {memos[0] if memos else '(none)'}\nsigned by: {signer}\nat:       {when}\nstudy:    {digest}")
    if not carries(memos, digest):
        sys.exit("MISMATCH: the memo does not carry this study's hash")
    print("MATCH: the published study.json is the one recorded on-chain")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keypair", default="~/.config/solana/id.json", help="Solana CLI keypair file")
    ap.add_argument("--cluster", choices=sorted(RPC), default="mainnet")
    ap.add_argument("--send", action="store_true", help="sign and send (default: dry run)")
    ap.add_argument("--verify", metavar="SIGNATURE", help="check a memo transaction against the study")
    args = ap.parse_args()
    verify(args) if args.verify else send(args)


if __name__ == "__main__":
    main()
