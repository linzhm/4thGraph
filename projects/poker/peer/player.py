"""One Poker client with local Rust cryptography and an independent WASM host."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import monotonic

from fourthgraph.bsv.script import push
from fourthgraph.bsv.transaction import Input, Output, Transaction, preimage_all

from mesh import Mesh, SEATS, encode, parse_endpoint, require
from funded import (FEE, FixtureChain, compile_table, compiler_inputs, complete_action, complete_fee,
                    fund_candidate, outpoint, payee, signed_push, wire)
from poker_v1 import Action, Move, PokerContractV1, PokerV1, Share, initial_state, require_paired_windows
from console import Console
from room import PAIRED_WINDOWS_PROFILE, confirm_room, read_room


LEGACY_PROFILE = "poker-406-table-v1"
INDEXED_PROFILE = "poker-406-table-v1-indexed-loop"
COMPACT_RANKING_PROFILE = "poker-406-table-v1-compact-ranking"
COMPACT_LANES_PROFILE = "poker-406-table-v1-compact-lanes"
PROOF_LOCKFILES = {
    LEGACY_PROFILE: None,
    INDEXED_PROFILE: "indexed-live-showdown-lock.fth",
    COMPACT_RANKING_PROFILE: "indexed-compact-ranking-lock.fth",
    COMPACT_LANES_PROFILE: "indexed-compact-lanes-lock.fth",
    PAIRED_WINDOWS_PROFILE: "paired-windows-lock.fth",
}


class Crypto:
    def __init__(self, binary, seat):
        self.process = subprocess.Popen([str(binary), str(seat)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        text=True, encoding="utf-8")

    def ask(self, op, **fields):
        self.process.stdin.write(json.dumps({"op": op, **fields}) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        require(bool(line), f"local crypto exited during {op}")
        result = json.loads(line)
        require("ok" in result, f"local crypto {op}: {result.get('error')}")
        return result["ok"]

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=5)
        self.process.stdout.close()


def log(event, **data):
    print(json.dumps({"event": event, **data}, separators=(",", ":")), flush=True)


def agree_invite(mesh, chain, *, profile=LEGACY_PROFILE, contract=None, room_commitment=None):
    roster = [{"identity_key": peer["identity_key"], "payout_script": payee(peer["identity_key"]).hex()}
              for peer in mesh.public_roster()]
    seats = list(mesh.seat_order)
    terms = {"profile": profile, "player_count": len(roster), "seat_order": seats,
             "roster": roster, "funding_source": chain.source.txid()}
    if contract is not None:
        terms["poker_contract"] = contract
    if room_commitment is not None:
        handoff = {"room_commitment": room_commitment, "chain_backend": "synthetic-chain-fixture",
                   "funding_source": terms["funding_source"]}
        mesh.agree("room_handoff", handoff)
        terms.update(handoff)
    # Seat 0 initiates the invitation. Every other peer verifies and confirms the exact ordered roster.
    expected = {**terms, "table": mesh.table_commitment(terms)}
    invite = mesh.broadcast("direct_table_invitation", 0, expected)
    require(invite == expected, "invitation differs from the pinned table")
    mesh.agree("seat_confirmation", sha256(encode(invite)).hexdigest())
    return invite


def shuffle(mesh, crypto, chain, directory, invite, package, cli):
    table, roster = invite["table"], invite["roster"]
    seats = len(roster)
    common = compiler_inputs(roster)
    fund = fund_candidate(cli, chain.source, common)
    chain.confirm(mesh, "fund", fund, (chain.source,), chain.validate_setup(fund, chain.source))
    log("fund_confirmed", outpoint=outpoint(fund).text())
    nonce = sha256(bytes.fromhex(table) + fund.txid_wire()).hexdigest()
    start = crypto.ask("register", roster=roster, fund=fund.txid(), table=table, nonce=nonce)
    own = start["registration"]
    messages = mesh.exchange("key_registration", lambda _: own)
    registrations = [own if seat == mesh.seat else messages[seat] for seat in range(seats)]
    count = crypto.ask("start", registrations=registrations)
    log("keys_verified", count=count)
    steps = []
    for seat in range(seats):
        proposal = crypto.ask("propose") if seat == mesh.seat else None
        step = mesh.broadcast(f"shuffle/{seat}", seat, proposal)
        require(crypto.ask("apply", step=step) == seat, "wrong shuffler verified")
        steps.append(step)
        log("shuffle_verified", shuffler=seat, ciphertext_hash=sha256(bytes.fromhex(step["encrypted_deck"])).hexdigest())
    material = crypto.ask("prepare")
    require(material["hand_id"] == start["hand_id"], "deck belongs to another hand")
    transcript = encode({"registrations": registrations, "shuffles": steps, "hand_id": material["hand_id"],
                         "terms": material["terms"], "deck": material["deck"], "invitation": invite})
    public_hash = sha256(transcript).hexdigest()
    mesh.agree("verified_transcript", public_hash)
    (directory / "public-transcript.json").write_bytes(transcript)
    log("deck_verified", shuffles=len(steps), deck=material["deck"], transcript_sha256=public_hash)
    hand_id = bytes.fromhex(material["hand_id"])
    material["initial_state"] = (
        package.initial_state(hand_id) if isinstance(package, PokerContractV1) else initial_state(package, seats, hand_id)
    )
    return fund, compile_table(cli, material, common, roster, proof_lockfile=PROOF_LOCKFILES[invite["profile"]])


def activate(mesh, chain, crypto, fund, compiled):
    seats = len(mesh.seat_order)
    draft = Transaction((Input(fund.txid_wire(), 0),), (Output(fund.outputs[0].value, compiled.activation),))
    mesh.agree("activation_candidate", draft.txid())
    own = signed_push(crypto, preimage_all(draft, 0, fund.outputs[0].value, fund.outputs[0].script)).hex()
    others = mesh.exchange("activation_signature", lambda _: own)
    witness = b"\x00" + b"".join(bytes.fromhex(own if seat == mesh.seat else others[seat]) for seat in range(seats))
    activation = draft.with_script(0, witness)
    chain.confirm(mesh, "activate", activation, (fund,), chain.validate_setup(activation, fund))
    log("activate_confirmed", outpoint=outpoint(activation).text())
    return activation


def private_deal(mesh, crypto, game):
    selected = wire(game.outpoint)

    def for_owner(peer):
        return {"outpoint": selected, "recipient": peer, "shares": crypto.ask("send_hole", outpoint=selected, recipient=peer)}

    messages = mesh.exchange("private_hole_shares", for_owner)
    packets = []
    for sender, item in messages.items():
        require(item["outpoint"] == selected and item["recipient"] == mesh.seat and len(item["shares"]) == 2 and
                all(share["sender"] == sender for share in item["shares"]), "private packet does not match its channel")
        packets.extend(item["shares"])
    result = crypto.ask("receive_holes", outpoint=selected, packets=packets)
    require(result == {"verified_hole_cards": 2, "received_private_shares": 2 * (len(mesh.seat_order) - 1)},
            "incomplete local private deal")
    mesh.agree("deal_complete", selected)
    log("private_deal_verified", **result, outpoint=game.outpoint.text())


def validate_action(legal, name, total):
    move = Move(name)
    require(move in legal.moves, f"{name} is not legal in this state")
    if move == Move.RAISE_TO:
        require(type(total) is int and legal.raise_to[0] <= total <= legal.raise_to[1], "outside legal raise range")
    else:
        require(total is None, "unexpected total")
    return Action(move, legal.seat, total)


def choose_action(mesh, game, legal, opening_total, console, opening_move=None):
    actor = legal.seat if legal.seat is not None else 0  # Seat 0 sponsors the unsigned settlement covenant.
    if console is not None:
        console.state(game, legal)
    proposal = None
    if actor == mesh.seat:
        move = next(move for move in (Move.CALL, Move.CHECK, Move.RAISE_TO, Move.REVEAL_BOARD, Move.SETTLE)
                    if move in legal.moves)
        total = opening_total if move == Move.RAISE_TO else None
        if opening_move is not None and game.state.sequence == 0:
            console.say("Your opening action | Poker App")
            chosen = validate_action(legal, *opening_move(game))
            move, total = chosen.move, chosen.total
        elif console is not None and move not in (Move.REVEAL_BOARD, Move.SETTLE):
            while True:
                try:
                    chosen = validate_action(legal, *console.read_move(legal.moves, legal.raise_to))
                    move, total = chosen.move, chosen.total
                    break
                except ValueError as error:
                    console.say(f"Rejected ({error}). Still at {game.outpoint.text()}")
        proposal = {"move": move.value, "total": total,
                    "outpoint": wire(game.outpoint)}
    remote = mesh.broadcast(f"action/{game.outpoint.text()}", actor, proposal)
    require(remote["outpoint"] == wire(game.outpoint), "unexpected action outpoint")
    return validate_action(legal, remote["move"], remote["total"]), actor


def public_openings(mesh, crypto, game, legal, action, table, ready_at):
    if action.move not in (Move.REVEAL_BOARD, Move.SETTLE):
        return ()
    selected = wire(game.outpoint)
    showdown = action.move == Move.SETTLE
    if showdown:
        own = crypto.ask("showdown", outpoint=selected)
    else:
        own = crypto.ask("release_board", outpoint=selected, street=game.state.street + 1, slots=legal.reveal_slots)
    envelope = {"outpoint": selected, "shares": own}
    others = mesh.exchange(f"open/{selected}", lambda _: envelope)
    result = []
    for player, message in {mesh.seat: envelope, **others}.items():
        require(message["outpoint"] == selected, "open packet references a different game output")
        if showdown:
            slots = {opening.slot for opening in table.holes if opening.recipient == player}
            expected = {(slot, seat) for slot in slots for seat in range(len(table.keys))}
        else:
            expected = {(slot, player) for slot in legal.reveal_slots}
        shares = message["shares"]
        require(len(shares) == len(expected) and {(item["slot"], item["sender"]) for item in shares} == expected,
                "public opening envelope does not match the peer and allotted slots")
        result.extend(Share(table.hand_id, table.deck, game.outpoint, item["slot"], item["sender"],
                            bytes.fromhex(item["proof"])) for item in shares)
    log("public_shares_received", street=game.state.street + 1, showdown=showdown, shares=len(result),
        outpoint=game.outpoint.text(), wait_ms=round((monotonic() - ready_at) * 1000, 3))
    return tuple(result)


def verify_action(mesh, chain, host, game, label, candidate, completed, parents):
    context = chain.arguments(completed, parents)
    result = host.verify_completed(game, candidate, completed.serialize(), **context)
    chain.confirm(mesh, label, completed, parents, result.script_receipt)
    return result


def prepare_proofs(mesh, chain, crypto, host, game, actor, roster):
    script = bytes.fromhex(roster[actor]["payout_script"])
    initial = chain.grant_fee(game.outpoint, "proofs", FEE, script)
    preview = host.prepare_proofs(game, game.outpoint, initial)
    reserve = sum(out.value for out in Transaction.parse(preview.unsigned).outputs)
    funding = chain.grant_fee(game.outpoint, "proofs", FEE + reserve, script)
    candidate = host.prepare_proofs(game, game.outpoint, funding)
    raw = None
    if actor == mesh.seat:
        raw = complete_fee(Transaction.parse(candidate.unsigned), candidate, crypto,
                           roster[actor]["identity_key"]).serialize().hex()
    completed = Transaction.parse(bytes.fromhex(mesh.broadcast(f"proof_funding/{wire(game.outpoint)}", actor, raw)))
    verify_action(mesh, chain, host, game, "prepare_proofs", candidate, completed, (funding,))
    return completed


def play(mesh, chain, crypto, host, game, compiled, roster, opening_total, console, *, on_observed=None, opening_move=None):
    for _ in range(40):
        ready_at = monotonic()
        legal = host.legal_actions(game, game.outpoint)
        action, actor = choose_action(mesh, game, legal, opening_total, console, opening_move)
        proofs = None
        if action.move == Move.SETTLE or (action.move == Move.REVEAL_BOARD and game.state.street > 0):
            proofs = prepare_proofs(mesh, chain, crypto, host, game, actor, roster)
        shares = public_openings(mesh, crypto, game, legal, action, compiled.table, ready_at)
        script = bytes.fromhex(roster[actor]["payout_script"])
        fee = chain.grant_fee(game.outpoint, "action", FEE, script)
        candidate = host.build_candidate(game, game.outpoint, action, fee, shares=shares, proof_parent=proofs)
        reserve = sum(out.value for out in Transaction.parse(candidate.unsigned).outputs) - host.stake
        require(reserve >= 0, "candidate lost game funds")
        if reserve:
            fee = chain.grant_fee(game.outpoint, "action", FEE + reserve, script)
            candidate = host.build_candidate(game, game.outpoint, action, fee, shares=shares, proof_parent=proofs)
        raw = None
        if actor == mesh.seat:
            completed = complete_action(candidate, action, game, proofs, compiled, crypto, roster[actor]["identity_key"])
            raw = completed.serialize().hex()
        completed = Transaction.parse(bytes.fromhex(mesh.broadcast(f"signed_action/{wire(game.outpoint)}", actor, raw)))
        parents = (game.transaction, fee) if proofs is None else (game.transaction, fee, proofs)
        result = verify_action(mesh, chain, host, game, action.move.value, candidate, completed, parents)
        if result.successor is None:
            payouts = [{"sats": item.value, "script": item.script.hex()} for item in result.payouts]
            terminal = {"game_outpoint": game.outpoint.text(), "settlement": completed.txid(), "payments": payouts,
                        "board": list(game.state.board), "verified_spends": len(chain.events)}
            mesh.agree("terminal_result", terminal)
            log("settlement_verified", **terminal)
            if console is not None:
                console.settlement(terminal, candidate.openings, compiled.table, roster)
            return terminal
        game = host.observe(completed, result.successor)
        require(game.state == candidate.successor, "selected successor differs from the WASM state")
        if on_observed is not None:
            on_observed(game)
        log("action_verified", move=action.move.value, actor=action.seat, seq=game.state.sequence,
            outpoint=game.outpoint.text(), street=int(game.state.street), board=game.state.board)
        if console is not None and action.move != Move.REVEAL_BOARD:
            amount = "" if action.total is None else f" {action.total}"
            console.say(f"Verified seat {actor} | {action.move.value}{amount}")
    raise RuntimeError("hand did not reach settlement")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seat", type=int, choices=range(SEATS))
    parser.add_argument("workspace", type=Path)
    parser.add_argument("crypto", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("fixture", type=Path, nargs="?")
    parser.add_argument("--seats", type=int, choices=range(2, SEATS + 1), default=SEATS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--all-in", action="store_true", help="local opening strategy wagers the full stack")
    mode.add_argument("--interactive", action="store_true", help="read this seat's betting actions from its terminal")
    mode.add_argument("--room", type=Path, help="confirm private Testnet room terms with all invited seats")
    parser.add_argument("--listen", type=parse_endpoint, help="private IPv4:port with manually confirmed invitations")
    parser.add_argument("--hosted-fixture", type=parse_endpoint, metavar="127.0.0.1:PORT",
                        help="allow the local Poker App to continue the confirmed room on the synthetic fixture")
    parser.add_argument("--poker-manifest-sha256", help="require Poker v1 identity and this compiler package manifest hash")
    compilation = parser.add_mutually_exclusive_group()
    compilation.add_argument("--indexed-loop", dest="profile", action="store_const", const=INDEXED_PROFILE,
                             help="use the indexed Script proof loops for this table")
    compilation.add_argument("--compact-ranking", dest="profile", action="store_const", const=COMPACT_RANKING_PROFILE,
                             help="use indexed proof loops and compact showdown rankings")
    compilation.add_argument("--compact-lanes", dest="profile", action="store_const", const=COMPACT_LANES_PROFILE,
                             help="also share card reconstruction across proof lanes")
    compilation.add_argument("--paired-windows", dest="profile", action="store_const", const=PAIRED_WINDOWS_PROFILE,
                             help="also group proof arithmetic into two-bit windows")
    parser.set_defaults(profile=LEGACY_PROFILE)
    parser.add_argument("--4thg", default="4thg", dest="cli")
    args = parser.parse_args()
    if args.hosted_fixture is not None:
        callback_host, callback_port = args.hosted_fixture
        require(callback_host == "127.0.0.1" and callback_port <= 32767,
                "hosted fixture requires 127.0.0.1 and a port from 1 to 32767")
        require(args.room is not None and args.fixture is not None, "hosted fixture requires room terms and a chain fixture")
    room = None
    if args.room is not None:
        require(args.listen is not None, "room confirmation requires an explicit private listener")
        require(args.fixture is None or args.hosted_fixture is not None,
                "room confirmation accepts a chain fixture only in hosted mode")
        require(args.poker_manifest_sha256 is None and args.profile == LEGACY_PROFILE,
                "room confirmation loads the package identity and proof profile from the room terms")
        room = read_room(args.room)
        args.seats = len(room["seat_order"])
        args.profile = room["profile"]
        args.poker_manifest_sha256 = room["poker_contract"]["manifest_sha256"]
    else:
        require(args.fixture is not None, "the offline player requires a chain fixture")
    require(args.seat < args.seats, "seat outside active roster")
    require(args.listen is None or args.interactive or room is not None, "direct invitations require an interactive terminal")
    contract = None
    if args.poker_manifest_sha256 is not None:
        args.package = PokerContractV1(args.package, args.seats, manifest_sha256=args.poker_manifest_sha256)
        contract = args.package
    if args.profile == PAIRED_WINDOWS_PROFILE:
        if contract is None:
            require_paired_windows(args.package, args.seats)
        else:
            contract.require_paired_windows()
    console = Console(args.seat) if args.interactive or room is not None else None
    directory = args.workspace / f"seat-{args.seat}"
    directory.mkdir(mode=0o700)
    with ExitStack() as resources:
        crypto = Crypto(args.crypto, args.seat)
        resources.callback(crypto.close)
        if room is None:
            chain = FixtureChain(json.loads(args.fixture.read_bytes()), args.seats)
        else:
            require(crypto.ask("capabilities").get("testnet_registration") == 1,
                    "room requires a Testnet registration v1 worker")
        identity = crypto.ask("identity")
        if console is not None and args.listen is None:
            console.say(f"Seat {args.seat} | Waiting for {args.seats - 1} peers on loopback")
        mesh = Mesh(args.seat, args.seats, directory, args.workspace / "invitations", identity, args.listen, console)
        resources.callback(mesh.close)
        hosted = None
        if args.hosted_fixture is not None:
            from hosted_seat import HostedSeat

            hosted = resources.enter_context(HostedSeat(contract, directory, args.hosted_fixture, args.seat))
        room_commitment = None
        if room is not None:
            receipt = confirm_room(mesh, room, contract, console)
            (directory / "room-ready.json").write_bytes(encode(receipt) + b"\n")
            log("room_confirmed", commitment=receipt["commitment"], player_count=args.seats,
                peer_count=len(mesh.seat_order) - 1)
            if hosted is None:
                console.say(f"Room confirmed by all {args.seats} seats | Testnet hand pending")
                return
            hosted.confirm(receipt, on_wait=lambda: console.say(
                f"Room confirmed by all {args.seats} seats | Awaiting Poker App continuation"))
            room_commitment = receipt["commitment"]
            chain = FixtureChain(json.loads(args.fixture.read_bytes()), args.seats)
        terms = {"contract": contract.identity} if contract else {}
        invite = agree_invite(mesh, chain, profile=args.profile, room_commitment=room_commitment, **terms)
        log("seated", table=invite["table"], player_count=invite["player_count"], seat_order=invite["seat_order"],
            peer_count=len(mesh.seat_order) - 1, tls="1.3", identity=invite["roster"][mesh.seat]["identity_key"])
        if console is not None:
            console.say("Verifying the shuffle and preparing the funded hand")
        fund, compiled = shuffle(mesh, crypto, chain, directory, invite, args.package, args.cli)
        activation = activate(mesh, chain, crypto, fund, compiled)
        host = contract.bind(compiled.table) if contract else PokerV1(args.package, compiled.table)
        game = host.observe(activation, outpoint(activation))
        private_deal(mesh, crypto, game)
        on_observed = None
        if hosted is not None:
            def on_observed(observed):
                script = bytes.fromhex(invite["roster"][observed.state.seat]["payout_script"])
                hosted.observe(compiled.table, observed, lambda point: chain.grant_fee(point, "action", FEE, script))

            on_observed(game)
        if console is not None:
            console.dealt(crypto.ask("own_cards"))
        terminal = play(mesh, chain, crypto, host, game, compiled, invite["roster"],
                        10_000 if args.all_in else 5_873, console, on_observed=on_observed,
                        opening_move=hosted.opening_move if hosted is not None else None)
        chain.save(directory / "public-chain.json.gz")
        (directory / "result.json").write_bytes(encode(terminal) + b"\n")


if __name__ == "__main__":
    main()
