"""Persistent signer barriers for abandoned publication IDs."""

from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from multiprocessing import get_context
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from yns_offchain_signer import SnapshotSigner
from yns_offchain_wire import compressed_public_key, make_policy, public_key_hash160, sign_authorization


def _key(scalar):
    return ec.derive_private_key(scalar, ec.SECP256K1())


def _race(path, fields, action, publication_id):
    signer = SnapshotSigner(path)
    if action == "fence":
        selected = {key: fields[key] for key in ("policy_value", "context", "owner_hash160", "authorization")}
        return signer.fence(**selected, publication_id=publication_id, agent_key=_key(2))
    try:
        return signer.prepare(**(fields | {"publication_id": publication_id}), agent_key=_key(2))["body"]["sequence"]
    except ValueError as error:
        if str(error) != "publication has been fenced":
            raise
        return None


def _commit_and_crash(path, fields, action, publication_id):
    _race(path, fields, action, publication_id)
    os._exit(71)  # Simulate a process lost after SQLite commit, before acknowledgement.


class SnapshotSignerFenceTests(unittest.TestCase):
    def setUp(self):
        self.owner, self.agent = _key(1), _key(2)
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
                                  record_types=["A"])
        self.authorization = sign_authorization(self.policy, self.context, self.owner)
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "signer.sqlite"
        self.signer = SnapshotSigner.create(self.path)
        self.fields = dict(policy_value=self.policy, context=self.context,
                           owner_hash160=public_key_hash160(compressed_public_key(self.owner)),
                           authorization=self.authorization, zone_root="cc" * 32,
                           publication_id="01" * 16, not_before=110, not_after=130, ttl=10,
                           time_low=111, time_high=112)

    def prepare(self, **overrides):
        return self.signer.prepare(**(self.fields | {"agent_key": self.agent} | overrides))

    def fence(self, *, signer=None, **overrides):
        selected = {key: self.fields[key] for key in
                    ("policy_value", "context", "owner_hash160", "authorization", "publication_id")}
        return (signer or self.signer).fence(**(selected | {"agent_key": self.agent} | overrides))

    def test_fence_after_signing_retains_sequence_and_retries_after_restart(self):
        snapshot = self.prepare()
        self.assertEqual(snapshot["body"]["sequence"], 1)
        receipt = self.fence()
        self.assertEqual((receipt["publication_id"], receipt["signed_sequence"]), ("01" * 16, 1))
        # The first response may be lost; a new process observes the same fence.
        self.assertEqual(self.fence(signer=SnapshotSigner(self.path)), receipt)
        with self.assertRaisesRegex(ValueError, "publication has been fenced"):
            self.prepare()
        self.assertEqual(self.prepare(publication_id="02" * 16)["body"]["sequence"], 2)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT sequence FROM signed_zone_publications ORDER BY sequence").fetchall(),
                             [(1,), (2,)])

    def test_fence_before_signing_blocks_late_request_without_consuming_sequence(self):
        receipt = self.fence()
        self.assertIsNone(receipt["signed_sequence"])
        self.assertEqual(self.fence(signer=SnapshotSigner(self.path)), receipt)
        self.assertEqual(self.prepare(publication_id="02" * 16)["body"]["sequence"], 1)
        for root in ("cc" * 32, "dd" * 32):
            with self.subTest(root=root), self.assertRaisesRegex(ValueError, "publication has been fenced"):
                self.prepare(zone_root=root)

    def test_cancellation_is_independent_of_expired_snapshot(self):
        self.prepare()
        # fence has no time inputs: it is permitted even when the original
        # snapshot cannot be returned by prepare at a later approved UTC time.
        with self.assertRaises(ValueError):
            self.prepare(time_low=130, time_high=130)
        self.assertEqual(self.fence()["signed_sequence"], 1)
        self.assertEqual(self.prepare(publication_id="02" * 16)["body"]["sequence"], 2)

    def test_scope_isolation_and_agent_key_checks(self):
        with self.assertRaisesRegex(ValueError, "authorized Zone signer"):
            self.fence(agent_key=_key(3))
        with self.assertRaises(ValueError):
            self.fence(authorization=self.authorization | {"signature": "aa" * 20})
        other_context = self.context | {"outpoint": {"txid": "04" * 32, "vout": 0}}
        other_auth = sign_authorization(self.policy, other_context, self.owner)
        old = self.fence()
        other = self.prepare(context=other_context, authorization=other_auth)
        self.assertEqual(other["body"]["sequence"], 1)
        newer = self.fence(context=other_context, authorization=other_auth)
        self.assertNotEqual(old["scope"], newer["scope"])
        self.assertEqual(newer["signed_sequence"], 1)
        with self.assertRaises(ValueError):
            self.fence(context=other_context, authorization=self.authorization)

    def test_committed_sign_or_fence_survives_process_exit_before_response(self):
        process_context = get_context("spawn")
        for action, publication_id in (("prepare", "01" * 16), ("fence", "02" * 16)):
            process = process_context.Process(target=_commit_and_crash,
                                              args=(self.path, self.fields, action, publication_id))
            process.start()
            process.join(15)
            self.assertEqual(process.exitcode, 71)
        self.assertEqual(self.fence(publication_id="01" * 16)["signed_sequence"], 1)
        self.assertIsNone(self.fence(publication_id="02" * 16)["signed_sequence"])
        with self.assertRaisesRegex(ValueError, "publication has been fenced"):
            self.prepare(publication_id="02" * 16)
        self.assertEqual(self.prepare(publication_id="03" * 16)["body"]["sequence"], 2)

    def test_previous_schema_without_fence_table_fails_closed(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TABLE signed_zone_fences")
            before = list(db.iterdump())
        with self.assertRaises(sqlite3.DatabaseError):
            self.prepare()
        with self.assertRaises(sqlite3.DatabaseError):
            self.fence()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(list(db.iterdump()), before)

    def test_fence_write_failure_does_not_create_a_barrier(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TRIGGER abort_fence BEFORE INSERT ON signed_zone_fences
                          BEGIN SELECT RAISE(ABORT, 'fixture write failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture write failure"):
            self.fence()
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM signed_zone_fences").fetchone(), (0,))
            db.execute("DROP TRIGGER abort_fence")
        self.assertEqual(self.prepare()["body"]["sequence"], 1)
        self.assertEqual(self.fence()["signed_sequence"], 1)

    def test_sign_and_fence_are_serialized_across_processes(self):
        ids = [f"{number:032x}" for number in range(1, 9)]
        with ProcessPoolExecutor(4, mp_context=get_context("spawn")) as pool:
            pairs = [(pool.submit(_race, self.path, self.fields, "prepare", publication_id),
                      pool.submit(_race, self.path, self.fields, "fence", publication_id))
                     for publication_id in ids]
            results = [(sign.result(timeout=20), fence.result(timeout=20)) for sign, fence in pairs]
        sequences = []
        for publication_id, (signed_sequence, receipt) in zip(ids, results, strict=True):
            self.assertEqual(receipt["publication_id"], publication_id)
            self.assertEqual(receipt["signed_sequence"], signed_sequence)
            self.assertEqual(self.fence(publication_id=publication_id), receipt)
            with self.assertRaisesRegex(ValueError, "publication has been fenced"):
                self.prepare(publication_id=publication_id)
            if signed_sequence is not None:
                sequences.append(signed_sequence)
        self.assertEqual(len(set(sequences)), len(sequences))
        self.assertEqual(self.prepare(publication_id="ff" * 16)["body"]["sequence"], len(sequences) + 1)


if __name__ == "__main__":
    unittest.main()
