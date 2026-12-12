"""Host construction checks for the compiled direct Lease owner paths."""

from hashlib import new, sha256
import json
from pathlib import Path
import unittest

from namespace_project.direct_fixed_bid import SIGHASH, payments, script, tx
from namespace_project.direct_fixed_delivery import free_output, prepare_open, prepare_settle
from namespace_project.direct_fixed_lease import lease_candidate, lease_candidate_from_prevout, lease_state, prepare_lease
from namespace_project.direct_fixed_source import GENERATOR, RESERVE, TERM_FIXTURE, compile_source


PROFILE = Path(__file__).parent / "fixtures/direct-fixed-experiment/public-profile.json"


class DirectFixedLeaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        params = json.loads(PROFILE.read_bytes())
        cls.policy = compile_source(bytes.fromhex(params["chain_id"]), tuple(map(bytes.fromhex, params["prefix_payees"])))
        cls.owner = new("ripemd160", sha256(GENERATOR).digest()).digest()
        cls.zone = b"\x11" * 32
        allocated = tx.Transaction((tx.Input(b"\x22" * 32, 0),), (free_output(cls.policy),))
        cls.funding = tx.Transaction(
            (tx.Input(b"\x33" * 32, 0),),
            tuple(tx.Output(amount, payments.p2pk_lock(GENERATOR)) for amount in (72_200, 5_000, 7_000)),
        )
        opened = prepare_open(
            cls.policy, allocated.serialize(), 0, cls.funding.serialize(), 0,
            bidder=cls.owner, zone=cls.zone, gate_height=112, min_fee_sats=5_000, max_fee_sats=5_000,
        )
        cls.lease = prepare_settle(
            cls.policy, opened.transaction.serialize(), cls.funding.serialize(), 1,
            min_fee_sats=5_000, max_fee_sats=5_000,
        ).transaction

    def prepare(self, **overrides):
        options = dict(action="update", owner=self.owner, zone=b"\x44" * 32, credits=TERM_FIXTURE,
                       owner_public_key=GENERATOR, min_fee_sats=5_000, max_fee_sats=5_000)
        vout = overrides.pop("vout", 1)
        return prepare_lease(self.policy, self.lease.serialize(), self.funding.serialize(), vout, **(options | overrides))

    def test_operations_bind_actual_prevouts_and_full_successor_vector(self):
        original = lease_state(self.policy, self.lease.outputs[0])
        cases = (
            ("update", self.owner, b"\x44" * 32, TERM_FIXTURE, 1),
            ("transfer", b"\x55" * 20, self.zone, TERM_FIXTURE, 1),
            ("renew", self.owner, self.zone, TERM_FIXTURE + 10, 2),
        )
        for action, owner, zone, credits, vout in cases:
            with self.subTest(action=action):
                fields = dict(action=action, owner=owner, zone=zone, credits=credits)
                prepared = self.prepare(vout=vout, **fields)
                candidate = prepared.transaction
                self.assertEqual(candidate, lease_candidate(
                    self.policy, self.lease.serialize(), self.funding.serialize(), vout, **fields,
                ))
                from_prevout = lease_candidate_from_prevout(
                    self.policy, self.lease.txid_wire(), 0, self.lease.outputs[0],
                    self.funding.serialize(), vout, **fields,
                )
                self.assertEqual(from_prevout.serialize(), candidate.serialize())
                self.assertEqual(candidate.inputs, (tx.Input(self.lease.txid_wire(), 0),
                                                     tx.Input(self.funding.txid_wire(), vout)))
                self.assertEqual((candidate.version, candidate.locktime, prepared.fee_sats), (2, 0, 5_000))
                self.assertEqual(candidate.outputs[1:], () if action != "renew" else (
                    tx.Output(2_000, payments.p2pkh_lock(self.policy.prefix_payees[0])),
                ))
                state = lease_state(self.policy, candidate.outputs[0])
                self.assertEqual((state.round_id, state.owner, state.zone, state.credits),
                                 (original.round_id, owner, zone, credits))

    def test_prevout_reconstruction_requires_exact_lease_shape_and_funding(self):
        params = dict(lease_txid=self.lease.txid_wire(), lease_vout=0, lease_output=self.lease.outputs[0],
                      funding_raw=self.funding.serialize(), funding_vout=1, action="update",
                      owner=self.owner, zone=b"\x44" * 32, credits=TERM_FIXTURE)
        cases = (
            ({"lease_txid": bytes(31)}, "transaction ID"),
            ({"lease_vout": 1}, "output zero"),
            ({"lease_output": free_output(self.policy)}, "approved direct Lease"),
            ({"funding_raw": b""}, "bounded actual funding"),
            ({"funding_vout": 3}, "funding output index"),
            ({"funding_raw": self.lease.serialize(), "funding_vout": 0}, "funding cannot repeat"),
        )
        for overrides, error in cases:
            with self.subTest(overrides=overrides), self.assertRaisesRegex(ValueError, error):
                lease_candidate_from_prevout(self.policy, **(params | overrides))

    def test_assemble_binds_both_signers_to_the_same_unsigned_transaction(self):
        prepared = self.prepare()
        candidate = prepared.transaction
        owner_preimage = tx.preimage_forkid(candidate, 0, RESERVE, self.policy.lease_code, SIGHASH)
        funding_preimage = tx.preimage_forkid(candidate, 1, 5_000, self.funding.outputs[1].script, SIGHASH)
        calls = []
        signature = bytes.fromhex("300602010102010141")

        def sign_owner(*request):
            calls.append(request)
            return signature

        def sign_funding(*request):
            calls.append(request)
            return script.push(signature)

        assembled = prepared.assemble(sign_owner, sign_funding)
        self.assertEqual(calls, [
            (self.lease, candidate, 0, tx.hash256(owner_preimage)),
            (self.funding, candidate, 1, tx.hash256(funding_preimage)),
        ])
        intent = b"\x00" + self.owner + b"\x44" * 32 + TERM_FIXTURE.to_bytes(4, "little") + GENERATOR
        witness = script.push(candidate.inputs[1].outpoint()) + script.push(intent + signature) + script.push(owner_preimage)
        self.assertEqual(assembled, candidate.with_script(0, witness).with_script(1, script.push(signature)))

    def test_bad_controller_destination_or_fee_is_rejected(self):
        cases = (
            ({"action": "transfer"}, "successor fields"),
            ({"credits": TERM_FIXTURE + 10}, "successor fields"),
            ({"owner_public_key": b"\x03" + GENERATOR[1:]}, "controller"),
            ({"max_fee_sats": 4_999}, "fee"),
        )
        for args, error in cases:
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, error):
                self.prepare(**args)
        with self.assertRaisesRegex(ValueError, "repeat"):
            lease_candidate(self.policy, self.lease.serialize(), self.lease.serialize(), 0,
                            action="update", owner=self.owner, zone=b"\x44" * 32, credits=TERM_FIXTURE)
        with self.assertRaisesRegex(ValueError, "ForkID ALL"):
            self.prepare().assemble(lambda *_: b"\x01", lambda *_: self.fail("funding signer invoked"))
        output = self.lease.outputs[0]
        with self.assertRaisesRegex(ValueError, "approved direct Lease"):
            lease_state(self.policy, tx.Output(output.value, output.script[:99] + bytes(32) + output.script[131:]))


if __name__ == "__main__":
    unittest.main()
