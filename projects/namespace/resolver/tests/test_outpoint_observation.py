"""Exercise the no-scan lease lookup against an injected node transport."""

from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

from test_bsv_coverage import block, hash256, tx
from test_bsv_transfer import CHECKOUT, HAS_CRYPTOGRAPHY, _keys, _signed_unlock
from test_gossip import _event


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from yns_beef import export_beef_v1, verify_beef_v1
from yns_bsv_transfer import build_transfer
from yns_fourthgraph import _backend, assemble, build
from yns_gossip import ConfirmedEvents, GossipIndex
from yns_outpoint_observation import observe_current, verify_lease_coverage


def _raw_reply(request, result):
    return ('{"id":' + json.dumps(request["id"]) + ',"error":null,"result":' + result + '}').encode()


def _coin(bestblock, script, *, confirmations=1, amount="0.00000546"):
    fields = json.dumps({
        "bestblock": bestblock, "confirmations": confirmations, "scriptPubKey": {"hex": script},
        "coinbase": False, "confiscation": False,
    })
    return fields[:-1] + ',"value":' + amount + '}'


@unittest.skipUnless(CHECKOUT and HAS_CRYPTOGRAPHY, "set YNS_4THGRAPH_CHECKOUT and install cryptography")
class OutpointObservationTests(unittest.TestCase):
    def setUp(self):
        (payments,) = _backend(CHECKOUT, ("native_payments",))
        self.owner, owner_pub = _keys(1)
        self.next_owner, self.next_pub = _keys(2)
        self.old_lock = payments.p2pk_lock(owner_pub).hex()
        self.new_lock = payments.p2pk_lock(self.next_pub).hex()
        parent = tx(bytes([1]) * 32, 1, value=546, lock=bytes.fromhex(self.old_lock))
        funding = tx(bytes([2]) * 32, 2, value=2_000, lock=bytes.fromhex(self.old_lock))
        self.anchor = bytes([42]) * 32
        self.checkpoint = {"block_hash": self.anchor[::-1].hex(), "height": 1000}
        self.lease = {
            "namespace": sha256(b"outpoint observation namespace").hexdigest(),
            "name": "pay",
            "generation": 1,
            "expiry_height": 1020,
            "zone_root": sha256(b"outpoint observation zone").hexdigest(),
            "owner": owner_pub.hex(),
            "outpoint": {"txid": hash256(parent)[::-1].hex(), "vout": 0},
            "satoshis": 546,
        }
        self.plan = build_transfer(
            self.lease, parent.hex(), self.next_pub.hex(), CHECKOUT,
            funding=[{"previous_transaction_hex": funding.hex(), "vout": 0}],
            fee_satoshis=100, change_script_hex=self.old_lock,
        )
        self.signed = self._sign(self.plan["intent"])
        self.branch, self.target = self._block(self.signed["transaction_hex"], 1)
        self.index = GossipIndex(self.lease, self.checkpoint, CHECKOUT)
        self.index.register_branch([self.branch["header_hex"]], {self.target: 2}, target=self.target)

    def _sign(self, intent):
        requests = build(intent, CHECKOUT)["signing_requests"]
        return assemble(intent, [_signed_unlock(self.owner, row) for row in requests], CHECKOUT)

    def _block(self, raw, nonce):
        selected, digest = block(self.anchor, [tx(), bytes.fromhex(raw)], nonce)
        return selected, digest[::-1].hex()

    def _observe(self, result, expected_txid=None, *, target=None):
        calls = []

        def get_rpc(request):
            calls.append(request)
            return _raw_reply(request, result)

        observed = observe_current(self.index, self.target if target is None else target, get_rpc=get_rpc)
        self.assertEqual(len(calls), 1)
        request = calls[0]
        self.assertEqual(request["method"], "gettxout")
        txid = self.lease["outpoint"]["txid"] if expected_txid is None else expected_txid
        self.assertEqual(request["params"], [txid, 0, False])
        self.assertIn(txid, request["id"])
        return observed

    def _check_unavailable(self, observed, reason):
        self.assertEqual(observed["status"], "evidence_unavailable")
        self.assertIsNone(observed["lease"])
        self.assertEqual(observed["reason"], reason)

    def test_accepts_current_head_only_at_its_independently_selected_tip(self):
        alternate, target = self._block(tx(bytes([3]) * 32, 3).hex(), 2)
        self.index.register_branch([alternate["header_hex"]], {target: 2}, target=target)
        coin = _coin(target, self.old_lock, confirmations=2)
        observed = self._observe(coin, target=target)
        self.assertEqual(observed["status"], "current")
        self.assertEqual(observed["currentness"], "tip_matched_node_observation")
        self.assertEqual(observed["lease"], self.lease)

        self.assertEqual(self.index.target_height(self.target), self.index.target_height(target))
        self._check_unavailable(self._observe(coin), "node_tip_mismatch")

    def test_hidden_transfer_blocks_stale_result_and_recovers_after_gossip(self):
        unknown = self._observe("null")
        self._check_unavailable(unknown, "outpoint_not_observed")
        self.assertEqual(unknown["observed_outpoint"], self.lease["outpoint"])

        self.index.ingest(_event(self.branch, 1))
        observed = self._observe(_coin(self.target, self.new_lock), self.signed["txid"])
        self.assertEqual(observed["status"], "current")
        self.assertEqual(observed["lease"]["owner"], self.next_pub.hex())
        self.assertEqual(observed["lease"]["outpoint"], {"txid": self.signed["txid"], "vout": 0})

    def test_node_value_script_and_confirmation_must_agree(self):
        self.index.ingest(_event(self.branch, 1))
        for options, lock, reason in (
            ({"amount": "0.00000547"}, self.new_lock, "node_outpoint_mismatch"),
            ({"amount": "0.00000546001"}, self.new_lock, "node_response_invalid"),
            ({"amount": '"0.00000546"'}, self.new_lock, "node_response_invalid"),
            ({"amount": "NaN"}, self.new_lock, "node_response_invalid"),
            ({"amount": "1e-999999"}, self.new_lock, "node_response_invalid"),
            ({"confirmations": 0}, self.new_lock, "node_outpoint_mismatch"),
            ({"confirmations": 2}, self.new_lock, "node_outpoint_mismatch"),
            ({}, self.old_lock, "node_outpoint_mismatch"),
        ):
            with self.subTest(options=options, lock=lock):
                coin = _coin(self.target, lock, **options)
                self._check_unavailable(self._observe(coin, self.signed["txid"]), reason)

    def test_transport_error_or_wrong_reply_id_never_returns_lease(self):
        def offline(_request):
            raise TimeoutError()

        def wrong_id(request):
            return _raw_reply(request | {"id": "different-outpoint-id"}, _coin(self.target, self.old_lock))

        self._check_unavailable(observe_current(self.index, self.target, get_rpc=offline), "node_unavailable")
        self._check_unavailable(
            observe_current(self.index, self.target, get_rpc=wrong_id), "node_response_invalid",
        )

    def test_observed_unqualified_spend_never_becomes_name_absence(self):
        burn = self._sign(self.plan["intent"] | {"outputs": self.plan["intent"]["outputs"][:1]})
        alternate, target = self._block(burn["transaction_hex"], 2)
        self.index.register_branch([alternate["header_hex"]], {target: 2}, target=target)
        self.index.ingest(_event(alternate, 1))

        def get_rpc(_request):
            self.fail("an unqualified successor should not be queried as a current lease")

        result = observe_current(self.index, target, get_rpc=get_rpc)
        self._check_unavailable(result, "no_qualified_successor")
        self.assertEqual(result["observed_status"], "spent_without_successor")

    def test_conflicting_observed_spends_cannot_be_promoted_by_node(self):
        burn = self._sign(self.plan["intent"] | {"outputs": self.plan["intent"]["outputs"][:1]})
        selected, digest = block(self.anchor, [
            tx(), bytes.fromhex(self.signed["transaction_hex"]), bytes.fromhex(burn["transaction_hex"]),
        ], 3)
        target = digest[::-1].hex()
        self.index.register_branch([selected["header_hex"]], {target: 3}, target=target)
        self.index.ingest(_event(selected, 1))
        self.index.ingest(_event(selected, 2))

        def get_rpc(_request):
            self.fail("conflicting gossip view should be rejected before querying the node")

        self._check_unavailable(
            observe_current(self.index, target, get_rpc=get_rpc), "gossip_view_unavailable",
        )

    def test_expired_observed_lease_cannot_be_current(self):
        index = GossipIndex(self.lease | {"expiry_height": 1001}, self.checkpoint, CHECKOUT)
        index.register_branch([self.branch["header_hex"]], {self.target: 2}, target=self.target)

        def get_rpc(_request):
            self.fail("an expired candidate should not be queried as a current lease")

        self._check_unavailable(
            observe_current(index, self.target, get_rpc=get_rpc), "observed_lease_expired",
        )


@unittest.skipUnless(CHECKOUT, "set YNS_4THGRAPH_CHECKOUT to the pinned 4thGraph checkout")
class LeaseCoverageTests(unittest.TestCase):
    def _creation(self, *, followed=False, expiry_height=1020):
        anchor = bytes([42]) * 32
        creation = tx(bytes([7]) * 32, 0, value=500)
        self.spend = tx(hash256(creation), 0, value=400)
        rows = [tx(), creation]
        if followed:
            rows.append(self.spend)
        self.first, self.first_hash = block(anchor, rows, 1)
        self.target = self.first_hash[::-1].hex()
        self.feed = ConfirmedEvents({"block_hash": anchor[::-1].hex(), "height": 1000}, CHECKOUT)
        self.feed.register_branch([self.first["header_hex"]], {self.target: len(rows)}, target=self.target)
        self.txid = self.feed.ingest(_event(self.first, 1))["txid"]
        evidence = export_beef_v1(self.feed, target=self.target, txids=[self.txid])

        # Only model the returned Lease fields. Authenticate the creation
        # position from the exact BEEF against the selected branch as usual.
        def lease_candidate(feed, *, target):
            (event,) = verify_beef_v1(evidence, feed, target=target)
            transaction = feed.tx.Transaction.parse(bytes.fromhex(event["transaction_hex"]))
            lease = {"lease_outpoint": {"txid": transaction.txid(), "vout": 0}, "expiry_height": expiry_height}
            return lease, transaction.outputs[0], (feed.target_height(event["block_hash"]), event["position"])

        self.verifier = SimpleNamespace(lease_candidate=lease_candidate)

    def _verify(self, blocks, *, target=None, **options):
        return verify_lease_coverage(self.verifier, self.feed, target=self.target if target is None else target,
                                     blocks=blocks, **options)

    def test_last_transaction_may_omit_only_the_creation_block(self):
        self._creation()
        with self.assertRaisesRegex(ValueError, "must include every block"):
            self._verify([])
        complete = self._verify([self.first])
        self.assertEqual(complete["status"], "current")
        self.assertEqual(self._verify([], allow_last_in_block=True), complete)
        self.assertEqual(self._verify([self.first], allow_last_in_block=True), complete)

        self._creation(expiry_height=1001)
        expired = self._verify([], allow_last_in_block=True)
        self.assertEqual(expired["status"], "expired")
        self.assertIsNone(expired["lease"])

    def test_penultimate_transaction_requires_creation_block(self):
        self._creation(followed=True)
        with self.assertRaisesRegex(ValueError, "only when the Lease is created last"):
            self._verify([], allow_last_in_block=True)
        result = self._verify([self.first], allow_last_in_block=True)
        self.assertEqual(result["status"], "spent")
        self.assertEqual(result["spends"][0]["spending_txid"], hash256(self.spend)[::-1].hex())

    def test_later_coverage_still_binds_the_requested_branch_and_spend(self):
        self._creation()
        second, second_hash = block(self.first_hash, [tx(unlock=b"\x01\x02")], 2)
        third, third_hash = block(second_hash, [tx(unlock=b"\x01\x03"), self.spend], 3)
        target = third_hash[::-1].hex()
        self.feed.register_branch([second["header_hex"], third["header_hex"]],
                                  {second_hash[::-1].hex(): 1, target: 2}, target=target)
        complete = self._verify([self.first, second, third], target=target)
        compact = self._verify([second, third], target=target, allow_last_in_block=True)
        self.assertEqual(compact, complete)
        self.assertEqual(compact["status"], "spent")
        self.assertEqual(compact["spends"][0]["block_hash"], target)
        with self.assertRaisesRegex(ValueError, "must include every block"):
            self._verify([third], target=target, allow_last_in_block=True)
        with self.assertRaisesRegex(ValueError, "do not connect to the anchor"):
            self._verify([self.first, third], target=target, allow_last_in_block=True)
        other, _ = block(second_hash, [tx(unlock=b"\x01\x04")], 4)
        with self.assertRaisesRegex(ValueError, "range does not match the independently selected target"):
            self._verify([second, other], target=target, allow_last_in_block=True)


if __name__ == "__main__":
    unittest.main()
