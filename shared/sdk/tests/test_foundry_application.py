"""Fail closed on malformed results and ambiguous application payloads."""

from dataclasses import asdict
from hashlib import sha256
from unittest import TestCase

from fourthgraph.bsv.transaction import Input, Output, Transaction
from shared.foundry_app import APP_VERSION, FoundryApplication
from shared.token_foundry import AcceptedOutput, Adapter, AdapterPin, Operation, Phase


PIN = AdapterPin("inert", "01" * 32, "02" * 32)
TX = Transaction((Input(b"\x03" * 32, 0),), (Output(1, b"\x6a"),))
RAW = TX.serialize()
OUTPUT = AcceptedOutput(f"{TX.txid()}:0", sha256(TX.outputs[0].serialize()).hexdigest(), PIN.profile_sha256)


class ApplicationTests(TestCase):
    def call(self, adapter, method, input, profile="fixture"):
        return FoundryApplication({"fixture": adapter}).call({
            "version": APP_VERSION, "profile": profile, "method": method, "input": input,
        })

    def test_assembly_rejects_an_output_digest_from_a_different_txout(self):
        effect = asdict(OUTPUT) | {"output_sha256": "04" * 32, "units": "1"}
        adapter = Adapter(PIN, PIN, {
            (Operation.ISSUE, Phase.PREPARE): lambda _: {"candidate": RAW},
            (Operation.ISSUE, Phase.ASSEMBLE): lambda _: {
                "candidate_sha256": sha256(RAW).hexdigest(), "transaction": RAW,
                "effects": {"consumed_outpoints": [], "minted_units": "1", "burned_units": "0",
                            "outputs": [effect]},
            },
        })
        prepared = self.call(adapter, "prepare", {"operation": "issue", "intent": {
            "recipient": "inert:holder", "units": "1",
        }})["result"]
        result = self.call(adapter, "assemble", {"prepared": prepared, "approvals": {}})
        self.assertEqual(result["error"]["code"], "InvalidBackendResult")

    def test_multi_input_intent_keeps_order_and_refuses_duplicate_inputs(self):
        captured = []
        def prepare(intent):
            captured.append(intent)
            return {"candidate": RAW}

        adapter = Adapter(PIN, PIN, {(Operation.TRANSFER, Phase.PREPARE): prepare})
        inputs = [asdict(OUTPUT) | {"outpoint": f"{TX.txid()}:{vout}"} for vout in range(4)]
        intent = {"inputs": inputs, "outputs": [{"recipient": f"inert:{index}", "units": "1"} for index in range(4)]}
        reply = self.call(adapter, "prepare", {"operation": "transfer", "intent": intent})
        self.assertTrue(reply["ok"])
        self.assertEqual(captured, [intent])
        duplicate = self.call(adapter, "prepare", {"operation": "transfer", "intent": intent | {"inputs": inputs[:1] * 4}})
        self.assertEqual(duplicate["error"]["code"], "InvalidRequest")
        missing = self.call(adapter, "capabilities", {}, profile="missing")
        self.assertEqual(missing["error"]["code"], "AdapterNotProvided")
        self.assertEqual(len(captured), 1)
