"""Check exact block data coverage and observed spends from BSV wire data."""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import pack
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from yns_bsv_coverage import REQUEST_SCHEMA, verify_coverage


CHECKOUT = os.environ.get("YNS_4THGRAPH_CHECKOUT")
# BSV mainnet: bitcoin-sv src/chainparams.cpp, CreateGenesisBlock and MainParams.
GENESIS_ID = "000000000019d6689c085ae165831e934ff763ae46a2a6c172b3f1b60a8ce26f"
GENESIS_MERKLE = "4a5e1e4baab89f3a32518a88c31bc87f618f76673e2cc77ab2127b7afdeda33b"
GENESIS_INPUT = bytes.fromhex(
    "04ffff001d0104455468652054696d65732030332f4a616e2f3230303920"
    "4368616e63656c6c6f72206f6e206272696e6b206f66207365636f6e6420"
    "6261696c6f757420666f722062616e6b73"
)
GENESIS_LOCK = bytes.fromhex(
    "4104678afdb0fe5548271967f1a67130b7105cd6a828e03909a67962e0ea1f61deb"
    "649f6bc3f4cef38c4f35504e51ec112de5c384df7ba0b8d578a4c702b6bf11d5fac"
)


def hash256(data):
    return sha256(sha256(data).digest()).digest()


def tx(prevout=bytes(32), vout=0xFFFFFFFF, unlock=b"\x01\x01", value=5_000_000_000, lock=b"\x51"):
    return b"".join([
        pack("<I", 1), b"\x01", prevout, pack("<I", vout),
        bytes([len(unlock)]), unlock, b"\xff" * 4,
        b"\x01", pack("<Q", value), bytes([len(lock)]), lock, bytes(4),
    ])


def block(previous, raws, nonce):
    """Build a synthetic header using the Bitcoin duplicate-last Merkle rule."""
    nodes = [hash256(raw) for raw in raws]
    while len(nodes) > 1:
        if len(nodes) % 2:
            nodes.append(nodes[-1])
        nodes = [hash256(left + right) for left, right in zip(nodes[::2], nodes[1::2], strict=True)]
    header = pack("<I", 1) + previous + nodes[0] + pack("<III", 1_500_000_000, 0x207FFFFF, nonce)
    return {
        "header_hex": header.hex(),
        "transactions": [raw.hex() for raw in raws],
    }, hash256(header)


def request(blocks, *watched):
    return {"schema": REQUEST_SCHEMA, "blocks": blocks, "tracked_outpoints": list(watched)}


@unittest.skipUnless(CHECKOUT, "set YNS_4THGRAPH_CHECKOUT to the pinned 4thGraph checkout")
class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.anchor = bytes([42]) * 32
        self.created = tx(bytes([7]) * 32, 3, value=500)
        self.first, first_hash = block(self.anchor, [tx(), self.created], 1)
        self.spend = tx(hash256(self.created), 0, unlock=b"", value=400, lock=b"\x6a")
        self.second, second_hash = block(
            first_hash, [tx(unlock=b"\x01\x02"), self.spend, tx(bytes([8]) * 32, 1, value=10)], 2,
        )
        self.target = second_hash[::-1].hex()
        self.counts = {first_hash[::-1].hex(): 2, self.target: 3}
        self.watched = {"txid": hash256(self.created)[::-1].hex(), "vout": 0}

    def verify_range(self, blocks, counts=None):
        return verify_coverage(
            request(blocks, self.watched),
            CHECKOUT,
            target=self.target,
            transaction_counts=self.counts if counts is None else counts,
            anchor=self.anchor[::-1].hex(),
        )

    def test_backend_is_used_inside_the_checkout_session(self):
        from yns_fourthgraph import _backend
        from yns_namespace import _ACTIVE

        tx_api, _ = _backend(CHECKOUT)
        original = tx_api.hash256
        checked = []

        def hash_in_session(data):
            state = _ACTIVE.get()
            self.assertTrue(state is not None and state["active"])
            checked.append(True)
            return original(data)

        with patch.object(tx_api, "hash256", side_effect=hash_in_session):
            self.verify_range([self.first, self.second])
        self.assertTrue(checked)

    def test_nested_operations_only_scan_at_the_outer_boundary(self):
        import yns_namespace

        with patch.object(yns_namespace, "validate_checkout", wraps=yns_namespace.validate_checkout) as validate:
            with yns_namespace.approved_session(CHECKOUT):
                self.verify_range([self.first, self.second])
                self.verify_range([self.first, self.second])
        scans = [call for call in validate.call_args_list if call.kwargs.get("force")]
        self.assertEqual(len(scans), 2)

    def test_genesis_exact_wire_and_display_byte_order(self):
        raw = tx(unlock=GENESIS_INPUT, lock=GENESIS_LOCK)
        header = (
            pack("<I", 1) + bytes(32) + bytes.fromhex(GENESIS_MERKLE)[::-1]
            + pack("<III", 1231006505, 0x1D00FFFF, 2083236893)
        )
        receipt = verify_coverage(
            request([{"header_hex": header.hex(), "transactions": [raw.hex()]}]),
            CHECKOUT,
            target=GENESIS_ID,
            transaction_counts={GENESIS_ID: 1},
        )
        self.assertEqual(receipt["blocks"], [{
            "block_hash": GENESIS_ID, "previous_block_hash": "00" * 32, "transaction_count": 1,
        }])
        self.assertEqual(receipt["spends"], [])

    def test_range_reports_actual_spend_even_without_yns_successor(self):
        receipt = self.verify_range([self.first, self.second])
        self.assertEqual(receipt["scope"], "selected-header-and-count-transaction-coverage")
        self.assertEqual([row["transaction_count"] for row in receipt["blocks"]], [2, 3])
        self.assertEqual(receipt["spends"], [{
            "outpoint": self.watched,
            "block_hash": self.target,
            "transaction_index": 1,
            "spending_txid": hash256(self.spend)[::-1].hex(),
            "input_index": 0,
        }])

    def test_cannot_omit_reorder_or_replace_transactions(self):
        for change in ("omitted", "reordered", "replaced"):
            error = "transaction count mismatch" if change == "omitted" else "Merkle root mismatch"
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, error):
                altered = deepcopy(self.second)
                rows = altered["transactions"]
                if change == "omitted":
                    rows.pop(1)
                elif change == "reordered":
                    rows[1], rows[2] = rows[2], rows[1]
                else:
                    rows[1] = tx(bytes([9]) * 32, 0, value=400).hex()
                self.verify_range([self.first, altered])

    def test_duplicate_padding_ambiguity_is_rejected(self):
        # Appending the odd leaf leaves the claimed Merkle root unchanged.
        altered = deepcopy(self.second)
        altered["transactions"].append(altered["transactions"][-1])
        with self.assertRaisesRegex(ValueError, "transaction count mismatch"):
            self.verify_range([self.first, altered])
        # Even when counts match, duplicated transaction IDs are rejected.
        with self.assertRaisesRegex(ValueError, "duplicate transaction ID"):
            self.verify_range([self.first, altered], self.counts | {self.target: 4})

    def test_requires_authenticated_transaction_count_for_each_selected_block(self):
        with self.assertRaisesRegex(ValueError, "no independently authenticated transaction count"):
            self.verify_range([self.first, self.second], {self.target: 3})
        with self.assertRaisesRegex(ValueError, "transaction count mismatch"):
            self.verify_range([self.first, self.second], self.counts | {self.target: 4})
        with self.assertRaisesRegex(ValueError, "transaction count must be an integer"):
            self.verify_range([self.first, self.second], self.counts | {self.target: True})

    def test_provider_request_cannot_supply_authenticated_counts(self):
        spec = request([self.second]) | {"transaction_counts": {self.target: 3}}
        with self.assertRaisesRegex(ValueError, "unknown fields"):
            verify_coverage(spec, CHECKOUT, target=self.target, transaction_counts={})

    def test_cannot_skip_anchor_or_use_provider_selected_tip(self):
        with self.assertRaisesRegex(ValueError, "do not connect to the anchor"):
            self.verify_range([self.second])
        with self.assertRaisesRegex(ValueError, "independently selected target"):
            verify_coverage(request([self.second]), CHECKOUT, target="11" * 32, transaction_counts=self.counts)
        with self.assertRaisesRegex(ValueError, "requires an independently selected anchor"):
            verify_coverage(
                request([self.first, self.second]), CHECKOUT, target=self.target, transaction_counts=self.counts,
            )

    def test_exact_but_noncanonical_wire_is_rejected(self):
        raw = tx()
        noncanonical = raw[:4] + b"\xfd\x01\x00" + raw[5:]
        selected, selected_hash = block(self.anchor, [noncanonical], 3)
        target = selected_hash[::-1].hex()
        with self.assertRaisesRegex(ValueError, "noncanonical CompactSize"):
            verify_coverage(request([selected]), CHECKOUT, target=target, transaction_counts={target: 1})

    def test_noop_range_requires_same_trusted_endpoints(self):
        anchor = self.anchor[::-1].hex()
        receipt = verify_coverage(request([]), CHECKOUT, target=anchor, anchor=anchor, transaction_counts={})
        self.assertEqual(receipt["blocks"], [])
        self.assertEqual(receipt["spends"], [])
        with self.assertRaisesRegex(ValueError, "empty range requires"):
            verify_coverage(request([]), CHECKOUT, target=self.target, anchor=anchor, transaction_counts={})

    def test_coinbase_null_outpoint_is_not_a_watchable_utxo(self):
        fake = {"txid": "00" * 32, "vout": 0xFFFFFFFF}
        with self.assertRaisesRegex(ValueError, "coinbase null outpoint"):
            verify_coverage(request([self.second], fake), CHECKOUT, target=self.target, transaction_counts=self.counts)

    def test_cli_reads_counts_from_an_independent_json_file(self):
        script = Path(__file__).resolve().parents[1] / "python" / "yns_bsv_coverage.py"
        command = [sys.executable, str(script), "--fourthgraph", CHECKOUT, "--target", self.target]
        payload = json.dumps(request([self.second], self.watched))
        missing = subprocess.run(command + ["-"], input=payload, text=True, capture_output=True)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("--transaction-counts", missing.stderr)
        with TemporaryDirectory() as directory:
            counts_file = Path(directory) / "counts.json"
            counts_file.write_text(json.dumps({self.target: 3}), encoding="utf-8")
            result = subprocess.run(
                command + ["--transaction-counts", str(counts_file), "-"],
                input=payload, text=True, capture_output=True, check=True,
            )
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["blocks"][0]["transaction_count"], 3)
        self.assertEqual(receipt["spends"][0]["outpoint"], self.watched)


if __name__ == "__main__":
    unittest.main()
