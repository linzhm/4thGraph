"""Compile the historical direct-pay, fixed-gate experiment with 4thGraph.

This module builds source bytes only. It is not an auction or wallet API and
does not enforce a minimum public window relative to an actual confirmation.
"""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from struct import pack

from ._origin import load_fourthgraph

builder = load_fourthgraph("fourthgraph.compiler.script.builder")
SOURCE = Path(__file__).resolve().parents[2] / "forth" / "direct-fixed-experiment"
MAX_MONEY = 21_000_000 * 100_000_000
RESERVE = 22_000
MAX_QUOTE = MAX_MONEY - RESERVE
MAX_ROWS = 545
WINDOW_DOMAIN = 1_008
TERM_FIXTURE = 20
FREE_STATE = b"\x02" + bytes(96)
SETTLEMENT_SEQUENCE = 0xFFFFFFFE
GENERATOR = bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
EMPTY_ROOT = bytes.fromhex("2bb46da656b68273a091a7e54743280d92ddd31e268479022a136689f816832d") + bytes(8)


def quote_capacity(floor):
    if type(floor) is not int or not 0 < floor <= MAX_QUOTE:
        raise ValueError("opening quote must fit the direct policy's money range")
    count, quote = 0, floor
    while quote <= MAX_QUOTE:
        count += 1
        quote += (quote + 15) // 16
    return count


@dataclass(frozen=True)
class DirectFixedSource:
    domain: bytes
    lease_code: bytes
    auction_code: bytes
    prefix_payees: tuple[bytes, ...]
    price_floor: int
    max_rows: int


def compile_source(chain_id, prefix_payees, *, price_floor=67_200):
    """Build a public fixed-gate experiment for one explicit fixture profile.

    The 20-block lease is a test fixture. The fixed gate is an absolute
    transaction height, not a delay from opening or latest bid confirmation.
    """
    return _compile_source(chain_id, prefix_payees, price_floor, b"")


def _compile_source(chain_id, prefix_payees, price_floor, settle_gate):
    if type(chain_id) is not bytes or len(chain_id) != 32:
        raise ValueError("expected a 32-byte chain ID")
    if type(prefix_payees) not in (list, tuple) or len(prefix_payees) != 6:
        raise ValueError("expected six ordered fixture payees")
    if any(type(p) is not bytes or len(p) != 20 or not any(p) for p in prefix_payees):
        raise ValueError("expected nonzero 20-byte payee hashes")
    rows = quote_capacity(price_floor)
    domain = sha256(b"YNS/mobile-direct-fixed-delivery/v1\0" + chain_id + GENERATOR
                    + pack("<IQII", WINDOW_DOMAIN, price_floor, TERM_FIXTURE, 0)
                    + b"".join(prefix_payees)).digest()
    bindings = {
        "exit-free-state": FREE_STATE, "exit-domain": domain,
        "exit-price-floor": pack("<Q", price_floor), "credential-amount": pack("<Q", RESERVE),
        "payout-hash": prefix_payees[0], "close-height": bytes(4), "expiry-height": bytes(4),
        "lease-amount": bytes(8), "paid-transfer-height-slot": pack("<I", 6),
        "rolling-attester-public": GENERATOR, "weighted-empty-root": EMPTY_ROOT,
        "weighted-prefix-payees": b"".join(prefix_payees), "weighted-reward-suffix-hash": bytes(32),
        "direct-prepaid-term": pack("<I", TERM_FIXTURE), "direct-prepaid-grace": pack("<I", 0),
    }
    constants = {
        "direct-max-quote": MAX_QUOTE, "direct-max-total-weight": 17 * MAX_QUOTE,
        "direct-max-table-bytes": rows * 28,
    }
    for chunk, start in enumerate(range(0, MAX_ROWS, 256)):
        constants[f"direct-reward-steps-{chunk}"] = min(256, max(0, rows - start))
    vocabulary = {name: builder.build_word("", "cell", lambda value=value: value)
                  for name, value in constants.items()}
    lease = builder.ScriptBuilder.from_file(SOURCE / "direct_split_credit_lease.fth",
                                           bindings=bindings, vocabulary=vocabulary)
    lease_code = lease.emit("direct-split-credit-lease", b"")
    vocabulary["direct-split-lease-code"] = builder.build_word("", "bytes", lambda: lease_code)
    filename, entry = "direct_fixed_delivery.fth", "direct-fixed-delivery"
    if settle_gate:
        filename, entry = SOURCE.parent / "gated-v8.fth", "gated-v8"
        vocabulary["settle-gate"] = builder.build_word("", "script", lambda: settle_gate)
    auction = builder.ScriptBuilder.from_file(
        SOURCE / filename,
        bindings=bindings | {"fixed-delivery-sequence": pack("<I", SETTLEMENT_SEQUENCE)},
        vocabulary=vocabulary,
    )
    return DirectFixedSource(domain, lease_code, auction.emit(entry, b""),
                             tuple(prefix_payees), price_floor, rows)
