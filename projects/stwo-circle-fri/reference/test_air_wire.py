"""Check the fixed AIR statement, witness, and synthetic transaction encodings."""

from copy import deepcopy
from hashlib import sha256
from importlib.util import find_spec
import json
from time import perf_counter_ns
import unittest

from fourthgraph.bsv.evaluate import evaluate
from fourthgraph.bsv.script import asm, push, script_operations
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Input, Output, Transaction

from air_profile import AIR_PACKET_BYTES, AirStatement, air_packet
from check_matrix import FIXTURES, LATEST, build
from circle_profile import P, le
from lock_record import require_recorded_lock
from verify import accepts


class AirWireTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = [json.loads(path.read_bytes()) for path, _ in FIXTURES.values()]
        cls.public = cls.fixtures[0]["statement"]

    def test_statement_and_opening_round_trip(self):
        for name, archive in zip(FIXTURES, self.fixtures, strict=True):
            with self.subTest(fixture=name):
                decoded = json.loads(json.dumps(archive))
                public = AirStatement.parse(decoded["statement"])
                self.assertEqual(public, AirStatement.parse(archive["statement"]))
                packet = air_packet(decoded["native_proof"], public)
                self.assertEqual(packet, air_packet(archive["native_proof"], public))
                self.assertEqual(len(packet), AIR_PACKET_BYTES)
                unlock = push(packet)
                self.assertEqual(list(script_operations(unlock)), [unlock])
                self.assertEqual(unlock[:3], b"\x4d" + AIR_PACKET_BYTES.to_bytes(2, "little"))
                self.assertEqual(unlock[3:], packet)
                if name == "square_air":
                    self.assertEqual(unlock, (LATEST.parent / "v0.3.0/unlock.bin").read_bytes())

    def test_public_input_width_and_order(self):
        trace, composition = self.public["samples"]
        for samples in ([trace[:-1], composition], [trace, composition + [composition[0]]],
                        [composition, trace]):
            with self.assertRaisesRegex(ValueError, "two trace samples and eight composition samples"):
                AirStatement.parse({**self.public, "samples": samples})
        with self.assertRaisesRegex(ValueError, "32 bytes of hexadecimal"):
            AirStatement.parse({**self.public, "trace_root": self.public["trace_root"][:-2]})
        for sample in (trace[0][:-1], trace[0] + [0]):
            with self.assertRaisesRegex(ValueError, "four canonical M31 limbs"):
                AirStatement.parse({**self.public, "samples": [[sample, trace[1]], composition]})

        reordered = AirStatement.parse({**self.public, "samples": [trace[::-1], composition]})
        with self.assertRaisesRegex(ValueError, "AIR OODS quotient"):
            reordered.transcript().verify_oods(reordered)
        with self.assertRaisesRegex(ValueError, "differs from the public statement"):
            air_packet(self.fixtures[0]["native_proof"], reordered)

    def test_public_m31_encoding_boundaries(self):
        for value in (0, P - 1, -1, P, True):
            with self.subTest(value=value):
                raw = deepcopy(self.public)
                raw["offset"] = value
                if type(value) is int and 0 <= value < P:
                    self.assertEqual(AirStatement.parse(raw).offset, value)
                else:
                    with self.assertRaisesRegex(ValueError, "offset must be canonical M31"):
                        AirStatement.parse(raw)
                raw["offset"] = self.public["offset"]
                raw["samples"][0][0][0] = value
                if type(value) is int and 0 <= value < P:
                    self.assertEqual(AirStatement.parse(raw).samples[0][0][:4], le(value))
                else:
                    with self.assertRaisesRegex(ValueError, "four canonical M31 limbs"):
                        AirStatement.parse(raw)

    def test_profile_and_public_commitment_binding(self):
        with self.assertRaisesRegex(ValueError, "expected a complete"):
            AirStatement.parse({**self.public, "profile": "different-profile"})
        wrong_config = deepcopy(self.fixtures[0]["native_proof"])
        wrong_config["config"]["fri_config"]["n_queries"] += 1
        with self.assertRaisesRegex(ValueError, "fixed configuration"):
            air_packet(wrong_config, AirStatement.parse(self.public))
        for first, second in (self.fixtures, self.fixtures[::-1]):
            with self.assertRaisesRegex(ValueError, "differs from the public statement"):
                air_packet(first["native_proof"], AirStatement.parse(second["statement"]))


class AirTransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.transactions = {}
        cls.recorded = json.loads((LATEST / "test-matrix.json").read_bytes())["fixtures"]
        for name, (path, _) in FIXTURES.items():
            fixture = json.loads(path.read_bytes())
            statement = AirStatement.parse(fixture["statement"])
            lock = build(statement)
            if name == "square_air":
                require_recorded_lock(lock, LATEST)
            unlock = push(air_packet(fixture["native_proof"], statement))
            parent = Transaction((Input(bytes(32), 0),), (Output(10_000, lock),))
            spend = Transaction((Input(parent.txid_wire(), 0, unlock),), (Output(9_000, asm("OP_1")),))
            cls.transactions[name] = (parent, spend)

    def spends(self):
        for name, (parent, spend) in self.transactions.items():
            foreign = next(other for key, (_, other) in self.transactions.items() if key != name)
            yield name, parent, spend, spend.with_script(0, foreign.inputs[0].script)

    def test_transaction_wire_and_script(self):
        for name, parent, spend, wrong_statement in self.spends():
            with self.subTest(fixture=name):
                recovered = []
                for transaction in (parent, spend, wrong_statement):
                    wire = transaction.serialize()
                    parsed = Transaction.parse(wire)
                    self.assertEqual(parsed, transaction)
                    self.assertEqual(parsed.serialize(), wire)
                    recovered.append(parsed)
                previous, decoded, swapped = recovered
                input_, = decoded.inputs
                self.assertEqual(input_.txid, previous.txid_wire())
                self.assertEqual(input_.vout, 0)
                lock = previous.outputs[input_.vout].script
                recorded = self.recorded[name]["public_forth_build_and_script_replay"]
                self.assertEqual((len(lock), sha256(lock).hexdigest()), (recorded["bytes"], recorded["sha256"]))
                peak = [0, 0]

                def observe(main, alt):
                    peak[0] = max(peak[0], len(main))
                    peak[1] = max(peak[1], len(alt))

                started = perf_counter_ns()
                self.assertTrue(accepts(lock, input_.script))
                elapsed_ms = (perf_counter_ns() - started) / 1_000_000
                self.assertEqual(evaluate(input_.script + lock, observe_stack=observe), ([b"\x01"], []))
                self.assertFalse(accepts(lock, swapped.inputs[0].script))
                print(json.dumps({"fixture": name, "lock_bytes": len(lock), "unlock_bytes": len(input_.script),
                                  "parent_bytes": len(previous.serialize()), "spend_bytes": len(decoded.serialize()),
                                  "peak_main_items": peak[0], "peak_alt_items": peak[1],
                                  "python_replay_ms": round(elapsed_ms, 1)}))

    @unittest.skipUnless(find_spec("tx_engine"), "install the pinned tools/requirements-chronicle.txt binding")
    def test_complete_inputs_with_pinned_chain_gang(self):
        for name, parent, spend, wrong_statement in self.spends():
            for transaction, expected in ((spend, "accepted"), (wrong_statement, "rejected")):
                with self.subTest(fixture=name, verdict=expected):
                    receipt = validate_spend({
                        "schema": REQUEST_SCHEMA,
                        "transaction_hex": transaction.serialize().hex(),
                        "parents": [parent.serialize().hex()],
                        "utxo_heights": [3],
                        "spend_height": 4,
                        "activation_height": 10,
                    })
                    self.assertEqual(receipt["status"], expected, receipt)
                    self.assertEqual(receipt["scope"], "input-scripts-at-supplied-heights")


if __name__ == "__main__":
    unittest.main()
