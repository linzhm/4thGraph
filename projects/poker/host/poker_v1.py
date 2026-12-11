"""Typed host for the funded Poker v1 Forth/WASM package."""

from dataclasses import dataclass, field, replace
from enum import Enum, IntEnum
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack

from wasmtime import Func, Instance, Module, Store

from fourthgraph.bsv.spend_validation import REQUEST_SCHEMA, validate_spend
from fourthgraph.bsv.transaction import Input, Outpoint, Output, Transaction, hash256, preimage_all
from fourthgraph.compiler.wasm import MODULE_ABI, PAGE_BYTES


VERSION = 1
CONTRACT_ID = 0x504F4B52
PROFILE = b"poker-ziffle-secp256k1-six-v1"
SEATS = 6
_WITNESS = 227
_PROOF = 131
_SEAT_STAKE = 260_000
_MAX_BYTES = 16 * 1024 * 1024
_ACTION_EXPORTS = {
    "poker-configure": 1,
    "poker-actions": 3,
    "poker-initial": 2,
    "emit-cached-board-share": 3,
    "poker-open": 2,
    "prepare-turn-proofs": 2,
    "prepare-showdown-proofs": 2,
    "close-rebet": 2,
    "poker-wager": 2,
    "check-rebet-flop": 2,
    "check-turn": 2,
    "check-river": 2,
    "reveal-rebet-flop": 2,
    "reveal-turn": 2,
    "reveal-final-river": 2,
    "settle-live-showdown": 2,
}


def board_slots(seat_count):
    flop = 2 * seat_count + 1
    return (), (flop, flop + 1, flop + 2), (flop + 4,), (flop + 6,)


class Rejection(str, Enum):
    INVALID_STATE = "invalid_state"
    ILLEGAL_ACTION = "illegal_action"
    EARLY_REVEAL = "early_reveal"
    STALE_OUTPOINT = "stale_outpoint"
    INVALID_MATERIAL = "invalid_material"
    CANDIDATE_MISMATCH = "candidate_mismatch"
    SCRIPT_REJECTED = "script_rejected"
    HOST_FAILURE = "host_failure"


class PokerError(ValueError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


class Street(IntEnum):
    PREFLOP = 0
    FLOP = 1
    TURN = 2
    RIVER = 3


class Phase(IntEnum):
    OPENING = 0
    BETTING = 1
    WAITING = 2


class Move(str, Enum):
    CALL = "call"
    RAISE_TO = "raise_to"
    CHECK = "check"
    REVEAL_BOARD = "reveal_board"
    SETTLE = "settle"


@dataclass(frozen=True)
class Action:
    move: Move
    seat: int | None = None
    total: int | None = None


@dataclass(frozen=True)
class HandState:
    hand_id: bytes
    deck: bytes
    sequence: int
    street: Street
    phase: Phase
    seat: int
    price: int
    wagers: tuple[int, ...]
    board: tuple[int, ...]


@dataclass(frozen=True)
class LegalActions:
    moves: tuple[Move, ...]
    seat: int | None
    raise_to: tuple[int, int] | None
    reveal_slots: tuple[int, ...]


@dataclass(frozen=True)
class Opening:
    slot: int
    ciphertext: bytes
    recipient: int | None = None


@dataclass(frozen=True)
class Table:
    """Previously authenticated profile and Forth-compiled table artifacts."""

    hand_id: bytes
    deck: bytes
    terms: bytes
    keys: tuple[bytes, ...]
    cards: tuple[bytes, ...]
    board: tuple[Opening, ...]
    holes: tuple[Opening, ...]
    payees: tuple[bytes, ...]
    flop_atom: bytes
    flop_outputs: bytes
    flop_code: bytes
    turn_betting: bytes
    river_wait: bytes
    river_betting: bytes
    showdown_code: bytes
    turn_proofs: tuple[bytes, ...]
    river_proofs: tuple[bytes, ...]
    showdown_proofs: tuple[bytes, ...]
    flop_repetitions: int = 256


@dataclass(frozen=True)
class ObservedGame:
    """Actual selected transaction from the host's verified chain observation."""

    transaction: Transaction
    outpoint: Outpoint
    state: HandState


@dataclass(frozen=True)
class LocalBoardCache:
    hand_id: bytes
    deck: bytes
    seat: int
    proofs: tuple[bytes, ...] = field(repr=False)  # Original proofs in public board slot order.


@dataclass(frozen=True)
class Share:
    hand_id: bytes
    deck: bytes
    outpoint: Outpoint
    slot: int
    seat: int
    proof: bytes  # Original #404 proof: T, A, B and z.


@dataclass(frozen=True)
class SigningRequirement:
    input_index: int
    outpoint: Outpoint
    role: str
    seat: int | None
    sighash: int
    preimage: bytes

    @property
    def digest(self):
        return hash256(self.preimage)


@dataclass(frozen=True)
class OpenedCard:
    slot: int
    card: int
    script_bundle: bytes  # Public opening payload for the existing proof input Script.


@dataclass(frozen=True)
class Candidate:
    game: Outpoint
    unsigned: bytes
    signing: tuple[SigningRequirement, ...]
    successor: HandState | None
    payouts: tuple[Output, ...]
    openings: tuple[OpenedCard, ...] = ()


@dataclass(frozen=True)
class VerifiedSpend:
    txid: bytes  # Wire order.
    successor: Outpoint | None
    payouts: tuple[Output, ...]
    script_receipt: dict


def _point(outpoint):
    return Input(outpoint.txid, outpoint.vout).outpoint()


def _checked(condition, code, detail):
    if not condition:
        raise PokerError(code, detail)


def _context(table, opening, seat, street):
    purpose = bytes((1, street)) if opening.recipient is None else bytes((0, opening.recipient))
    fields = (PROFILE, b"decryption-share", table.terms, table.deck, bytes((seat, opening.slot)),
              purpose, opening.ciphertext)
    return sha256(b"".join(len(field).to_bytes(8, "big") + field for field in fields)).digest()


class _Wasm:
    def __init__(self, package, seat_count=SEATS, *, strict=False, manifest_sha256=None):
        try:
            manifest_bytes = (package / "manifest.json").read_bytes()
            self.manifest_sha256 = sha256(manifest_bytes).hexdigest()
            if manifest_sha256 is not None and (not isinstance(manifest_sha256, str)
                                                or manifest_sha256.lower() != self.manifest_sha256):
                raise ValueError("Poker package manifest SHA-256 mismatch")
            manifest = json.loads(manifest_bytes)
            if manifest["schema"] != "4thgraph.forth-wasm-package/1":
                raise ValueError("unsupported Forth WASM package")
            wasm = (package / "contract.wasm").read_bytes()
            abi_bytes = (package / "abi.json").read_bytes()
            for name, raw in (("contract.wasm", wasm), ("abi.json", abi_bytes)):
                expected = manifest["artifacts"][name]
                if (len(raw), sha256(raw).hexdigest()) != (expected["bytes"], expected["sha256"]):
                    raise ValueError(f"package artifact differs from manifest: {name}")
            abi = json.loads(abi_bytes)
            if abi["schema"] != MODULE_ABI or abi["cell"]["type"] != "i64":
                raise ValueError("unsupported Forth WASM ABI")
            self.store = Store()
            self.exports = Instance(self.store, Module(self.store.engine, wasm), []).exports(self.store)
            memory = abi["memory"]
            self.memory = self.exports[memory["export"]]
            self.base = memory["input_base"]
            if not 0 < self.base <= memory["initial_bytes"] == self.memory.data_len(self.store):
                raise ValueError("invalid WASM memory layout")
            if strict:
                self._require_exports(abi, {"poker-contract-id": 0, "poker-version": 0})
                if self._call("poker-contract-id") != CONTRACT_ID:
                    raise ValueError("unsupported Poker contract identity")
            if self._call("poker-version") != VERSION:
                raise ValueError("unsupported Poker WASM version")
            if strict:
                self._require_exports(abi, _ACTION_EXPORTS)
                if "close-rebet-paired" in self.exports:
                    self._require_exports(abi, {"close-rebet-paired": 2})
            if "poker-configure" in self.exports:
                if self._call("poker-configure", seat_count) != 1:
                    raise ValueError("unsupported Poker table size")
            elif seat_count != SEATS:
                raise ValueError("the legacy Poker module is limited to six seats")
        except Exception as error:
            raise PokerError(Rejection.HOST_FAILURE, f"cannot load Poker WASM v1: {error}") from error

    def _require_exports(self, abi, required):
        declared = {}
        for entry in abi["exports"]:
            name = entry["name"]
            if name in declared:
                raise ValueError(f"duplicate Poker ABI export: {name}")
            declared[name] = entry
        for name, count in required.items():
            entry, function = declared.get(name), self.exports.get(name)
            if entry is None or not isinstance(function, Func):
                raise ValueError(f"missing Poker ABI export: {name}")
            signature = function.type(self.store)
            declared_arity = len(entry["inputs"]), len(entry["outputs"])
            actual_types = tuple(map(str, signature.params)), tuple(map(str, signature.results))
            if declared_arity != (count, 1) or actual_types != (("i64",) * count, ("i64",)):
                raise ValueError(f"invalid Poker ABI signature: {name}")

    def _call(self, entry, *args):
        return self.exports[entry](self.store, *args)

    def _buffers(self, request, capacity):
        # Keep the compiler's private data and the request, output and scratch disjoint.
        out = (self.base + len(request) + 7) & ~7
        pages = (out + capacity + 4096 - self.memory.data_len(self.store) + PAGE_BYTES - 1) // PAGE_BYTES
        if pages > 0:
            self.memory.grow(self.store, pages)
        self.memory.write(self.store, request, self.base)
        return out

    def actions(self, state):
        try:
            out = self._buffers(state, 16)
            flags = self._call("poker-actions", self.base, len(state), out)
            bounds = unpack("<QQ", self.memory.read(self.store, out, out + 16))
            if not 0 <= flags <= 127:
                raise ValueError("invalid legal action mask")
            return flags, bounds
        except Exception as error:
            raise PokerError(Rejection.HOST_FAILURE, "WASM action query failed") from error

    def bytes(self, entry, request, capacity, *, release=False):
        _checked(len(request) <= _MAX_BYTES and capacity <= _MAX_BYTES,
                 Rejection.INVALID_MATERIAL, "Poker v1 buffer limit exceeded")
        out = None
        try:
            out = self._buffers(request, capacity)
            if release:
                length = self._call(entry, self.base, self.base + 1200, out)
            else:
                length = self._call(entry, self.base, out)
            if not 0 <= length <= capacity:
                raise ValueError(f"invalid result length {length}")
            return bytes(self.memory.read(self.store, out, out + length))
        except Exception as error:
            raise PokerError(Rejection.HOST_FAILURE, f"WASM call failed: {entry}") from error
        finally:
            if release and out is not None:
                self.memory.write(self.store, bytes(out + capacity - self.base), self.base)


def _opening_state(wasm, hand_id):
    state = wasm.bytes("poker-initial", hand_id, 100)
    _checked(len(state) == 100, Rejection.HOST_FAILURE, "missing Forth opening snapshot")
    return state


def initial_state(package: Path, seats: int, hand_id: bytes) -> bytes:
    """Build the opening game snapshot from a compatible Poker WASM package."""
    _checked(len(hand_id) == 32, Rejection.INVALID_STATE, "invalid hand ID")
    return _opening_state(_Wasm(package, seats), hand_id)


def require_paired_windows(package: Path, seats: int) -> None:
    _require_paired_windows(_Wasm(package, seats))


def _require_paired_windows(wasm):
    _checked("close-rebet-paired" in wasm.exports, Rejection.HOST_FAILURE,
             "paired windows require the paired Poker WASM package")


class PokerContractV1:
    """Load a versioned standalone Poker package for one roster size."""

    version = VERSION

    def __init__(self, package: Path, seats: int, *, manifest_sha256: str | None = None):
        _checked(type(seats) is int and 2 <= seats <= SEATS, Rejection.INVALID_STATE, "unsupported Poker table size")
        self._package = Path(package).resolve()
        self._seats = seats
        self._wasm = _Wasm(self._package, seats, strict=True, manifest_sha256=manifest_sha256)

    @property
    def manifest_sha256(self):
        return self._wasm.manifest_sha256

    @property
    def identity(self):
        return {"contract": "4thgraph.poker", "version": self.version, "manifest_sha256": self.manifest_sha256}

    def initial_state(self, hand_id: bytes) -> bytes:
        _checked(len(hand_id) == 32, Rejection.INVALID_STATE, "invalid hand ID")
        return _opening_state(self._wasm, hand_id)

    def require_paired_windows(self) -> None:
        _require_paired_windows(self._wasm)

    def bind(self, table: Table) -> "PokerV1":
        """Give an authenticated table its own instance of this pinned package."""
        return PokerV1(self, table)

    def _instantiate(self, seats):
        _checked(seats == self._seats, Rejection.INVALID_STATE, "table seat count does not match the Poker package loader")
        return _Wasm(self._package, seats, strict=True, manifest_sha256=self.manifest_sha256)


class PokerV1:
    """The application supplies an authenticated table and one local observation per call."""

    def __init__(self, package: Path | PokerContractV1, table: Table):
        self.table = table
        self.seats = len(table.keys)
        self.stake = self.seats * _SEAT_STAKE
        self._slots = board_slots(self.seats)
        groups = ((table.keys, self.seats, 33), (table.cards, 52, 33), (table.payees, self.seats, 25))
        _checked(2 <= self.seats <= SEATS and len(set(table.keys)) == self.seats
                 and all(len(value) == 32 for value in (table.hand_id, table.deck, table.terms))
                 and all(len(group) == count and all(len(item) == size for item in group)
                         for group, count, size in groups)
                 and len(set(table.cards)) == 52
                 and tuple(item.slot for item in table.board) == sum(self._slots, ())
                 and all(item.recipient is None for item in table.board)
                 and len({item.slot for item in (*table.board, *table.holes)}) == 5 + 2 * self.seats
                 and tuple(item.recipient for item in table.holes) == tuple(i // 2 for i in range(2 * self.seats))
                 and all(0 <= item.slot < 52 and len(item.ciphertext) == 66 for item in (*table.board, *table.holes))
                 and tuple(map(len, (table.turn_proofs, table.river_proofs, table.showdown_proofs))) == (2, 2, 4 * self.seats),
                 Rejection.INVALID_STATE, "invalid active table profile")
        _checked(table.flop_repetitions in (128, 256), Rejection.INVALID_STATE, "invalid proof repetition count")
        self._wasm = package._instantiate(self.seats) if isinstance(package, PokerContractV1) else _Wasm(package, self.seats)
        if table.flop_repetitions == 128:
            _require_paired_windows(self._wasm)

    @property
    def version(self):
        return VERSION

    def _state(self, output):
        script = output.script
        _checked(output.value == self.stake and len(script) >= 2 and script[0] == 76
                 and script[1] in (100, 139, 140, 141) and len(script) > 2 + script[1],
                 Rejection.INVALID_STATE, "unsupported game output")
        state = script[2:2 + script[1]]
        _checked(state[:32] == self.table.hand_id and (len(state) == 100 or state[100:132] == self.table.deck),
                 Rejection.INVALID_STATE, "output belongs to another hand or deck")
        if len(state) == 100:
            sequence, phase, seat = state[32:35]
            street = 0
        else:
            sequence, street, phase, seat = state[132:136]
            _checked(street == len(state) - 138 and phase in (1, 2),
                     Rejection.INVALID_STATE, "unexpected postflop state")
        _checked(phase in (0, 1, 2) and seat < self.seats and all(card < 52 for card in state[136:]),
                 Rejection.INVALID_STATE, "invalid hand stage, seat or card")
        price, *wagers = unpack("<7Q", state[44:100])
        _checked(not any(wagers[self.seats:]), Rejection.INVALID_STATE, "inactive wager slot is nonzero")
        return HandState(self.table.hand_id, self.table.deck, sequence, Street(street), Phase(phase), seat, price,
                         tuple(wagers[:self.seats]), tuple(state[136:]))

    def observe(self, transaction: Transaction, outpoint: Outpoint) -> ObservedGame:
        """Decode the game output selected by the caller's chain verifier."""
        _checked(outpoint.vout == 0 and transaction.outputs and outpoint.txid == transaction.txid_wire(),
                 Rejection.STALE_OUTPOINT, "transaction does not contain the selected game outpoint")
        return ObservedGame(transaction, outpoint, self._state(transaction.outputs[0]))

    def _current(self, game, requested):
        _checked(game.outpoint == requested, Rejection.STALE_OUTPOINT, "request targets a different game outpoint")
        _checked(self.observe(game.transaction, requested) == game,
                 Rejection.INVALID_STATE, "typed state differs from the selected game output")
        script = game.transaction.outputs[0].script
        state = script[2:2 + script[1]]
        flags, bounds = self._wasm.actions(state)
        return script, state, flags, bounds

    def legal_actions(self, game: ObservedGame, requested: Outpoint) -> LegalActions:
        _, _, flags, bounds = self._current(game, requested)
        moves = tuple(move for bit, move in enumerate(Move) if flags & (1 << bit))
        return LegalActions(moves, game.state.seat if flags & 15 else None, bounds if flags & 2 else None,
                            self._slots[game.state.street + 1] if flags & 8 else ())

    def release_board(self, game: ObservedGame, requested: Outpoint, slot: int,
                      cache: LocalBoardCache) -> Share:
        """Release one cached public-board share owned by this local seat."""
        _, state, flags, _ = self._current(game, requested)
        _checked(flags & 8 and slot in self._slots[game.state.street + 1],
                 Rejection.EARLY_REVEAL, "that board slot is not open")
        _checked((cache.hand_id, cache.deck) == (self.table.hand_id, self.table.deck) and
                 0 <= cache.seat < self.seats and len(cache.proofs) == 5 and all(len(p) == _PROOF for p in cache.proofs),
                 Rejection.INVALID_MATERIAL, "local cache must contain five original proofs for this hand and deck")
        private = cache.hand_id + cache.deck + bytes([cache.seat])
        private += b"".join(proof.ljust(_WITNESS, b"\0") for proof in cache.proofs)
        point = _point(requested)
        request = bytes((slot, len(state))) + point + _point(game.outpoint) + self.table.deck
        packet = self._wasm.bytes("emit-cached-board-share", private + request + state.ljust(140, b"\0"),
                                  38 + _WITNESS, release=True)
        _checked(len(packet) == 38 + _WITNESS and packet[:38] == point + bytes((cache.seat, slot)),
                 Rejection.HOST_FAILURE, "WASM release disagrees with the observed street")
        return Share(self.table.hand_id, self.table.deck, requested, slot, cache.seat, packet[38:38 + _PROOF])

    def _open_cards(self, game, openings, shares, street):
        packets = {}
        slots = {opening.slot for opening in openings}
        for share in shares:
            _checked(share.outpoint == game.outpoint, Rejection.STALE_OUTPOINT, "share is from an old outpoint")
            key = share.slot, share.seat
            _checked(share.hand_id == self.table.hand_id and share.deck == self.table.deck and
                     share.slot in slots and 0 <= share.seat < self.seats and len(share.proof) == _PROOF
                     and key not in packets, Rejection.INVALID_MATERIAL, "wrong hand, slot or duplicate share")
            packets[key] = share.proof
        _checked(len(packets) == len(openings) * self.seats,
                 Rejection.INVALID_MATERIAL, "each card requires one proof from each seat")
        bundles = []
        bundle_size = self.seats * _WITNESS + 1
        for opening in openings:
            contexts = b"".join(_context(self.table, opening, seat, street) for seat in range(self.seats))
            proofs = b"".join(packets[opening.slot, seat] for seat in range(self.seats))
            request = opening.ciphertext + contexts.ljust(SEATS * 32, b"\0")
            request += b"".join(self.table.keys).ljust(SEATS * 33, b"\0")
            request += proofs.ljust(SEATS * _PROOF, b"\0") + b"".join(self.table.cards)
            result = self._wasm.bytes("poker-open", request, bundle_size)
            if not result:
                raise PokerError(Rejection.INVALID_MATERIAL, "decryption proof or opened card rejected")
            _checked(len(result) == bundle_size, Rejection.HOST_FAILURE, "invalid WASM opening length")
            bundles.append(OpenedCard(opening.slot, result[-1], result))
        return tuple(bundles)

    def _build(self, entry, request, capacity):
        raw = self._wasm.bytes(entry, request, capacity)
        _checked(raw, Rejection.INVALID_MATERIAL, f"WASM rejected inputs for {entry}")
        try:
            return Transaction.parse(raw)
        except ValueError as error:
            raise PokerError(Rejection.HOST_FAILURE, f"WASM returned invalid transaction for {entry}") from error

    @staticmethod
    def _signing(tx, index, prevout, role, seat=None, script_code=None):
        item = tx.inputs[index]
        preimage = preimage_all(tx, index, prevout.value, prevout.script if script_code is None else script_code)
        return SigningRequirement(index, Outpoint(item.txid, item.vout), role, seat, 0x41, preimage)

    def prepare_proofs(self, game: ObservedGame, requested: Outpoint, funding: Transaction) -> Candidate:
        """Build the independent proof-output funding spend for Turn, River or showdown."""
        _, _, flags, _ = self._current(game, requested)
        _checked(flags & 16 or (flags & 8 and game.state.street in (1, 2)),
                 Rejection.EARLY_REVEAL, "proof funding requires a closed betting round")
        _checked(bool(funding.outputs), Rejection.INVALID_MATERIAL, "funding parent has no output")
        table = self.table
        bodies = (table.turn_proofs, table.river_proofs, table.showdown_proofs)[game.state.street - 1]
        funding_point = Input(funding.txid_wire(), 0).outpoint()
        _checked(funding_point != _point(requested), Rejection.INVALID_MATERIAL, "proof funding must use a separate input")
        data = funding_point + _point(requested)
        data += b"".join(pack("<Q", len(body)) for body in bodies) + b"".join(bodies)
        entry = "prepare-showdown-proofs" if flags & 16 else "prepare-turn-proofs"
        tx = self._build(entry, data, len(data) + 2048)
        signing = self._signing(tx, 0, funding.outputs[0], "proof_funding")
        return Candidate(requested, tx.serialize(), (signing,), None, ())

    def build_candidate(self, game: ObservedGame, requested: Outpoint, action: Action,
                        fee: Transaction, *, shares: tuple[Share, ...] = (),
                        proof_parent: Transaction | None = None) -> Candidate:
        script, state, flags, bounds = self._current(game, requested)
        if action.move in (Move.REVEAL_BOARD, Move.SETTLE):
            _checked(flags & (8 if action.move == Move.REVEAL_BOARD else 16),
                     Rejection.EARLY_REVEAL, "reveal or settlement before the required round closes")
        _checked(isinstance(action.move, Move) and flags & (1 << tuple(Move).index(action.move)) and
                 action.seat == (None if action.move == Move.SETTLE else game.state.seat),
                 Rejection.ILLEGAL_ACTION, "move or seat is unavailable in the current state")
        if action.move == Move.RAISE_TO:
            _checked(type(action.total) is int and bounds[0] <= action.total <= bounds[1],
                     Rejection.ILLEGAL_ACTION, "raise is outside the legal range")
        else:
            _checked(action.total is None, Rejection.ILLEGAL_ACTION, "unexpected wager total")
        _checked(bool(fee.outputs), Rejection.INVALID_MATERIAL, "fee parent has no output")
        fee_point = Input(fee.txid_wire(), 0).outpoint()
        _checked(fee_point != _point(requested), Rejection.INVALID_MATERIAL, "fee must use a separate input")
        data = _point(requested) + fee_point
        openings = ()
        table = self.table
        street = game.state.street
        closing = flags & 32
        actor_code = script
        if action.move in (Move.RAISE_TO, Move.CALL):
            total = action.total if action.move == Move.RAISE_TO else game.state.price
            actor_code = script[103:]  # OP_CODESEPARATOR after the preflop state push.
            if action.move == Move.CALL and closing:
                data += state + pack("<QQ", len(table.flop_atom), len(table.flop_outputs))
                data += table.flop_atom + table.flop_outputs
                expanded = len(table.flop_outputs) + self.seats * 6 * table.flop_repetitions * len(table.flop_atom)
                entry = "close-rebet-paired" if table.flop_repetitions == 128 else "close-rebet"
                tx = self._build(entry, data, expanded + 256)
            else:
                data += pack("<Q", len(script)) + script
                tx = self._build("poker-wager", pack("<Q", total) + data, len(data) + 512)
        elif action.move == Move.CHECK:
            template = (table.river_wait if street == 2 else table.showdown_code) if closing and street > 1 else b""
            data += pack("<Q", len(script)) + script
            if street > 1:
                data += pack("<Q", len(template)) + template
            entry = ("check-rebet-flop", "check-turn", "check-river")[street - 1]
            tx = self._build(entry, data, len(data) + 512)
        else:
            tx, openings = self._build_opening(game, data, state, action.move, bool(flags & 64), shares, proof_parent)
        signing = (self._signing(tx, 1, fee.outputs[0], "fee"),)
        if action.seat is not None:
            signing = (self._signing(tx, 0, game.transaction.outputs[0], "acting_seat", action.seat, actor_code),
                       *signing)
        successor = None if action.move == Move.SETTLE else self._state(tx.outputs[0])
        return Candidate(requested, tx.serialize(), signing, successor, tx.outputs[:-1] if successor is None else (),
                         openings)

    def _build_opening(self, game, data, state, move, all_in, shares, proof_parent):
        table = self.table
        street = game.state.street + 1
        if move == Move.SETTLE:
            openings, bodies = table.holes, table.showdown_proofs
        else:
            slots = self._slots[street]
            openings = tuple(item for item in table.board if item.slot in slots)
            bodies = () if street == 1 else (table.turn_proofs if street == 2 else table.river_proofs)
        if bodies:
            # The caller supplies the actual proof parent. Bind its outputs to this exact game before signing.
            _checked(proof_parent is not None and len(proof_parent.outputs) == len(bodies),
                     Rejection.INVALID_MATERIAL, "missing proof parent outputs")
            prefix = b"\x24" + _point(game.outpoint)
            _checked(all(output == Output(1000, prefix + body)
                         for output, body in zip(proof_parent.outputs, bodies, strict=True)),
                     Rejection.INVALID_MATERIAL, "proof parent does not match current game or table")
            proof_txid = proof_parent.txid_wire()
            data += b"".join(Input(proof_txid, lane).outpoint() for lane in range(len(bodies)))
        opened = self._open_cards(game, openings, shares, street)
        bundles = tuple(item.script_bundle for item in opened)
        cards = bytes(item.card for item in opened)
        if move == Move.SETTLE:
            data += state + cards + b"".join(sha256(bundle).digest() for bundle in bundles) + b"".join(table.payees)
            return self._build("settle-live-showdown", data, 4096), opened
        if street == 1:
            data += b"".join(Input(game.outpoint.txid, lane).outpoint() for lane in range(1, 7))
            code = table.flop_code
            data = b"\x08" + data + state + table.deck + cards + b"".join(bundles)
            entry = "reveal-rebet-flop"
        else:
            code = (table.river_wait if all_in else table.turn_betting) if street == 2 else (
                table.showdown_code if all_in else table.river_betting)
            data += state + bundles[0]
            entry = "reveal-turn" if street == 2 else "reveal-final-river"
        return self._build(entry, data + pack("<Q", len(code)) + code, len(code) + 2048), opened

    def verify_completed(self, game: ObservedGame, candidate: Candidate, completed: bytes, *,
                         parents: tuple[tuple[Transaction, int], ...], spend_height: int,
                         activation_height: int) -> VerifiedSpend:
        """Compare with a locally built candidate and verify every actual input."""
        self._current(game, candidate.game)
        try:
            tx = Transaction.parse(completed)
        except ValueError as error:
            raise PokerError(Rejection.CANDIDATE_MISMATCH, "malformed completed transaction") from error
        clean = replace(tx, inputs=tuple(replace(item, script=b"") for item in tx.inputs))
        _checked(clean.serialize() == candidate.unsigned, Rejection.CANDIDATE_MISMATCH,
                 "completed transaction differs from the unsigned candidate")
        txid = tx.txid_wire()
        by_hash = {parent.txid_wire(): height for parent, height in parents}
        _checked(all(item.txid in by_hash for item in tx.inputs), Rejection.HOST_FAILURE,
                 "missing actual parent or creation height")
        receipt = validate_spend({"schema": REQUEST_SCHEMA, "transaction_hex": completed.hex(),
                                  "parents": [parent.serialize().hex() for parent, _ in parents],
                                  "utxo_heights": [by_hash[item.txid] for item in tx.inputs],
                                  "spend_height": spend_height, "activation_height": activation_height})
        if receipt["status"] != "accepted":
            code = Rejection.SCRIPT_REJECTED if receipt["status"] == "rejected" else Rejection.HOST_FAILURE
            raise PokerError(code, receipt["diagnostic"])
        return VerifiedSpend(txid, Outpoint(txid, 0) if candidate.successor else None, candidate.payouts, receipt)
