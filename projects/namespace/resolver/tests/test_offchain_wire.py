"""Time and authorization regressions for the signed Zone wire profile."""

from copy import deepcopy
from hashlib import new as new_hash, sha256
from pathlib import Path
import sys
import unittest

from cryptography.hazmat.primitives.asymmetric import ec, utils

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from yns_offchain_wire import (
    SECP256K1_ORDER,
    SignedZoneTimeError,
    compressed_public_key,
    make_policy,
    parse_policy,
    sign_authorization,
    sign_snapshot,
    verify_signed_zone,
)


class SavedZoneTests(unittest.TestCase):
    def test_rust_interop_vector(self):
        import json
        from yns_offchain_wire import _message
        vector = json.loads(Path(__file__).with_name("signed-zone-local.json").read_text())
        parent, child = json.loads((Path(__file__).resolve().parents[1] /
                                   "scripts/namespace-app/heads.json").read_text())
        context = dict(network=child["chain"], namespace_root=parent["root"], zone="pay.mo",
                       child_root=child["root"], child_round=child["round_id"],
                       rules=child["rules"], outpoint=child["outpoint"])
        for domain in ("authorization", "snapshot"):
            self.assertEqual(_message(domain.encode(), vector[domain]["body"]).hex(), vector[domain+"_message"])
        fields = dict(policy_value=vector["policy"], context=context,
                      owner_hash160="751e76e8199196d454941c45d1b3a323f1433bd6",
                      authorization=vector["authorization"], snapshot=vector["snapshot"],
                      time_low=111, time_high=112, kind="A")
        result = verify_signed_zone(**fields)
        with self.assertRaises(ValueError):
            verify_signed_zone(**(fields | {"snapshot": vector["wrong_snapshot"]}))
        self.assertEqual(result["zone_root"], child["zone_root"])


class SignedZoneTests(unittest.TestCase):
    def setUp(self):
        self.owner, self.agent, self.other = [ec.derive_private_key(i, ec.SECP256K1()) for i in (1, 2, 3)]
        self.owner_hash = new_hash("ripemd160", sha256(bytes.fromhex(compressed_public_key(self.owner))).digest()).hexdigest()
        self.context = {
            "network": "aa" * 32,
            "namespace_root": {"txid": "01" * 32, "vout": 0},
            "zone": "pay.mo",
            "child_root": {"txid": "02" * 32, "vout": 0},
            "child_round": "00" * 32,
            "rules": "bb" * 32,
            "outpoint": {"txid": "03" * 32, "vout": 0},
        }
        self.policy = make_policy(agent_pubkey=compressed_public_key(self.agent), not_before=100,
                                  policy_not_after=200, max_record_lifetime=30, max_advertised_ttl=10,
                                  record_types=["A", "AAAA"])
        self.authorization = sign_authorization(self.policy, self.context, self.owner)
        self.snapshot = self.sign()

    def sign(self, **overrides):
        fields = dict(zone_root="cc" * 32, sequence=1, not_before=110, not_after=130, ttl=10, agent_key=self.agent)
        return sign_snapshot(self.authorization, **(fields | overrides))

    def verify(self, **overrides):
        fields = dict(policy_value=self.policy, context=self.context, owner_hash160=self.owner_hash,
                      authorization=self.authorization, snapshot=self.snapshot, time_low=111, time_high=112, kind="A")
        return verify_signed_zone(**(fields | overrides))

    def test_fresh_holder_signature_is_required(self):
        # In-memory test identities only. No historical chain claim.
        self.assertEqual(self.verify()["zone_root"], "cc" * 32)
        wrong = sign_authorization(self.policy, self.context, self.other)
        switched = self.authorization | {"signature": wrong["signature"]}
        with self.assertRaisesRegex(ValueError, "signature"):
            self.verify(authorization=switched)

    def test_renewal_advances_snapshot_without_changing_grant_or_stream(self):
        original = self.verify()
        reissued = sign_authorization(self.policy, self.context, self.owner)
        renewed = self.verify(authorization=reissued, snapshot=self.sign(sequence=2, not_before=120, not_after=140),
                              time_low=121, time_high=122)
        self.assertEqual(renewed["scope"], original["scope"])
        self.assertEqual(renewed["authorization_digest"], original["authorization_digest"])
        self.assertNotEqual(renewed["snapshot_digest"], original["snapshot_digest"])
        self.assertEqual(renewed["sequence"], 2)

    def test_outpoint_policy_owner_and_delegate_must_match(self):
        policy = self.policy.replace(compressed_public_key(self.agent), compressed_public_key(self.other))
        successor = self.context | {"outpoint": {"txid": "04" * 32, "vout": 0}}
        for change in ({"policy_value": policy}, {"owner_hash160": "00" * 20}, {"context": successor},
                       {"snapshot": self.sign(agent_key=self.other)}, {"kind": "YNSINDEX"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.verify(**change)

    def test_expiry_interval_and_advertised_ttl(self):
        self.assertEqual(self.verify(time_low=125, time_high=127.25)["ttl"], 2)
        for low, high, status in ((130, 130, "expired"), (129, 130, "time_uncertain"),
                                  (109, 110, "time_uncertain"), (108, 109, "not_yet_valid"),
                                  (None, 120, "time_uncertain")):
            with self.subTest(low=low, high=high), self.assertRaises(SignedZoneTimeError) as caught:
                self.verify(time_low=low, time_high=high)
            self.assertEqual(caught.exception.status, status)
        for snapshot in (self.sign(not_before=191, not_after=201), self.sign(not_after=141), self.sign(ttl=11)):
            with self.assertRaisesRegex(ValueError, "authenticated lifetime or TTL"):
                self.verify(snapshot=snapshot)

    def test_duplicate_policy_and_malleated_signature_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "noncanonical"):
            parse_policy(self.policy.replace('"not_before":100', '"not_before":0,"not_before":100'))
        changed = deepcopy(self.snapshot)
        r, s = utils.decode_dss_signature(bytes.fromhex(changed["signature"]))
        changed["signature"] = utils.encode_dss_signature(r, SECP256K1_ORDER - s).hex()
        with self.assertRaisesRegex(ValueError, "noncanonical"):
            self.verify(snapshot=changed)


if __name__ == "__main__":
    unittest.main()
