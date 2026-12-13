"""Check direct Lease WASM construction against Python and native BSV."""

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_bid import SIGHASH, payments, script, tx
from namespace_project.direct_fixed_delivery import free_output, prepare_open, prepare_settle
from namespace_project.direct_fixed_lease import lease_state, prepare_lease
from namespace_project.direct_fixed_source import TERM_FIXTURE, compile_source
from verify_direct_fixed_delivery_node import PROFILE


CHECKOUT = Path(__file__).resolve().parents[3]


def _fixture_signature(scalar, digest):
    return sign_digest(_key(scalar)[0], digest)


def _external_fixture_signature(scalar, digest):
    # These two scalars are public regtest-only fixture roles. No key is
    # passed into the WASM package or returned from the signer process.
    command = (
        "import sys; from namespace_project._fixture import _key, sign_digest; "
        "sys.stdout.buffer.write(sign_digest(_key(int(sys.argv[1]))[0], sys.stdin.buffer.read()))"
    )
    signer = subprocess.run([sys.executable, "-B", "-c", command, str(scalar)],
                            cwd=Path(__file__).resolve().parent, input=digest, capture_output=True,
                            check=True, timeout=10)
    return signer.stdout


class DirectLeaseWasmTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from build_direct_fixed_lease import build
        from namespace_project.direct_fixed_lease_wasm import DirectLeaseWasm

        work = TemporaryDirectory(prefix="namespace-direct-lease-wasm-test-")
        cls.addClassCleanup(work.cleanup)
        package = Path(work.name) / "package"
        cls.manifest_sha256 = build(CHECKOUT, package)["package"]["sha256"]
        cls.wasm = DirectLeaseWasm(package / "manifest.json", cls.manifest_sha256)

    def _parity(self, policy, previous, funding, vout, *, action, owner, zone, credits, fee,
                sign=_fixture_signature):
        owner_public = _key(6)[1]
        inputs = (policy, previous.serialize(), funding.serialize(), vout)
        fields = {"action": action, "owner": owner, "zone": zone, "credits": credits,
                  "owner_public_key": owner_public, "min_fee_sats": fee, "max_fee_sats": fee}
        wasm = self.wasm.prepare_lease(*inputs, **fields)
        reference = prepare_lease(*inputs, **fields)
        candidate = reference.transaction
        self.assertEqual(wasm.transaction.serialize(), candidate.serialize())
        self.assertEqual((wasm.fee_sats, reference.fee_sats), (fee, fee))

        owner_preimage = tx.preimage_forkid(candidate, 0, previous.outputs[0].value, policy.lease_code, SIGHASH)
        sponsor = funding.outputs[vout]
        sponsor_preimage = tx.preimage_forkid(candidate, 1, sponsor.value, sponsor.script, SIGHASH)
        owner_digest, funding_digest = (tx.hash256(preimage) for preimage in (owner_preimage, sponsor_preimage))
        self.assertEqual((wasm.owner_digest, wasm.funding_digest), (owner_digest, funding_digest))
        self.assertEqual((wasm.owner_digest, wasm.funding_digest), (reference.owner_digest, reference.funding_digest))

        calls = []

        def owner_signer(parent, transaction, index, digest):
            calls.append((parent.serialize(), transaction.serialize(), index, digest))
            return sign(6, digest)

        def funding_signer(parent, transaction, index, digest):
            calls.append((parent.serialize(), transaction.serialize(), index, digest))
            return script.push(sign(7, digest))

        signed = wasm.assemble(owner_signer, funding_signer)
        expected_calls = [
            (previous.serialize(), candidate.serialize(), 0, owner_digest),
            (funding.serialize(), candidate.serialize(), 1, funding_digest),
        ]
        self.assertEqual(calls, expected_calls)
        calls.clear()
        self.assertEqual(signed.serialize(), reference.assemble(owner_signer, funding_signer).serialize())
        self.assertEqual(calls, expected_calls)
        self.assertTrue(signed.inputs[0].script.endswith(script.push(owner_preimage)))
        return signed

    def _fixture(self):
        profile = json.loads(PROFILE.read_bytes())
        policy = compile_source(bytes.fromhex(profile["chain_id"]), tuple(map(bytes.fromhex, profile["prefix_payees"])),
                                price_floor=profile["price_floor"])
        owner = _key(6)[2]
        zone = b"\x11" * 32
        free = tx.Transaction((tx.Input(b"\x22" * 32, 0),), (free_output(policy),))
        sponsor = payments.p2pk_lock(_key(7)[1])
        funding = tx.Transaction((tx.Input(b"\x33" * 32, 0),),
                                 tuple(tx.Output(amount, sponsor) for amount in (72_200, 5_000, 7_000)))
        opened = prepare_open(policy, free.serialize(), 0, funding.serialize(), 0,
                              bidder=owner, zone=zone, gate_height=112, min_fee_sats=5_000, max_fee_sats=5_000)
        previous = prepare_settle(policy, opened.transaction.serialize(), funding.serialize(), 1,
                                  min_fee_sats=5_000, max_fee_sats=5_000).transaction
        return policy, previous, funding, owner, zone

    def test_owner_operations_match_python_and_supply_both_external_signers(self):
        policy, previous, funding, owner, zone = self._fixture()
        round_id = lease_state(policy, previous.outputs[0]).round_id
        renewal_payment = tx.Output(2_000, payments.p2pkh_lock(policy.prefix_payees[0]))
        for action, vout, destination, next_zone, credits in (
            ("update", 1, owner, b"\x44" * 32, TERM_FIXTURE),
            ("transfer", 1, _key(8)[2], zone, TERM_FIXTURE),
            ("renew", 2, owner, zone, TERM_FIXTURE + 10),
        ):
            with self.subTest(action=action):
                signed = self._parity(policy, previous, funding, vout, action=action,
                                      owner=destination, zone=next_zone, credits=credits, fee=5_000)
                self.assertEqual(signed.outputs[1:], (renewal_payment,) if action == "renew" else ())
                actual = lease_state(policy, signed.outputs[0])
                self.assertEqual((actual.round_id, actual.owner, actual.zone, actual.credits),
                                 (round_id, destination, next_zone, credits))

    def test_unsigned_release(self):
        policy, previous, funding, owner, zone = self._fixture()
        inputs = (policy, previous.serialize(), funding.serialize(), 1)
        fields = dict(action="release", owner=owner, zone=zone, credits=TERM_FIXTURE,
                      owner_public_key=_key(6)[1], min_fee_sats=5_000, max_fee_sats=5_000)
        prepared = self.wasm.prepare_lease(*inputs, **fields)
        reference = prepare_lease(*inputs, **fields)
        self.assertEqual(prepared.transaction.serialize(), reference.transaction.serialize())
        self.assertEqual(prepared.transaction.outputs, (free_output(policy),))
        self.assertEqual(prepared.fee_sats, 5_000)
        self.assertEqual(prepared.owner_digest, reference.owner_digest)
        self.assertEqual(prepared.funding_digest, reference.funding_digest)
        self.assertTrue(all(not item.script for item in prepared.transaction.inputs))

    def test_release_returns_only_the_committed_free_and_preserves_intent_fields(self):
        policy, previous, funding, owner, zone = self._fixture()
        signed = self._parity(policy, previous, funding, 1, action="release",
                              owner=owner, zone=zone, credits=TERM_FIXTURE, fee=5_000)
        free = free_output(policy)
        self.assertEqual(signed.outputs, (free,))

        host = self.wasm.host
        public = _key(6)[1]
        candidate = replace(signed, inputs=tuple(replace(item, script=b"") for item in signed.inputs))
        for outputs, key, status in (
            ((replace(free, script=free.script + bytes((0x51,))),), public, "InvalidSuccessor"),
            ((free, free), public, "InvalidSuccessor"),
            ((free,), _key(8)[1], "InvalidAuthorization"),
        ):
            with self.subTest(outputs=len(outputs), owner=key.hex()):
                altered = replace(candidate, outputs=outputs)
                request = host.request(previous, altered, 0, "release", key) | {
                    "previous_tx": previous.serialize().hex(), "funding_tx": funding.serialize().hex(),
                    "min_fee_sats": 5_000, "max_fee_sats": 5_000,
                }
                self.assertEqual(host.call("prepare_spend", request)["status"], status)

    def test_prepared_approval_requires_the_current_fee_context(self):
        policy, previous, funding, owner, zone = self._fixture()
        owner_public = _key(6)[1]
        lease = prepare_lease(policy, previous.serialize(), funding.serialize(), 2, action="renew",
                              owner=owner, zone=zone, credits=TERM_FIXTURE + 10, owner_public_key=owner_public,
                              min_fee_sats=5_000, max_fee_sats=5_000)
        host = self.wasm.host
        request = host.request(previous, lease.transaction, 0, "renew", owner_public) | {
            "previous_tx": previous.serialize().hex(), "funding_tx": funding.serialize().hex(),
            "min_fee_sats": 5_000, "max_fee_sats": 5_000,
        }
        old = host.call("prepare_spend", request)
        revised = request | {"max_fee_sats": 5_001}
        current = host.call("prepare_spend", revised)
        self.assertEqual((old["status"], current["status"]), ("Prepared", "Prepared"))
        self.assertNotEqual(old["context"], current["context"])
        signed = {"prepared": old["prepared"], "context": old["context"],
                  "authorizations": [_fixture_signature(6, lease.owner_digest).hex()]}
        self.assertNotEqual(host.call("build_script_sig", revised | signed)["status"], "Built")

    @unittest.skipUnless(os.getenv("YNS_TEST_DIRECT_LEASE_WASM_NODE") == "1",
                         "requires opt-in for an isolated Apple Container BSV node")
    def test_externally_signed_wasm_renewal_confirms_and_spends_only_expected_inputs(self):
        from fourthgraph.bsv.chain_gang import validate_at_heights
        from fourthgraph.bsv.engine import CONTEXT_PIN, chain_metadata
        from verify_direct_fixed_delivery_node import confirm, deliver_mo
        from verify_direct_fixed_lifecycle_node import TRANSITION_FEE, _fund_lifecycle
        from verify_node import node

        engine = chain_metadata()
        self.assertEqual(engine["commit"], CONTEXT_PIN)
        zone = bytes.fromhex("a5a085f2d51e6f9cd77ca0538303732a6cf0cc846f0a06d3ce4ade2d0e562e70")
        events = {}
        with (TemporaryDirectory(prefix="namespace-direct-lease-wasm-node-") as directory,
              node(Path(directory)) as (rpc, version)):
            delivery = deliver_mo(rpc, version, winner_zone_root=zone, events=events)
            policy, previous = delivery.policy, delivery.settled
            settlement = delivery.report["confirmed"][-1]
            old = lease_state(policy, previous.outputs[0])
            self.assertEqual((old.owner, old.zone, old.credits), (_key(6)[2], zone, 20))
            funding = _fund_lifecycle(delivery.root, _key(7)[1])
            funded = confirm(rpc, delivery.address, "fund_lifecycle", funding, (delivery.root,), events=events)

            def assert_unspent(transaction, vout, tip, confirmations):
                coin = json.loads(rpc("gettxout", transaction.txid(), vout, "false"), parse_float=Decimal)
                self.assertIsInstance(coin, dict, (transaction.txid(), vout))
                output = transaction.outputs[vout]
                self.assertEqual((coin["bestblock"], coin["confirmations"], coin["scriptPubKey"]["hex"],
                                  coin["value"] * 100_000_000),
                                 (tip, confirmations, output.script.hex(), output.value))

            assert_unspent(previous, 0, funded["block"], 2)
            assert_unspent(funding, 2, funded["block"], 1)
            signed = self._parity(policy, previous, funding, 2, action="renew", owner=old.owner, zone=old.zone,
                                  credits=30, fee=TRANSITION_FEE, sign=_external_fixture_signature)
            spent_height = funded["height"] + 1
            validate_at_heights(signed, (previous, funding), spend_height=spent_height, activation_height=2,
                                utxo_heights=(settlement["height"], funded["height"]))
            mined = confirm(rpc, delivery.address, "wasm_renew", signed, (previous, funding), events=events)
            self.assertEqual((mined["height"], mined["txid"], mined["fee_sats"]),
                             (spent_height, signed.txid(), TRANSITION_FEE))
            self.assertEqual(events["wasm_renew"]["transaction_hex"], signed.serialize().hex())
            for parent, vout in ((previous, 0), (funding, 2)):
                self.assertIn(rpc("gettxout", parent.txid(), vout, "false"), ("", "null"))
            assert_unspent(signed, 0, mined["block"], 1)
            assert_unspent(signed, 1, mined["block"], 1)

            renewed = lease_state(policy, signed.outputs[0])
            self.assertEqual((renewed.round_id, renewed.owner, renewed.zone, renewed.credits),
                             (old.round_id, old.owner, old.zone, 30))
            self.assertEqual(signed.outputs[1:], (tx.Output(2_000, payments.p2pkh_lock(policy.prefix_payees[0])),))
            previous_expiry = settlement["height"] + old.credits
            renewed_expiry = settlement["height"] + renewed.credits
            self.assertEqual((previous_expiry, renewed_expiry), (132, 142))
            self.assertLess(mined["height"], previous_expiry)

        if report := os.getenv("YNS_DIRECT_LEASE_WASM_REPORT"):
            with Path(report).open("x", encoding="utf-8") as output:
                json.dump({"status": "pass", "node": version, "chain_gang": engine, "chain_gang_inputs": 2,
                           "manifest_sha256": self.manifest_sha256,
                           "wasm_module_sha256": self.wasm.host.package["module"]["sha256"],
                           "settlement": settlement, "funding": funded,
                           "renewal": mined, "renewal_sha256": sha256(signed.serialize()).hexdigest(),
                           "old_lease_spent": True, "new_lease_unspent": True, "credits": renewed.credits,
                           "previous_expiry_height": previous_expiry, "renewed_expiry_height": renewed_expiry,
                           "renewal_payment_sats": signed.outputs[1].value}, output, indent=2)
                output.write("\n")


if __name__ == "__main__":
    unittest.main()
