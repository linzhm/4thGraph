"""Path identity checks; these do not replace node or WASM acceptance."""

from contextlib import nullcontext
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from yns_path_source import ALPHABET, MASK_SIZE, MAX_STEPS, PathPolicy, verify_path_allocation


@dataclass(frozen=True)
class Input:
    txid: bytes
    vout: int

    def outpoint(self):
        return self.txid + self.vout.to_bytes(4, "little")


@dataclass(frozen=True)
class Output:
    value: int
    script: bytes


@dataclass(frozen=True)
class Transaction:
    inputs: tuple
    outputs: tuple
    key: bytes

    def txid_wire(self):
        return sha256(self.key).digest()


class PathSourceTests(unittest.TestCase):
    def setUp(self):
        self.tx = SimpleNamespace(Input=Input, Output=Output)
        self.feed = SimpleNamespace(tx=self.tx, _checkout="unused")
        self.policy = PathPolicy(b"approved-code", 3000, Output(22000, b"approved-free"))
        self.root = Transaction((), (self.policy.output(self.tx, bytes(MASK_SIZE), b""),), b"root")
        self.records = {}
        self.add(self.root, 1)
        self.patches = [patch("yns_beef.approved_session", return_value=nullcontext()),
                        patch("yns_path_source._confirmed_transactions", side_effect=lambda *_args, **_kw: self.records)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def add(self, tx, position):
        self.records[tx.txid_wire()] = SimpleNamespace(tx=tx, position=(1, position))

    def expand(self, previous, vout, prefix, mask, character, number):
        ordinal = ALPHABET.index(character[0])
        successor = mask[:ordinal] + b"\x01" + mask[ordinal + 1:]
        child = prefix + character
        outputs = (self.policy.output(self.tx, successor, prefix),
                   self.policy.output(self.tx, bytes(MASK_SIZE), child))
        if character != b"-":
            outputs = (self.policy.free_output,) + outputs
        result = Transaction((Input(previous.txid_wire(), vout), Input(bytes([number]) * 32, 0)), outputs,
                             b"step" + bytes([number]))
        self.add(result, number)
        return result

    @staticmethod
    def display(transaction):
        return transaction.txid_wire()[::-1].hex()

    def verify(self, *steps, label="mo", root=None, policy=None):
        return verify_path_allocation(b"beef", self.feed, target="selected-view",
             root_outpoint=root or {"txid": self.display(self.root), "vout": 0}, label=label,
             steps=[self.display(step) for step in steps], policy=policy or self.policy)

    def test_matches_exact_label_through_sibling_expansion(self):
        m = self.expand(self.root, 0, b"", bytes(MASK_SIZE), b"m", 2)
        ma = self.expand(m, 2, b"m", bytes(MASK_SIZE), b"a", 3)
        mask = b"\x01" + bytes(MASK_SIZE - 1)
        mo = self.expand(ma, 1, b"m", mask, b"o", 4)
        result = self.verify(m, ma, mo)
        self.assertEqual(result["free_outpoint"], {"txid": self.display(mo), "vout": 0})
        self.assertEqual(result["currentness"], "not_checked")
        with self.assertRaisesRegex(ValueError, "does not allocate"):
            self.verify(m, ma, mo, label="mobile")

    def test_refuses_fake_input_wrong_root_reordered_and_changed_output(self):
        m = self.expand(self.root, 0, b"", bytes(MASK_SIZE), b"m", 2)
        mo = self.expand(m, 2, b"m", bytes(MASK_SIZE), b"o", 3)
        with self.assertRaisesRegex(ValueError, "approved empty Path root"):
            self.verify(m, mo, root={"txid": "ee" * 32, "vout": 0})
        with self.assertRaisesRegex(ValueError, "actual Path"):
            self.verify(mo, m)
        original = self.records[mo.txid_wire()]
        self.records[mo.txid_wire()] = SimpleNamespace(tx=replace(mo, inputs=(Input(bytes(32), 0), mo.inputs[1])), position=original.position)
        with self.assertRaisesRegex(ValueError, "actual Path"):
            self.verify(m, mo)
        self.records[mo.txid_wire()] = SimpleNamespace(tx=replace(mo, outputs=(Output(1, b"fake"),) + mo.outputs[1:]), position=original.position)
        with self.assertRaisesRegex(ValueError, "approved transition"):
            self.verify(m, mo)

    def test_extra_confirmed_transactions_are_allowed_and_labels_are_canonical(self):
        m = self.expand(self.root, 0, b"", bytes(MASK_SIZE), b"m", 2)
        mo = self.expand(m, 2, b"m", bytes(MASK_SIZE), b"o", 3)
        self.add(Transaction((), (), b"irrelevant"), 4)
        self.assertEqual(self.verify(m, mo)["free_outpoint"], {"txid": self.display(mo), "vout": 0})
        for label in ("", "Mo", "-mo", "mo-", "x" * 64, "域名"):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "canonical ASCII"):
                self.verify(m, mo, label=label)

    def test_path_steps_are_bounded_before_processing_the_beef(self):
        with self.assertRaisesRegex(ValueError, "within the step limit"):
            self.verify(*([self.root] * (MAX_STEPS + 1)))


@unittest.skipUnless(os.environ.get("YNS_4THGRAPH_CHECKOUT"), "requires pinned 4thGraph checkout")
class HistoricalNodePathTests(unittest.TestCase):
    def test_real_confirmed_mo_and_mobile_routes(self):
        from yns_beef import export_beef_v1
        from yns_gossip import ConfirmedEvents
        from yns_namespace import approved_session

        raw = (Path(__file__).parent / "fixtures/path-regtest.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), "b167040858a9c9eb5403191c8451d3a29ce37c9189890868673ada5ebc2aac6d")
        archive = json.loads(raw)
        self.assertEqual(archive["schema"], "yns.path-regtest-fixture/1")
        view = archive["selected_view"]
        rows, points = archive["accepted"], archive["points"]
        with approved_session(os.environ["YNS_4THGRAPH_CHECKOUT"]):
            feed = ConfirmedEvents(view["checkpoint"], os.environ["YNS_4THGRAPH_CHECKOUT"])
            feed.register_branch(view["headers"], view["transaction_counts"], target=view["target"])
            for key in ("root", "q", "m", "mo", "mob", "mobi", "mobil", "mobile"):
                feed.ingest({"transaction_hex": rows[key]["transaction_hex"], "block_hash": rows[key]["block_hash"],
                             **points[key]})
            root = feed.tx.Transaction.parse(bytes.fromhex(rows["root"]["transaction_hex"]))
            first = feed.tx.Transaction.parse(bytes.fromhex(rows["q"]["transaction_hex"]))
            root_script = root.outputs[0].script
            self.assertEqual(root_script[:38], bytes([37]) + bytes(37))
            self.assertEqual(root_script[38:39], b"\xab")
            policy = PathPolicy(root_script[39:], root.outputs[0].value, first.outputs[0])
            for label, keys in (("mo", ("q", "m", "mo")),
                                ("mobile", ("q", "m", "mo", "mob", "mobi", "mobil", "mobile"))):
                with self.subTest(label=label):
                    steps = [rows[key]["txid"] for key in keys]
                    beef = export_beef_v1(feed, target=view["target"], txids=[rows["root"]["txid"], *steps])
                    result = verify_path_allocation(beef, feed, target=view["target"],
                                 root_outpoint=archive["root_outpoint"], label=label, steps=steps, policy=policy)
                    self.assertEqual(result["free_outpoint"], {"txid": steps[-1], "vout": 0})
                    self.assertEqual(result["currentness"], "not_checked")
                    with self.assertRaises(ValueError):
                        verify_path_allocation(beef, feed, target=view["target"],
                            root_outpoint=archive["root_outpoint"], label="other", steps=steps, policy=policy)
            all_txids = [rows[key]["txid"] for key in ("root", "q", "m", "mo", "mob", "mobi", "mobil", "mobile")]
            all_beef = export_beef_v1(feed, target=view["target"], txids=all_txids)
            mo_steps = [rows[key]["txid"] for key in ("q", "m", "mo")]
            self.assertEqual(verify_path_allocation(all_beef, feed, target=view["target"],
                root_outpoint=archive["root_outpoint"], label="mo", steps=mo_steps, policy=policy)["free_outpoint"],
                {"txid": rows["mo"]["txid"], "vout": 0})
            missing = export_beef_v1(feed, target=view["target"], txids=[rows[key]["txid"] for key in ("root", "m", "mo")])
            with self.assertRaisesRegex(ValueError, "missing, repeated"):
                verify_path_allocation(missing, feed, target=view["target"],
                    root_outpoint=archive["root_outpoint"], label="mo", steps=mo_steps, policy=policy)


if __name__ == "__main__":
    unittest.main()
