"""Settlement extension for the archived six-process River replay."""

from dataclasses import replace
from hashlib import new, sha256
import json
from struct import pack, unpack_from
import subprocess
from time import perf_counter_ns

from fourthgraph.bsv.script import number, push
from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_all

from check_cash_showdown import finish, inputs_bytes, inputs_from, sign_fee
from check_closed_pot_settlement import LOCK, PLAN_SIZE, close_round, inspect
from check_dynamic_raise import compile_action_wasm
from check_funded_flop import FlopWasm, fees
from check_signed_private_spends import (
    BSV_CHRONICLE_FIXTURE_HEIGHT, SEATS, SIGNED_SEQUENCE, STAKE, compile_forth, signature, source, test_key,
)
from replay_e02_forth import BUILD_INPUTS, PROJECT
from setup_race import check

RIVER_STATE = 141
BETTING = bytes([3, 1])
SHOWDOWN = bytes([3, 3, 255])
HOLE_SLOTS = (5, 11, 0, 6, 1, 7, 2, 8, 3, 9, 4, 10)
SHARE_LENGTH = 133  # sender, slot, compressed token, canonical DLEQ
TABLE_STACK = 10_000
BOND = 250_000
SIDEPOT_WAGERS = (15_000, 15_000, 11_000, 9_000, 6_000, 4_000)


def build_artifacts(cli, workspace):
    return {
        "river-check.wasm": compile_action_wasm(cli, PROJECT / "forth" / "river-showdown-action-exp.fth", workspace),
        "closed-pots.wasm": compile_action_wasm(cli, PROJECT / "forth" / "closed-pots.fth", workspace),
    }


def game_state(transaction):
    game = transaction.outputs[0]
    check(game.value == STAKE and game.script[:2] == bytes([76, RIVER_STATE]),
          "unexpected funded River output")
    return game.script[2:2 + RIVER_STATE]


def point(transaction):
    return f"{transaction.txid()}:0"


def p2pkh_key(public):
    return b"\x76\xa9\x14" + new("ripemd160", sha256(public).digest()).digest() + b"\x88\xac"


def result_hash(result):
    return sha256(json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class RiverShowdown:
    def __init__(self, player, planner, workspace, settings, receive):
        self.player = player
        self.receive = receive
        self.planner = planner
        self.cli = settings["cli"]
        self.workspace = workspace
        self.setup = json.loads((workspace / "public-setup.json").read_bytes())
        self.key = test_key(player.seat + 10)
        roster = tuple(bytes.fromhex(key) for key in self.setup["roster"])
        self.payees = tuple(map(p2pkh_key, roster))
        self.multisig = number(SEATS) + b"".join(map(push, roster)) + number(SEATS) + b"\xae"
        self.river_actions = FlopWasm((workspace / "river-check.wasm").read_bytes())
        self.pots = FlopWasm((workspace / "closed-pots.wasm").read_bytes())
        self.river_code = compile_forth(
            self.cli, PROJECT / "forth" / "river-showdown-exp.fth", "river-check-exp",
            {**BUILD_INPUTS, "preflop-actors": b"".join(roster), "preflop-state": bytes(100),
             "preflop-amount-sequence": pack("<QI", STAKE, SIGNED_SEQUENCE)}, optimize=True,
        )
        self.cases = {}
        self.raw = {}
        self.river = player.head
        self.river_height = settings["height"]
        check(self.river.txid() == settings["txid"] and player.accepted[self.river.txid()] is self.river,
              "showdown requires this player's verified archived River")

    def stream(self, local, length):
        for connection in self.player.links.values():
            connection.sendall(local)
        packets = {remote: self.receive(connection, length)
                   for remote, connection in self.player.links.items()}
        packets[self.player.seat] = local
        return [packets[seat] for seat in range(SEATS)]

    def authorizations(self, candidate, parent, signers):
        game = parent.outputs[0]
        digest = preimage_all(candidate, 0, game.value, game.script)
        part = signature(self.key, digest) if self.player.seat in signers else b""
        frames = self.stream(bytes([len(part)]) + part.ljust(75, b"\0"), 76)
        check(all(0 < frame[0] <= 75 if seat in signers else frame[0] == 0
                  for seat, frame in enumerate(frames)),
              "missing or unexpected peer signature")
        return [frames[seat][1:1 + frames[seat][0]] for seat in signers]

    def cooperative(self, candidate, parent, fee=None):
        witnesses = self.authorizations(candidate, parent, tuple(range(SEATS)))
        signed = candidate.with_script(0, b"\0" + b"".join(witnesses))
        return sign_fee(signed, fee) if fee else signed

    def validate(self, label, spend, parents, height, expected="accepted", diagnostic=None):
        by_wire = {parent.txid_wire(): creation for parent, creation in parents}
        for transaction in (spend, *(parent for parent, _ in parents)):
            self.raw[transaction.txid()] = transaction.serialize().hex()
        request = {
            "schema": REQUEST_SCHEMA, "transaction_hex": self.raw[spend.txid()],
            "parents": [self.raw[parent.txid()] for parent, _ in parents],
            "utxo_heights": [by_wire[item.txid] for item in spend.inputs],
            "spend_height": height, "activation_height": BSV_CHRONICLE_FIXTURE_HEIGHT,
        }
        result = validate_spend(request)
        check(result.get("status") == expected and result.get("txid") == spend.txid()
              and (diagnostic is None or result.get("diagnostic") == diagnostic),
              (label, result))
        self.cases[label] = {
            **result, "bytes": len(spend.serialize()),
            "inputs": [f"{item.txid[::-1].hex()}:{item.vout}" for item in spend.inputs],
            "outputs": [{"sats": item.value, "script_sha256": sha256(item.script).hexdigest()}
                        for item in spend.outputs],
        }

    def check_river(self):
        initial = game_state(self.river)
        check(initial[:32] == self.player.hand and initial[100:132] == self.player.deck
              and initial[133:136] == BETTING + b"\x01"
              and self.river.outputs[0].script[2 + RIVER_STATE:] == b"\x75" + self.multisig,
              "archived River or roster mismatch")
        fee = fees("mesh-enter-river-checks")
        entered = self.cooperative(Transaction(inputs_from(self.river, fee),
                                                (Output(STAKE, push(initial) + self.river_code),)),
                                   self.river, fee)
        height = self.river_height + 1
        self.validate("river/enter-checks", entered, [(self.river, self.river_height), (fee, 1000)], height)
        parent = entered
        for step, actor in enumerate((1, 2, 3, 4, 5, 0), 1):
            state = game_state(parent)
            check(state[133:136] == BETTING + bytes([actor]), "River check order differs")
            fee = fees(f"mesh-river-check/{step}")
            lock = parent.outputs[0].script
            request = inputs_bytes(inputs_from(parent, fee)) + pack("<Q", len(lock)) + lock
            unsigned = Transaction.parse(self.river_actions.large_transaction("river-check-candidate", request, 4096))
            after = bytes([state[132] + 1]) + (BETTING + bytes([(actor + 1) % SEATS]) if actor else SHOWDOWN)
            check(unsigned == Transaction(inputs_from(parent, fee),
                                          (Output(STAKE, push(state[:132] + after + state[136:]) + self.river_code),)),
                  "WASM changed River board, ledger, or successor lock")
            parents = [(parent, height), (fee, 1000)]
            if step == 1:
                bad_sig, = self.authorizations(unsigned, parent, (2,))
                preimage = preimage_all(unsigned, 0, STAKE, lock)
                wrong = sign_fee(unsigned.with_script(0, push(preimage) + push(unsigned.inputs[1].outpoint()) + bad_sig), fee)
                self.validate("reject/river-check-out-of-turn", wrong, parents, height + 1, "rejected")
            sig, = self.authorizations(unsigned, parent, (actor,))
            preimage = preimage_all(unsigned, 0, STAKE, lock)
            signed = sign_fee(unsigned.with_script(0, push(preimage) + push(unsigned.inputs[1].outpoint()) + sig), fee)
            self.validate(f"river/check-{step}", signed, parents, height + 1)
            parent, height = signed, height + 1
        check(game_state(parent)[133:136] == SHOWDOWN, "River betting still open")
        return parent, height

    def rust(self, command, ready, **data):
        run = subprocess.run(
            [self.planner, *command], input=json.dumps({"setup": self.setup, "point": point(ready), **data}),
            capture_output=True, text=True, timeout=90,
        )
        check(run.returncode == 0, run.stderr)
        return json.loads(run.stdout)

    def open_holes(self, ready):
        state = game_state(ready)
        check(state[133:136] == SHOWDOWN and state[:32] == self.player.hand
              and state[100:132] == self.player.deck, "showdown gate is not bound to the closed River")
        outpoint = Input(ready.txid_wire(), 0).outpoint()
        own = self.rust(["--showdown-mesh-seat", str(self.player.seat)], ready)
        wire = b"".join(bytes([sender, slot]) + bytes.fromhex(token + proof)
                        for sender, slot, token, proof in own)
        length = 36 + len(HOLE_SLOTS) * SHARE_LENGTH
        check(len(wire) == length - 36, "wrong local proof packet length")
        packets = self.stream(outpoint + wire, length)
        bundles = [[] for _ in HOLE_SLOTS]
        for sender, packet in enumerate(packets):
            check(packet[:36] == outpoint, "showdown packet is for a different outpoint")
            for index, slot in enumerate(HOLE_SLOTS):
                start = 36 + index * SHARE_LENGTH
                part = packet[start:start + SHARE_LENGTH]
                check(part[:2] == bytes([sender, slot]), "showdown packet has wrong seat or slot")
                bundles[index].append([sender, slot, part[2:35].hex(), part[35:].hex()])
        verified = self.rust(["--verify-mesh-showdown"], ready, shares=bundles)
        cards = state[136:141] + bytes(verified["holes"])
        check(len(cards) == len(set(cards)) == 17, "duplicate or missing showdown card")
        commitment = sha256(b"poker-405-showdown/1" + outpoint + state + b"".join(packets)).digest()
        return cards, commitment, {"point": point(ready), "cards": list(cards), "shares": bundles, **verified}

    def settle(self, label, parent, height, cards, commitment, wagers, balances, expected_awards):
        plan = close_round(self.pots, tuple((1, wager, 0, balance + BOND)
                                           for wager, balance in zip(wagers, balances, strict=True)))
        check(len(plan) == PLAN_SIZE, "Forth rejected the completed contributions")
        parsed = inspect(plan)
        check(parsed["live"] == 63 and sum(wagers) == sum(value for _, value, _ in parsed["pots"])
              and sum(wagers) + sum(balances) + SEATS * BOND == parent.outputs[0].value,
              "frozen plan does not conserve chips and bonds")
        bindings = {
            "closed-cash-plan": plan, "closed-cash-payees": b"".join(self.payees),
            "closed-cash-hand": self.player.hand, "closed-cash-cards-hash": sha256(self.player.hand + cards).digest(),
        }
        lock = compile_forth(self.cli, LOCK, "closed-cash-settle", bindings)
        guard = compile_forth(self.cli, LOCK, "closed-cash-guard", bindings)
        check(lock.endswith(b"\xab" + guard), "wrong code separator suffix")
        fee = fees(f"mesh-{label}-showdown")
        candidate = Transaction(inputs_from(parent, fee),
                                (Output(STAKE, lock), Output(0, b"\0\x6a" + push(commitment))))
        show = self.cooperative(candidate, parent, fee)
        self.validate(f"{label}/showdown", show, [(parent, height), (fee, 1000)], height + 1)
        height += 1
        fee = fees(f"mesh-{label}-settle")
        inputs = inputs_from(show, fee)
        request = inputs_bytes(inputs) + plan + cards + b"".join(self.payees)
        candidate = Transaction.parse(self.pots.large_transaction("settle-closed-pots", request, 1024))
        amounts = [o.value for o in candidate.outputs]
        awards = [amount - BOND - balance for amount, balance in zip(amounts, balances, strict=True)]
        check(tuple(awards) == expected_awards, "WASM awards disagree with the fixed card vector")
        check(candidate.inputs == inputs and tuple(o.script for o in candidate.outputs) == self.payees
              and sum(amounts) == STAKE and all(amount >= BOND for amount in amounts),
              "WASM produced an invalid payment candidate")
        outputs = candidate.outputs
        shifted = (replace(outputs[0], value=amounts[0] - 1), replace(outputs[1], value=amounts[1] + 1), *outputs[2:])
        redirected = (*outputs[:-1], replace(outputs[-1], script=self.payees[0]))
        parents = [(show, height), (fee, 1000)]
        for name, mutation, opening in (
            ("amount", shifted, cards),
            ("recipient", redirected, cards),
            ("order", tuple(reversed(outputs)), cards),
            ("hole-card", outputs, cards[:5] + bytes([cards[5] ^ 1]) + cards[6:]),
        ):
            wrong = finish(replace(candidate, outputs=mutation), show, fee, guard, (opening,))
            self.validate(f"reject/{label}-{name}", wrong, parents, height + 1, "rejected")
        if len(parsed["pots"]) > 1:
            # Seat 5 wins the main pot but cannot contest any side pot.
            wrong_outputs = tuple(Output(BOND + (sum(wagers) if i == 5 else 0), payee)
                                  for i, payee in enumerate(self.payees))
            wrong = finish(replace(candidate, outputs=wrong_outputs), show, fee, guard, (cards,))
            self.validate("reject/unequal-side-pots-paid-to-main-winner", wrong, parents, height + 1, "rejected")
        forged = finish(replace(candidate, outputs=shifted), show, fee, guard, (cards,),
                        alleged=preimage_all(candidate, 0, STAKE, guard))
        self.validate(f"reject/{label}-payment-preimage", forged, parents, height + 1, "rejected")
        payment = finish(candidate, show, fee, guard, (cards,))
        self.validate(f"{label}/settle", payment, parents, height + 1)
        return {"showdown": show.txid(), "payment": payment.txid(), "pot_plan": parsed,
                "paid_sats": amounts, "bond_return_per_seat": BOND,
                "pot_awards_sats": awards}

    def run(self):
        started = perf_counter_ns()
        ready, height = self.check_river()
        closed = perf_counter_ns()
        cards, commitment, proof_evidence = self.open_holes(ready)
        opened = perf_counter_ns()
        wagers = unpack_from("<6Q", game_state(ready), 52)
        check(wagers == (5873,) * SEATS, "wrong archived contributions")
        actual = self.settle("actual", ready, height, cards, commitment, wagers,
                             tuple(TABLE_STACK - wager for wager in wagers), (0, 0, 0, 0, 0, 35_238))
        check(actual["pot_plan"]["pots"] == [(5873, 35_238, 63)], "archived hand must have one main pot")

        # The archived branch has equal stacks and equal contributions. Exercise
        # contested side pots with the same verified cards under separate funding.
        seed = source("mesh showdown independent unequal all-ins", STAKE, b"\x51")
        fund = Transaction((Input(seed.txid_wire(), 0),), (Output(STAKE, self.multisig),))
        self.validate("unequal/fund", fund, [(seed, 1000)], 1001)
        uneven = self.settle("unequal", fund, 1001, cards, commitment, SIDEPOT_WAGERS, (0,) * SEATS,
                             (26_000, 0, 0, 0, 10_000, 24_000))
        check(uneven["pot_plan"]["pots"] == [
            (4000, 24_000, 63), (6000, 10_000, 31), (9000, 12_000, 15),
            (11000, 6000, 7), (15000, 8000, 3),
        ], "side-pot amounts or eligibility differ")
        report = {"river": point(self.river), "showdown_ready": point(ready), "holes": proof_evidence,
                  "actual": actual, "unequal_all_in_fixture": uneven, "cases": self.cases, "transactions": self.raw}
        elapsed = perf_counter_ns()
        # All six independently derive exactly the same evidence. Only one copy
        # of the already public showdown transcript and transactions is written.
        if self.player.seat == 0:
            (self.workspace / "showdown-evidence.json").write_text(json.dumps(report, indent=2) + "\n")
        return {"digest": result_hash(report), "seat": self.player.seat,
                "river_checks_ms": (closed - started) / 1e6, "hole_exchange_and_verify_ms": (opened - closed) / 1e6,
                "settlement_and_controls_ms": (elapsed - opened) / 1e6}
