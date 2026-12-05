"""Exercise isolated receipt stores against exact fixture outpoints."""

from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fourthgraph.bsv.transaction import Outpoint, Transaction, hash256

from lifecycle_profile import require, selected_opening

NETWORK = "local-fixture"
SOURCE = "SPV Token fixture execution"


@dataclass(frozen=True)
class Coin:
    role: str
    kind: str
    units: int
    owner: str
    parent: Transaction
    vout: int
    height: int

    @property
    def outpoint(self):
        return Outpoint(self.parent.txid_wire(), self.vout)

    @property
    def output(self):
        return self.parent.outputs[self.vout]

    def receipt(self):
        return {"role": self.role, "kind": self.kind, "units": self.units, "holder": self.owner,
                "outpoint": self.outpoint.text(), "satoshis": self.output.value,
                "locking_script_hex": self.output.script.hex()}


def report_dict(report):
    row = asdict(report)
    for name in ("outpoint", "output"):
        if name in row:
            row[name] = getattr(report, name).text()
    for name in ("adopted_tip", "proof_block"):
        if row.get(name) is not None:
            row[name] = row[name][::-1].hex()
    return row


class Wallet:
    def __init__(self, path, owner, policy_id, detached, expected_output):
        self.path = path
        self.owner = owner
        self.policy_id = policy_id
        self.detached = detached
        self.expected_output = expected_output

    @property
    def token_vins(self):
        return (0, 1) if self.owner == "r1" else (0,)

    def inspect(self, tx, coin, receipt):
        require(coin.owner == self.owner and tx.outputs[coin.vout] == self.expected_output,
                "fixture_owner_mismatch")
        adapter = self.detached
        policy = adapter.RecipientPolicy(
            self.policy_id, "unconfigured", "", self.token_vins, coin.outpoint, 64, 68, "fixture", None,
        )
        return adapter.verify_handoff(self.owner, policy, receipt, transaction=tx)

    def save(self, tx, coin, receipt, parents):
        report = self.inspect(tx, coin, receipt)
        require(report.reason == "verifier_unavailable", "expected a bound fixture packet")
        path = self.path / f"{coin.parent.txid()}-{coin.vout}.json"
        data = json.dumps({
            "transaction_hex": tx.serialize().hex(), "coin": coin.receipt(),
            "direct_parents": [parent.serialize().hex() for parent in parents],
            "receipt": {"policy": receipt.profile_id, "parents": [(vin, point.text()) for vin, point in receipt.parents],
                        "outpoint": receipt.output.text(), "proof": receipt.proof.hex(), "opening": receipt.opening.hex()},
        }, sort_keys=True)
        # Publish a complete record atomically without replacing a prior import.
        with TemporaryDirectory(dir=self.path) as tmp:
            pending = Path(tmp) / "receipt.json"
            pending.write_text(data, encoding="utf-8")
            try:
                path.hardlink_to(pending)
            except FileExistsError:
                require(path.read_text(encoding="utf-8") == data, "existing_fixture_receipt_differs")
                return False, report
        return True, report

    def restore(self, point, role, units, height):
        path = self.path / f"{point.txid[::-1].hex()}-{point.vout}.json"
        data = json.loads(path.read_bytes())
        tx = Transaction.parse(bytes.fromhex(data["transaction_hex"]))
        coin = Coin(role, "token", units, self.owner, tx, point.vout, height)
        require(coin.outpoint == point and coin.receipt() == data["coin"]
                and coin.output == self.expected_output, "stored_fixture_coin_mismatch")
        direct_parents = {parent.txid_wire(): parent for parent in
                          (Transaction.parse(bytes.fromhex(raw)) for raw in data["direct_parents"])}
        require(set(direct_parents) == {item.txid for item in tx.inputs}
                and all(item.vout < len(direct_parents[item.txid].outputs) for item in tx.inputs),
                "stored_fixture_direct_parents_mismatch")
        row = data["receipt"]
        bindings = tuple((vin, Outpoint(tx.inputs[vin].txid, tx.inputs[vin].vout))
                         for vin in self.token_vins)
        require([(vin, point.text()) for vin, point in bindings] == [tuple(p) for p in row["parents"]]
                and row["outpoint"] == coin.outpoint.text(), "stored_fixture_receipt_binding_mismatch")
        restored = self.detached.Receipt(row["policy"], bindings, coin.outpoint,
                                         bytes.fromhex(row["proof"]), bytes.fromhex(row["opening"]))
        return coin, self.inspect(tx, coin, restored)


class FixtureEvidence:
    def __init__(self, output, chain, detached, regtest=None):
        self.output = output
        self.chain = chain
        self.detached = detached
        self.regtest = regtest
        self.network = regtest.network if regtest else NETWORK
        self.source = regtest.source if regtest else SOURCE
        self.scope = regtest.scope if regtest else "synthetic linked header view and fixture state"
        self.headers = []
        self.blocks = {}
        self.recipients = {}

    def begin(self, proof_profile, funding, height, admission, expected_output):
        self.policy = proof_profile
        self.expected_output = expected_output
        self.height = height
        self.add_header(funding, admission)
        for owner in ("r1", "r2"):
            (self.output / owner).mkdir()

    def add_header(self, tx, admission):
        previous = hash256(self.headers[-1]) if self.headers else bytes(32)
        if self.regtest:
            raw = self.regtest.header(tx, admission, self.chain)
            require(not self.headers or raw[4:36] == previous, "regtest header does not extend the adopted tip")
        else:
            raw = b"\x01\x00\x00\x00" + previous + tx.txid_wire() + bytes(12)
        self.headers.append(raw)
        self.blocks[tx.txid_wire()] = hash256(raw)

    def wallet(self, owner):
        return Wallet(self.output / owner, owner, self.policy, self.detached, self.expected_output(owner))

    def next_inputs(self, name, inputs):
        if name not in ("transfer", "partial-burn"):
            return inputs
        first, *rest = inputs
        restored, report = self.wallet(first.owner).restore(first.outpoint, first.role, first.units, first.height)
        require(report.proof_status == "unavailable", "fixture proof must stay unavailable")
        self.recipients[first.owner]["restored"] = report_dict(report)
        return (restored, *rest)

    def stage(self, name, tx, inputs, created, row, admission):
        self.add_header(tx, admission)
        tip = self.blocks[tx.txid_wire()]
        source_id = f"fixture-{name}"
        for coin, output in zip(created, row["vout"], strict=True):
            if coin.kind == "burn-receipt":
                output["chain"] = self.chain_result(coin.outpoint, tip)
                output["outpoint_observation"] = "inapplicable_unspendable_data"
            else:
                output["chain"] = self.observe(coin, tip, source_id, "unspent")
        row["chain"] = {
            "scope": self.scope,
            "transaction_inclusion": self.chain_result(Outpoint(tx.txid_wire(), 0), tip),
            "consumed_at_tip": [self.observe(item, tip, source_id, "spent") for item in inputs],
        }
        if name not in ("merge", "transfer"):
            return
        coin = created[0]
        wallet = self.wallet(coin.owner)
        vins = tuple(index for index, item in enumerate(inputs) if item.kind == "token")
        parents = tuple((index, inputs[index].outpoint) for index in vins)
        packet = self.detached.Receipt(self.policy, parents, coin.outpoint,
                                       b"inert fixture placeholder", selected_opening(tx, coin.vout))
        first, report = wallet.save(tx, coin, packet, (item.parent for item in inputs))
        duplicate, _ = wallet.save(tx, coin, packet, (item.parent for item in inputs))
        missing = wallet.inspect(tx, coin, None)
        sibling = wallet.inspect(tx, coin, replace(packet, output=Outpoint(tx.txid_wire(), 1)))
        require(first and not duplicate and missing.reason == "missing_receipt"
                and sibling.reason == "output_mismatch", "unexpected recipient fixture verdict")
        self.recipients[coin.owner] = {
            "outpoint": coin.outpoint.text(), "store_records": 1, "credited_fixture_units": coin.units,
            "proof_backed_credit": False, "cold_import": report_dict(report), "duplicate_added": duplicate,
            "missing_receipt": report_dict(missing), "sibling_reference": report_dict(sibling),
            "tip_checks": {"missing": self.observe(coin, tip),
                           "observed": self.observe(coin, tip, source_id, "unspent")},
        }
        if name == "transfer":
            self.spend_update(inputs[0], tip, name)

    def spend_update(self, coin, tip, name):
        previous = self.blocks[coin.outpoint.txid]
        observation_id = f"fixture-{name}"
        checks = self.recipients[coin.owner]["tip_checks"]
        stale = self.chain.OutpointObservation(self.network, previous, coin.outpoint, self.source,
                                               "previous fixture view", "unspent")
        checks["stale"] = self.chain_result(coin.outpoint, tip, stale)
        checks["subsequently_spent"] = self.observe(coin, tip, observation_id, "spent")
        require(checks["stale"]["observed_status"] == "unknown"
                and checks["subsequently_spent"]["observed_status"] == "spent",
                "unexpected tip-change observation")

    def observe(self, coin, tip, evidence_id=None, status=None):
        observation = None
        if evidence_id is not None:
            if self.regtest:
                status = self.regtest.observe(coin, tip, status)
                evidence_id = f"gettxout:{coin.outpoint.text()}:{tip[::-1].hex()}"
            observation = self.chain.OutpointObservation(self.network, tip, coin.outpoint, self.source,
                                                         evidence_id, status)
        return self.chain_result(coin.outpoint, tip, observation)

    def chain_result(self, outpoint, tip, observation=None):
        policy = self.chain.ChainPolicy(self.network, self.height, hash256(self.headers[0]), tip, 1, self.source)
        snapshot = self.chain.HeaderSnapshot(self.network, tuple(self.headers))
        proof = (self.regtest.proofs[outpoint.txid] if self.regtest else
                 self.chain.MerkleProof(self.blocks[outpoint.txid], 0, 1, ()))
        report = self.chain.replay_chain_evidence(policy, snapshot, outpoint, proof, observation=observation)
        require(report.inclusion == "included" and report.confirmation == "threshold_met",
                "header replay rejected the fixture transaction")
        row = report_dict(report)
        row["merkle_proof"] = {"index": proof.index, "leaf_count": proof.leaf_count,
                               "siblings": [sibling[::-1].hex() for sibling in proof.siblings]}
        return row

    def view(self):
        return {
            "scope": self.scope, "network": self.network, "checkpoint_height": self.height,
            "checkpoint_hash": hash256(self.headers[0])[::-1].hex(),
            "headers_in_order": [header.hex() for header in self.headers],
            "observation_source": self.source,
        }
