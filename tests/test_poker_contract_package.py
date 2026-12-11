"""Exercise the versioned Poker package through the host and peer entry points."""

from hashlib import sha256
from importlib.util import find_spec
import json
from pathlib import Path
import re
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction
from fourthgraph.compiler.wasm import build_package


ROOT = Path(__file__).resolve().parents[1]
POKER = ROOT / "projects" / "poker"
FORTH = POKER / "forth"
PEER = POKER / "peer"
MANIFEST_MISMATCH = "Poker package manifest SHA-256 mismatch"


def manifest_digest(package):
    return sha256((package / "manifest.json").read_bytes()).hexdigest()


@unittest.skipUnless(find_spec("wasmtime"), "requires Python wasmtime")
class PokerContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from projects.poker.host import poker_v1

        cls.host = poker_v1
        temporary = TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.package = cls.root / "poker"
        build_package(FORTH / "poker-v1.fth", None, cls.package)
        cls.digest = manifest_digest(cls.package)
        cls.wrong_identity = cls.build_variant("wrong-identity", "poker-contract-id", 0)
        cls.wrong_version = cls.build_variant("wrong-version", "poker-version", 2)
        cls.missing_export = cls.build_variant("missing-export", "poker-open")
        cls.legacy = cls.build_variant("legacy", "poker-contract-id")

    @classmethod
    def build_variant(cls, label, word, value=None):
        source = copytree(FORTH, cls.root / f"{label}-forth") / "poker-v1.fth"
        contents = source.read_text(encoding="utf-8")
        if value is None:
            pattern = rf"^export {re.escape(word)}\s*$"
            contents, modified = re.subn(pattern, "", contents, flags=re.MULTILINE)
        else:
            pattern = rf"^(: {re.escape(word)}\s+\([^)]*\))[^;]*;"
            contents, modified = re.subn(pattern, rf"\g<1> {value} ;", contents, flags=re.MULTILINE)
        if modified != 1:
            raise AssertionError(f"fixture expected exactly one declaration for {word}")
        source.write_text(contents, encoding="utf-8")
        package = cls.root / label
        build_package(source, None, package)
        return package

    def table(self, seats, hand_id):
        host = self.host
        return host.Table(
            hand_id=hand_id, deck=b"d" * 32, terms=b"t" * 32,
            keys=tuple(bytes([2]) + bytes([seat]) * 32 for seat in range(seats)),
            cards=tuple(bytes([2]) + bytes([card]) * 32 for card in range(52)),
            board=tuple(host.Opening(slot, bytes(66)) for slot in sum(host.board_slots(seats), ())),
            holes=tuple(host.Opening(slot, bytes(66), slot // 2) for slot in range(2 * seats)),
            payees=tuple(bytes([seat]) * 25 for seat in range(seats)),
            flop_atom=b"\x51", flop_outputs=b"", flop_code=b"\x51", turn_betting=b"\x51",
            river_wait=b"\x51", river_betting=b"\x51", showdown_code=b"\x51",
            turn_proofs=(b"\x51",) * 2, river_proofs=(b"\x51",) * 2, showdown_proofs=(b"\x51",) * (4 * seats),
        )

    def test_strict_contract_opens_and_binds_two_and_six_seats(self):
        host = self.host
        for seats, actor, wagers in ((2, 0, (1000, 2000)), (6, 3, (0, 1000, 2000, 0, 0, 0))):
            with self.subTest(seats=seats):
                contract = host.PokerContractV1(self.package, seats, manifest_sha256=self.digest)
                hand_id = bytes([seats]) * 32
                snapshot = contract.initial_state(hand_id)
                self.assertEqual(len(snapshot), 100)
                self.assertEqual(snapshot, host.initial_state(self.package, seats, hand_id))
                bound = contract.bind(self.table(seats, hand_id))
                self.assertIsInstance(bound, host.PokerV1)
                self.assertEqual((bound.version, bound.stake), (1, 260_000 * seats))
                script = bytes([0x4C, len(snapshot)]) + snapshot + b"\x51"
                tx = Transaction((Input(bytes(32), 0),), (Output(bound.stake, script),))
                outpoint = Outpoint(tx.txid_wire(), 0)
                game = bound.observe(tx, outpoint)
                self.assertEqual((game.state.hand_id, game.state.wagers), (hand_id, wagers))
                self.assertEqual(bound.legal_actions(game, outpoint), host.LegalActions(
                    (host.Move.RAISE_TO,), actor, (4000, 10_000), (),
                ))

    def assert_load_error(self, package, diagnostic, *, digest=None):
        with self.assertRaisesRegex(self.host.PokerError, diagnostic) as error:
            self.host.PokerContractV1(package, 2, manifest_sha256=digest)
        self.assertEqual(error.exception.code, self.host.Rejection.HOST_FAILURE)

    def test_artifact_hashes_do_not_substitute_for_runtime_abi_checks(self):
        cases = ((self.wrong_identity, r"[Ii]dentity|poker-contract-id"),
                 (self.wrong_version, r"[Vv]ersion"), (self.missing_export, r"poker-open"))
        for package, diagnostic in cases:
            with self.subTest(package=package.name):
                self.assert_load_error(package, diagnostic, digest=manifest_digest(package))

    def test_exact_manifest_pin_and_artifact_hashes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            package = copytree(self.package, root / "changed-manifest")
            manifest = package / "manifest.json"
            manifest.write_bytes(manifest.read_bytes() + b"\n")
            self.assertNotEqual(self.digest, manifest_digest(package))
            self.assert_load_error(package, MANIFEST_MISMATCH, digest=self.digest)
            self.host.PokerContractV1(package, 2, manifest_sha256=manifest_digest(package))
            for artifact in ("contract.wasm", "abi.json"):
                with self.subTest(artifact=artifact):
                    package = copytree(self.package, root / artifact)
                    path = package / artifact
                    path.write_bytes(path.read_bytes() + b"\0")
                    self.assert_load_error(package, re.escape(artifact), digest=self.digest)

    def test_rehashed_abi_cannot_declare_the_wrong_signature(self):
        with TemporaryDirectory() as directory:
            package = copytree(self.package, Path(directory) / "wrong-signature")
            path = package / "abi.json"
            abi = json.loads(path.read_bytes())
            entry = next(item for item in abi["exports"] if item["name"] == "poker-actions")
            entry["inputs"].pop()
            raw = json.dumps(abi).encode()
            path.write_bytes(raw)
            path = package / "manifest.json"
            manifest = json.loads(path.read_bytes())
            manifest["artifacts"]["abi.json"] = {"bytes": len(raw), "sha256": sha256(raw).hexdigest()}
            path.write_text(json.dumps(manifest), encoding="utf-8")
            self.assert_load_error(package, r"signature: poker-actions", digest=manifest_digest(package))

    def test_binding_keeps_the_verified_manifest_and_seat_count(self):
        with TemporaryDirectory() as directory:
            package = copytree(self.package, Path(directory) / "bound")
            contract = self.host.PokerContractV1(package, 2)
            hand_id = bytes(32)
            with self.assertRaisesRegex(self.host.PokerError, "seat count") as error:
                contract.bind(self.table(6, hand_id))
            self.assertEqual(error.exception.code, self.host.Rejection.INVALID_STATE)
            manifest = package / "manifest.json"
            manifest.write_bytes(manifest.read_bytes() + b"\n")
            with self.assertRaisesRegex(self.host.PokerError, MANIFEST_MISMATCH) as error:
                contract.bind(self.table(2, hand_id))
            self.assertEqual(error.exception.code, self.host.Rejection.HOST_FAILURE)

    def test_existing_host_can_load_legacy_package_without_identity(self):
        hand_id = bytes(32)
        self.assertEqual(self.host.initial_state(self.legacy, 2, hand_id),
                         self.host.PokerContractV1(self.package, 2).initial_state(hand_id))
        self.assert_load_error(self.legacy, r"[Ii]dentity|poker-contract-id")

    def invoke(self, entry, *args):
        return subprocess.run([sys.executable, str(PEER / entry), *map(str, args)], cwd=ROOT,
                              capture_output=True, text=True, timeout=20)

    def test_demo_rejects_pinned_package_before_crypto_setup(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            missing_worker = root / "nonexistent-crypto-worker"
            joined = root / "join"
            created = self.invoke("demo.py", "create", joined)
            self.assertEqual(created.returncode, 0, created.stderr)
            for mode, table, package, digest, options, diagnostic in (
                ("join", joined, self.package, "0" * 64, (), MANIFEST_MISMATCH),
                ("direct", root / "direct", self.wrong_identity, manifest_digest(self.wrong_identity),
                 ("--listen", "127.0.0.1:49380"), r"[Ii]dentity|poker-contract-id"),
            ):
                with self.subTest(mode=mode):
                    rejected = self.invoke("demo.py", mode, table, 0, missing_worker, package,
                                           "--poker-manifest-sha256", digest, *options)
                    self.assertNotEqual(rejected.returncode, 0)
                    self.assertRegex(rejected.stderr, diagnostic)
                    self.assertNotIn("FileNotFoundError", rejected.stderr)
                    self.assertFalse((table / "seat-0").exists())

    def test_run_forwards_manifest_pin_to_players(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            table = root / "automated"
            rejected = self.invoke("run.py", table, root / "nonexistent-crypto-worker", self.package,
                                   "--seats", 2, "--poker-manifest-sha256", "0" * 64)
            self.assertNotEqual(rejected.returncode, 0)
            diagnostics = rejected.stderr + "".join(path.read_text() for path in table.glob("seat-*.err"))
            self.assertIn(MANIFEST_MISMATCH, diagnostics)
            self.assertNotIn("FileNotFoundError", diagnostics)
            self.assertFalse(any(table.glob("seat-*/")))


if __name__ == "__main__":
    unittest.main()
