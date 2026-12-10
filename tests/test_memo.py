"""The Solana Memo script, offline: the transaction it signs and how it reads one back."""

import base64
import importlib.util
from pathlib import Path

import pytest

solders = pytest.importorskip("solders")
from solders.keypair import Keypair  # noqa: E402
from solders.transaction import Transaction  # noqa: E402

spec = importlib.util.spec_from_file_location("memo_hash", Path(__file__).parents[1] / "scripts" / "memo_hash.py")
memo_hash = importlib.util.module_from_spec(spec)
spec.loader.exec_module(memo_hash)

DIGEST = "ab" * 32
BLOCKHASH = "11111111111111111111111111111111"


def test_built_transaction_is_one_signed_memo_carrying_the_hash(tmp_path, monkeypatch):
    kp = Keypair()
    key = tmp_path / "id.json"
    key.write_text(str(list(bytes(kp))))
    monkeypatch.setattr(memo_hash, "rpc", lambda url, m, p: {"value": {"blockhash": BLOCKHASH}})
    text = memo_hash.memo_text(DIGEST)
    payer, _, raw = memo_hash.build(key, "http://unused", text)

    tx = Transaction.from_bytes(base64.b64decode(raw))
    assert payer == kp.pubkey() and tx.message.account_keys[0] == kp.pubkey()
    tx.verify()  # signed by the wallet
    (ix,) = tx.message.instructions
    assert str(tx.message.account_keys[ix.program_id_index]) == memo_hash.MEMO_PROGRAM
    assert bytes(ix.data).decode() == text
    assert memo_hash.carries([text], DIGEST)


def _parsed_tx(top=(), inner=()):
    ix = lambda prog, parsed: {"programId": prog, "parsed": parsed}
    return {
        "transaction": {"message": {"instructions": [ix(*i) for i in top]}},
        "meta": {"innerInstructions": [{"index": 0, "instructions": [ix(*i) for i in inner]}]},
    }


def test_reads_memos_top_level_and_inner_and_ignores_other_programs():
    m = memo_hash.MEMO_PROGRAM
    tx = _parsed_tx(top=[("11111111111111111111111111111111", {"type": "transfer"}), (m, "first")],
                    inner=[(m, "second")])
    assert memo_hash.memos_in(tx) == ["first", "second"]


def test_hash_must_match_exactly():
    text = memo_hash.memo_text(DIGEST)
    assert not memo_hash.carries([text], "cd" * 32)
    assert not memo_hash.carries([text], DIGEST[:-2])  # a prefix is not a match
    assert not memo_hash.carries([], DIGEST)
