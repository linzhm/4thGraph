"""Durable signed Zone preparation under restart, contention and failure."""

from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
import json
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from yns_offchain_signer import SnapshotSigner
from yns_offchain_wire import (
    SignedZoneTimeError, canonical, compressed_public_key, make_policy, public_key_hash160,
    sign_authorization, verify_signed_zone,
)


def _key(scalar):
    return ec.derive_private_key(scalar, ec.SECP256K1())


def _standby_prepare(path, fields, zone_root, publication_id):
    return SnapshotSigner(path).prepare(**(fields | {"zone_root": zone_root, "publication_id": publication_id}),
                                        agent_key=_key(2))


class SnapshotSignerTests(unittest.TestCase):
    def setUp(self):
        self.owner, self.agent = (_key(scalar) for scalar in (1, 2))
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
                           publication_id="01" * 16,
                           not_before=110, not_after=130, ttl=10, time_low=111, time_high=112)

    def prepare(self, *, signer=None, **overrides):
        return (signer or self.signer).prepare(**(self.fields | {"agent_key": self.agent} | overrides))

    def test_retry_from_new_instance_replays_exact_prepared_bytes(self):
        first = self.prepare()
        self.assertEqual(first["body"]["sequence"], 1)
        second = self.prepare(zone_root="dd" * 32, publication_id="02" * 16, signer=SnapshotSigner(self.path))
        self.assertEqual(second["body"]["sequence"], 2)

        reissued = sign_authorization(self.policy, self.context, self.owner)
        retry = self.prepare(signer=SnapshotSigner(self.path), authorization=reissued)
        self.assertEqual(canonical(retry), canonical(first))
        self.assertEqual(json.dumps(retry), json.dumps(first))
        verified = verify_signed_zone(self.policy, self.context, self.fields["owner_hash160"], reissued, retry,
                                      kind="A", time_low=111, time_high=112)
        self.assertEqual((verified["sequence"], verified["zone_root"]), (1, "cc" * 32))
        with self.assertRaises(FileExistsError):
            SnapshotSigner.create(self.path)

    def test_new_publication_id_can_restore_older_contents(self):
        first = self.prepare()
        second = self.prepare(zone_root="dd" * 32, publication_id="02" * 16)
        third = self.prepare(publication_id="03" * 16)
        self.assertEqual([item["body"]["sequence"] for item in (first, second, third)], [1, 2, 3])
        self.assertEqual(first["body"]["zone_root"], third["body"]["zone_root"])
        self.assertEqual(canonical(self.prepare(signer=SnapshotSigner(self.path))), canonical(first))
        self.assertEqual(canonical(self.prepare(signer=SnapshotSigner(self.path), publication_id="03" * 16)),
                         canonical(third))
        with self.assertRaises(ValueError):
            self.prepare(publication_id="03" * 16, zone_root="dd" * 32)
        with self.assertRaises(ValueError):
            self.prepare(publication_id="03" * 16, ttl=9)

    def test_retry_rechecks_current_time_without_allocating_sequence(self):
        first = self.prepare()
        for lower, upper in ((130, 130), (129, 130), (112, 111)):
            with self.subTest(interval=(lower, upper)), self.assertRaises(SignedZoneTimeError):
                self.prepare(signer=SnapshotSigner(self.path), time_low=lower, time_high=upper)
        self.assertEqual(canonical(self.prepare(signer=SnapshotSigner(self.path))), canonical(first))
        second = self.prepare(publication_id="02" * 16, zone_root="dd" * 32)
        self.assertEqual(second["body"]["sequence"], 2)

    def test_concurrent_publishers_share_a_single_sequence_and_exact_retries(self):
        ids = ["11" * 16, "22" * 16, "11" * 16, "33" * 16, "22" * 16]
        roots = ["aa" * 32, "bb" * 32, "aa" * 32, "aa" * 32, "bb" * 32]
        with ProcessPoolExecutor(3, mp_context=get_context("spawn")) as pool:
            pending = [pool.submit(_standby_prepare, self.path, self.fields, root, publication_id)
                       for root, publication_id in zip(roots, ids, strict=True)]
            snapshots = [future.result(timeout=15) for future in pending]
        self.assertEqual({snapshot["body"]["sequence"] for snapshot in snapshots}, {1, 2, 3})
        self.assertEqual(canonical(snapshots[0]), canonical(snapshots[2]))
        self.assertEqual(canonical(snapshots[1]), canonical(snapshots[4]))
        self.assertNotEqual(snapshots[0]["body"]["sequence"], snapshots[3]["body"]["sequence"])
        self.assertEqual(self.prepare(zone_root="dd" * 32, publication_id="44" * 16)["body"]["sequence"], 4)

    def test_concurrent_reuse_of_an_id_for_different_intents_is_rejected(self):
        publication_id = "55" * 16
        with ProcessPoolExecutor(2, mp_context=get_context("spawn")) as pool:
            pending = [pool.submit(_standby_prepare, self.path, self.fields, root, publication_id)
                       for root in ("aa" * 32, "bb" * 32)]
            successes, failures = [], []
            for future in pending:
                try:
                    successes.append(future.result(timeout=15))
                except ValueError as error:
                    failures.append(error)
        self.assertEqual((len(successes), len(failures)), (1, 1))
        winner = successes[0]
        self.assertEqual(winner["body"]["sequence"], 1)
        retry = self.prepare(publication_id=publication_id, zone_root=winner["body"]["zone_root"])
        self.assertEqual(canonical(retry), canonical(winner))
        self.assertEqual(self.prepare(publication_id="66" * 16)["body"]["sequence"], 2)

    def test_write_failure_rolls_back_without_consuming_an_unreturned_sequence(self):
        first = self.prepare()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TRIGGER abort_prepare BEFORE INSERT ON signed_zone_publications
                          BEGIN SELECT RAISE(ABORT, 'fixture write failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture write failure"):
            self.prepare(zone_root="dd" * 32, publication_id="02" * 16)
        self.assertEqual(self.prepare(signer=SnapshotSigner(self.path)), first)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TRIGGER abort_prepare")
        self.assertEqual(self.prepare(zone_root="ee" * 32, publication_id="02" * 16)["body"]["sequence"], 2)

    def test_missing_state_and_invalid_inputs_cannot_start_a_new_sequence(self):
        missing = self.path.with_name("standby.sqlite")
        with self.assertRaisesRegex(FileNotFoundError, "signer state unavailable"):
            self.prepare(signer=SnapshotSigner(missing))
        self.assertFalse(missing.exists())
        missing.touch()
        with self.assertRaises((ValueError, sqlite3.DatabaseError)):
            self.prepare(signer=SnapshotSigner(missing))
        with self.assertRaisesRegex(ValueError, "authorized Zone signer"):
            self.prepare(agent_key=_key(3))
        wrong_namespace = self.context | {"namespace_root": {"txid": "04" * 32, "vout": 0}}
        with self.assertRaisesRegex(ValueError, "control outpoint"):
            self.prepare(context=wrong_namespace)
        tampered = self.authorization | {"signature": "aa" * 20}
        with self.assertRaises(ValueError):
            self.prepare(authorization=tampered)
        with self.assertRaises(SignedZoneTimeError):
            self.prepare(time_low=104, time_high=106)
        for invalid in (None, "", "a" * 31, "a" * 33, "A" * 32, "z" * 32, 12, b"a" * 32):
            with self.subTest(publication_id=invalid), self.assertRaises(ValueError):
                self.prepare(publication_id=invalid)
        self.assertEqual(self.prepare()["body"]["sequence"], 1)

    def test_previous_schema_is_rejected_without_modification(self):
        legacy = self.path.with_name("legacy.sqlite")
        with closing(sqlite3.connect(legacy)) as db, db:
            db.execute("""CREATE TABLE signed_zone_publications (
                scope BLOB NOT NULL, sequence INTEGER NOT NULL, intent BLOB NOT NULL,
                snapshot BLOB NOT NULL, PRIMARY KEY(scope, sequence), UNIQUE(scope, intent)
            ) WITHOUT ROWID""")
            before = list(db.iterdump())
        with self.assertRaises((ValueError, sqlite3.DatabaseError)):
            self.prepare(signer=SnapshotSigner(legacy))
        with closing(sqlite3.connect(legacy)) as db:
            self.assertEqual(list(db.iterdump()), before)

    def test_cli_requires_publication_id_only_for_durable_signing(self):
        script = Path(__file__).resolve().parents[1] / "fourthgraph/namespace/bsv_offchain_resolution.py"
        common = [sys.executable, str(script), "--config", "unused", "--apex", "pay.mo",
                  "--policy-bundle", "unused", "--target", "00" * 32, "--height", "1",
                  "--fixed-slot-regtest", "publish", "--agent-key", "unused", "--authorization", "unused",
                  "--records", "unused", "--output", "unused", "--not-before", "110", "--not-after", "130",
                  "--ttl", "10", "--utc-lower", "111", "--utc-upper", "112", "--watermarks", "unused"]
        for extra in (["--signer-db", "unused"], ["--sequence", "1", "--publication-id", "01" * 16]):
            with self.subTest(extra=extra):
                result = subprocess.run(common + extra, capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--publication-id is required with --signer-db", result.stderr)

    def test_successor_outpoint_requires_new_authorization_and_starts_its_own_stream(self):
        old = self.prepare()
        buyer = _key(3)
        successor = self.context | {"outpoint": {"txid": "04" * 32, "vout": 0}}
        with self.assertRaisesRegex(ValueError, "control outpoint"):
            self.prepare(context=successor)
        new_owner = public_key_hash160(compressed_public_key(buyer))
        with self.assertRaisesRegex(ValueError, "authenticated holder"):
            self.prepare(context=successor, owner_hash160=new_owner)
        certificate = sign_authorization(self.policy, successor, buyer)
        prepared = self.prepare(context=successor, owner_hash160=new_owner, authorization=certificate)
        self.assertEqual(prepared["body"]["sequence"], 1)
        self.assertNotEqual(old["body"]["authorization_digest"], prepared["body"]["authorization_digest"])
        self.assertEqual(self.prepare(zone_root="dd" * 32, publication_id="02" * 16)["body"]["sequence"], 2)


if __name__ == "__main__":
    unittest.main()
