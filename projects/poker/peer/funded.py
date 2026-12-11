"""Use the existing Forth templates and WASM candidates on peer-owned hands."""

from dataclasses import dataclass, replace
import gzip
from hashlib import new, sha256
import json
from pathlib import Path
from struct import pack
import sys

from fourthgraph.bsv.script import is_compressed_public_key, push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import MAX_MONEY, Input, Outpoint, Output, Transaction, hash256, preimage_all

from mesh import SEATS, require
from testnet_chain import ConfirmedCoin


PROJECT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT / "host"), str(PROJECT / "reference")]
from poker_v1 import Move, Opening, Phase, Table, board_slots
from check_flop_template_compression import proof_repetitions
from check_live_showdown import LOCK, showdown_defaults, showdown_templates
from check_river import compile_river_layout
from check_signed_private_spends import FEE, SIGNED_SEQUENCE, compile_forth
from check_turn import compile_board_proofs
from replay_e02_forth import BUILD_INPUTS


def outpoint(tx):
    return Outpoint(tx.txid_wire(), 0)


def wire(out):
    return Input(out.txid, out.vout).outpoint().hex()


def payee(identity):
    return b"\x76\xa9\x14" + new("ripemd160", sha256(bytes.fromhex(identity)).digest()).digest() + b"\x88\xac"


SEAT_STAKE = 260_000


def fixture_funding(config, seats):
    """Read the synthetic grant template at the committed table's value."""
    template = Transaction.parse(bytes.fromhex(config["funding_source"]))
    return replace(template, outputs=(replace(template.outputs[0], value=seats * SEAT_STAKE),))


def compiler_inputs(roster):
    return {**BUILD_INPUTS, "preflop-actors": b"".join(bytes.fromhex(item["identity_key"]) for item in roster).ljust(198, b"\0"),
            "preflop-state": bytes(100), "preflop-amount-sequence": pack("<QI", len(roster) * SEAT_STAKE, SIGNED_SEQUENCE)}


def _fund_lock(cli, bindings):
    return compile_forth(cli, PROJECT / "forth/preflop-lock.fth", "preflop-fund", bindings)


def fund_candidate(cli, source, bindings):
    return Transaction((Input(source.txid_wire(), 0),), (Output(source.outputs[0].value, _fund_lock(cli, bindings)),))


def _confirmed_output(coin):
    require(isinstance(coin, ConfirmedCoin), "setup requires a confirmed Testnet coin")
    parent = coin.parent.transaction
    point = coin.outpoint
    require(point.txid == parent.txid_wire() and coin.parent.txid == point.txid[::-1].hex()
            and type(point.vout) is int and 0 <= point.vout < len(parent.outputs)
            and coin.output == parent.outputs[point.vout], "confirmed coin differs from its parent output")
    return coin.output


def testnet_fund_candidate(cli, roster, grants, *, fund_fee, activate_fee):
    """Return unsigned Fund and one SIGHASH_ALL|FORKID preimage per seat grant.

    The caller obtains the ordered grants from TestnetChain.unspent. Each seat
    supplies its stake. Any excess pays the two explicitly agreed setup fees.
    """
    seats = len(roster)
    grants = tuple(grants)
    require(2 <= seats <= SEATS and len(grants) == seats, "expected one Testnet grant per active seat")
    require(all(type(fee) is int and fee >= 0 for fee in (fund_fee, activate_fee)),
            "setup fees must be nonnegative integer satoshis")
    identities = tuple(bytes.fromhex(item["identity_key"]) for item in roster)
    require(len(set(identities)) == seats and all(map(is_compressed_public_key, identities)),
            "Testnet funding requires distinct compressed seat identities")
    outputs = tuple(map(_confirmed_output, grants))
    points = tuple(grant.outpoint for grant in grants)
    require(len(set(points)) == seats, "duplicate Testnet seat grant")
    require(all(output.script == payee(item["identity_key"]) and output.value >= SEAT_STAKE
                for item, output in zip(roster, outputs, strict=True)), "wrong Testnet seat grant owner or stake")
    fund_value = seats * SEAT_STAKE + activate_fee
    expected = fund_value + fund_fee
    require(expected <= MAX_MONEY and sum(output.value for output in outputs) == expected,
            "Testnet grants must fund exactly the seat stakes and both setup fees")
    script = _fund_lock(cli, compiler_inputs(roster))
    draft = Transaction(tuple(Input(point.txid, point.vout) for point in points), (Output(fund_value, script),))
    preimages = tuple(preimage_all(draft, index, output.value, output.script) for index, output in enumerate(outputs))
    return draft, preimages


def testnet_activate_candidate(fund_draft, confirmed_fund, compiled, *, activate_fee):
    """Return unsigned Activate and the common SIGHASH_ALL|FORKID preimage.

    Confirm the signed Fund output through TestnetChain.unspent before compiling
    the table. Pass the agreed Fund draft to exclude unrelated confirmed coins.
    """
    fund_output = _confirmed_output(confirmed_fund)
    fund = confirmed_fund.parent.transaction
    seats = len(fund_draft.inputs)
    game_value = seats * SEAT_STAKE
    require(type(activate_fee) is int and activate_fee >= 0, "Activate fee must be nonnegative integer satoshis")
    require(confirmed_fund.outpoint.vout == 0 and len(fund.outputs) == 1 and all(item.script for item in fund.inputs)
            and replace(fund, inputs=tuple(replace(item, script=b"") for item in fund.inputs)) == fund_draft,
            "confirmed Fund differs from the agreed unsigned candidate")
    require(2 <= seats <= SEATS and len(compiled.table.keys) == seats and compiled.activation,
            "compiled activation does not match the Fund seat count")
    require(fund_output.value == game_value + activate_fee, "Fund value does not match the stake and Activate fee")
    draft = Transaction((Input(confirmed_fund.outpoint.txid, 0),), (Output(game_value, compiled.activation),))
    return draft, preimage_all(draft, 0, fund_output.value, fund_output.script)


@dataclass(frozen=True)
class CompiledTable:
    table: Table
    activation: bytes
    board_guards: tuple
    board_descriptions: tuple
    payment_guard: bytes
    hole_guards: tuple
    hole_descriptions: bytes


def compile_table(cli, material, bindings, roster, *, proof_lockfile=None):
    """Supply public inputs to the original Forth compiler, with no fixture planner."""
    payees = tuple(bytes.fromhex(item["payout_script"]) for item in roster)
    source = LOCK.with_name(proof_lockfile) if proof_lockfile else None
    proof_options = {"lockfile": source} if source else {}
    if source:
        bindings = {**bindings, **showdown_defaults(payees)}
    showdown, river_betting, showdown_code, payment_guard, hole_bodies, hole_guards, hole_desc, _ = (
        showdown_templates(cli, bindings, material, payees, source or LOCK))
    _, _, (turn_slot,), (river_slot,) = board_slots(len(roster))
    turn_bodies, turn_guards, turn_desc, _ = compile_board_proofs(
        cli, bindings, material, material["turn_statement"], turn_slot, 2, **proof_options)
    river_bodies, river_guards, river_desc, _ = compile_board_proofs(
        cli, bindings, material, material["river_statement"], river_slot, 3, **proof_options)
    layout, turn_betting, river_wait = compile_river_layout(
        cli, bindings, material, turn_desc, river_desc, showdown=showdown, source=source)
    activation, _, flop_code, atom, desc, _, flop_guards = layout
    statements = (*material["statements"], material["turn_statement"], material["river_statement"])
    board = tuple(Opening(item["slot"], bytes.fromhex(item["ciphertext"])) for item in statements)
    holes = tuple(Opening(item["slot"], bytes.fromhex(item["ciphertext"]), item["seat"])
                  for item in material["hole_statements"])
    table = Table(bytes.fromhex(material["hand_id"]), bytes.fromhex(material["deck"]), bytes.fromhex(material["terms"]),
                  tuple(map(bytes.fromhex, material["public_keys"])), tuple(map(bytes.fromhex, material["card_encodings"])),
                  board, holes, payees, atom, desc, flop_code, turn_betting, river_wait, river_betting, showdown_code,
                  turn_bodies, river_bodies, tuple(hole_bodies), flop_repetitions=proof_repetitions(source))
    return CompiledTable(table, activation, (flop_guards, turn_guards, river_guards), (turn_desc, river_desc),
                         payment_guard, tuple(hole_guards), b"".join(pack("<I", len(part)) + part for part in hole_desc))


class FixtureChain:
    """Explicit offline chain inputs plus local verification of the common spend stream."""

    def __init__(self, config, seats):
        require(config["schema"] == "poker-406-chain-fixture/1", "unsupported chain fixture")
        require(config["confirmation"] == "next-height-after-local-script-and-peer-agreement", "wrong observation fixture")
        self.height = self.source_height = config["source_height"]
        self.activation = config["activation_height"]
        self.source = fixture_funding(config, seats)
        self.transactions = {self.source.txid(): self.source.serialize().hex()}
        self.heights = {self.source.txid_wire(): self.source_height}
        self.spent = set()
        self.events = []

    def grant_fee(self, game, purpose, value, script):
        marker = sha256(self.source.txid_wire() + game.txid + purpose.encode()).digest()
        return Transaction((Input(marker, 0),), (Output(value, script),))

    def arguments(self, tx, parents):
        by_hash = {parent.txid_wire(): parent for parent in parents}
        require(all((item.txid, item.vout) not in self.spent for item in tx.inputs), "fixture prevout was already spent")
        require(set(by_hash) == {item.txid for item in tx.inputs}, "missing or unused actual parent")
        return dict(parents=tuple((parent, self.heights.get(txid, self.source_height)) for txid, parent in by_hash.items()),
                    spend_height=self.height + 1, activation_height=self.activation)

    def validate_setup(self, tx, parent):
        context = self.arguments(tx, (parent,))
        row = validate_spend({"schema": REQUEST_SCHEMA, "transaction_hex": tx.serialize().hex(),
                              "parents": [parent.serialize().hex()], "utxo_heights": [context["parents"][0][1]],
                              "spend_height": context["spend_height"], "activation_height": self.activation})
        require(row["status"] == "accepted", row.get("diagnostic", "setup spend rejected"))
        return row

    def confirm(self, mesh, label, tx, parents, receipt):
        require(receipt["status"] == "accepted" and receipt["txid"] == tx.txid() and
                receipt["spend_height"] == self.height + 1, "invalid local Script receipt")
        mesh.agree(f"confirmed/{self.height + 1}", [label, receipt["txid"], receipt["parent_txids"]])
        self.height += 1
        self.heights[tx.txid_wire()] = self.height
        for parent in parents:
            self.transactions.setdefault(parent.txid(), parent.serialize().hex())
        self.transactions[tx.txid()] = tx.serialize().hex()
        self.spent.update((item.txid, item.vout) for item in tx.inputs)
        self.events.append({"label": label, "receipt": receipt})

    def save(self, path):
        with gzip.open(path, "wt", compresslevel=6) as output:
            json.dump({"events": self.events, "transactions": self.transactions}, output, separators=(",", ":"))


def signed_push(crypto, preimage):
    der = crypto.ask("sign", digest=hash256(preimage).hex())
    return push(bytes.fromhex(der) + b"\x41")


def complete_fee(tx, candidate, crypto, identity):
    fee = next(entry for entry in candidate.signing if entry.role in ("fee", "proof_funding"))
    return tx.with_script(fee.input_index, signed_push(crypto, fee.preimage) + push(bytes.fromhex(identity)))


def _code(output):
    return output.script[2 + output.script[1]:]


def _proof_witnesses(tx, proof_parent, guards, bundles, *, sibling=False):
    outputs = b"".join(output.serialize() for output in tx.outputs)
    for index, item in enumerate(tx.inputs[2:], 2):
        lane = item.vout - int(sibling)
        digest = preimage_all(tx, index, proof_parent.outputs[item.vout].value, guards[lane])
        witness = (digest, tx.inputs[1].outpoint(), outputs, bundles[lane // 2])
        tx = tx.with_script(index, b"".join(map(push, witness)))
    return tx


def _proof_prefix(proof):
    return pack("<I", proof.version) + b"\x01" + proof.inputs[0].serialize() + bytes([len(proof.outputs)])


def complete_action(candidate, action, game, proof_parent, compiled, crypto, identity):
    """Assemble the existing covenant witnesses after the local wallet signs."""
    tx = complete_fee(Transaction.parse(candidate.unsigned), candidate, crypto, identity)
    fee = tx.inputs[1].outpoint()
    bundles = tuple(item.script_bundle for item in candidate.openings)
    if action.move == Move.SETTLE:
        preimage = preimage_all(tx, 0, game.transaction.outputs[0].value, compiled.payment_guard)
        payload = (preimage, fee, _proof_prefix(proof_parent), compiled.hole_descriptions, tx.outputs[-1].script[-(len(compiled.table.keys) * 66):])
        return _proof_witnesses(tx.with_script(0, b"".join(map(push, payload))), proof_parent, compiled.hole_guards, bundles)

    actor = candidate.signing[0]
    require(actor.role == "acting_seat" and actor.seat == action.seat, "unexpected signing requirement")
    signature = signed_push(crypto, actor.preimage)
    if action.move in (Move.RAISE_TO, Move.CALL):
        target = action.total if action.move == Move.RAISE_TO else game.state.price
        script = push(actor.preimage) + push(fee) + push(pack("<Q", target)) + signature
        if len(tx.outputs) > 1:
            script += push(compiled.table.flop_outputs)
        return tx.with_script(0, script)
    if action.move == Move.CHECK:
        script = push(actor.preimage) + push(fee) + signature
        if game.state.street > 1 and candidate.successor.phase == Phase.WAITING:
            script += push(_code(tx.outputs[0]))
        return tx.with_script(0, script)
    deck = tx.outputs[1].script
    if game.state.street == 0:
        commitment = deck[-99:]
        payload = (actor.preimage, fee, commitment[:3], commitment[3:])
        tx = tx.with_script(0, b"".join(map(push, payload)) + signature)
        return _proof_witnesses(tx, game.transaction, compiled.board_guards[0], bundles, sibling=True)
    descriptions = compiled.board_descriptions[game.state.street - 1]
    payload = (fee, _proof_prefix(proof_parent), *descriptions, deck[-33:], actor.preimage)
    tx = tx.with_script(0, b"".join(map(push, payload)) + signature + push(_code(tx.outputs[0])))
    return _proof_witnesses(tx, proof_parent, compiled.board_guards[game.state.street], bundles)
