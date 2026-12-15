"""Compile the historical direct-pay, fixed-gate experiment with 4thGraph.

This module builds source bytes only. It is not an auction or wallet API and
does not enforce a minimum public window relative to an actual confirmation.
"""

from dataclasses import dataclass
import json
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
    term_blocks: int = TERM_FIXTURE
    grace_blocks: int = 0
    bid_blocks: int = 3
    deploy_digest: bytes = b""
    renewal_credits: int = 10  # historical fixture
    variable_open: bool = False
    transfer_occupancy: int = 0
    locked_share: bytes = b""
    inherit_buyout: bool = False
    prefix_locks: tuple[bytes, ...] = ()


def load_deploy(path):
    def unique(items):
        if len(dict(items)) != len(items):
            raise ValueError("duplicate deploy parameter")
        return dict(items)

    data = json.loads(Path(path).read_bytes(), object_pairs_hook=unique)
    return validate_deploy(data)


def validate_deploy(data):
    fixed = {"term_blocks": 52_500, "deploy_version": 1, "raise_denominator": 16, "secondary_platform_bps": 0,
             "occupancy_weights": "equal-root-and-eligible-prefixes"}
    if type(data) is dict and data.get("deploy_version") == 2:
        fixed.update(deploy_version=2, offline_free_min=5)
    elif type(data) is dict and type(data.get("deploy_version")) is int and data["deploy_version"] in (3, 4, 5, 6, 7, 8, 9, 10):
        fixed.update(deploy_version=data["deploy_version"], auction_min_chars=5, reserve_sats=0, first_term_occupancy_sats=0)
    elif type(data) is dict and "test_only" in data:
        fixed.update(test_only=True, term_blocks=12)
    limits = {"grace_blocks": (0, 100_000_000),
              "bid_blocks": (1, 100_000_000), "occupancy_sats": (1, MAX_MONEY),
              "price_floor": (1, MAX_QUOTE)}
    if fixed["deploy_version"] in (3, 4, 5, 6, 7, 8, 9, 10):
        # No seller reserve. OPEN is itself the first positive integer offer.
        limits.update(price_floor=(1, 1), occupancy_sats=(2000, 2000), bid_blocks=(3, 3))
    if type(data) is not dict or set(data) != set(fixed) | set(limits) | {"chain_id", "prefix_payees"}:
        raise ValueError("missing or unknown deploy parameter")
    for key, value in fixed.items():
        if type(data[key]) is not type(value) or data[key] != value:
            raise ValueError(f"unsupported {key}")
    for key, (low, high) in limits.items():
        if type(data[key]) is not int or not low <= data[key] <= high:
            raise ValueError(f"invalid {key}")
    price = data["price_floor"]
    if quote_capacity(price) > MAX_ROWS or price + (price + 15) // 16 + 5000 > MAX_QUOTE:
        raise ValueError("price_floor exceeds fixture row or funded raise capacity")
    if data["chain_id"] != "0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206":
        raise ValueError("offline fixture requires regtest")
    keys = data["prefix_payees"]
    if (type(keys) is not list or len(keys) != 6 or any(
            type(k) is not str or len(k) != 40 or bytes.fromhex(k).hex() != k or int(k, 16) == 0 for k in keys)):
        raise ValueError("invalid fixture payees")
    return data


def compile_profile(profile, *, terminal=None, batch=False, share_target=b"money."):
    options = {}
    if "deploy_version" in profile:
        validate_deploy(profile)
        encoded = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
        options = dict(raises=profile["deploy_version"] == 9,
                       transfer_occupancy=profile["occupancy_sats"] if profile["deploy_version"] in (8, 9, 10) else 0,
                       variable_open=profile["deploy_version"] in (4, 5, 6, 7, 8, 9, 10), mixed=profile["deploy_version"] == 6, market=profile["deploy_version"] == 7, buyout=profile["deploy_version"] == 5,
                       five=profile["deploy_version"] == 2, term_blocks=profile["term_blocks"], grace_blocks=profile["grace_blocks"],
                       bid_blocks=profile["bid_blocks"], deploy_digest=sha256(encoded).digest())
    if profile.get("deploy_version") == 10:
        if terminal not in (None, b"money.", b"moneygod."):
            raise ValueError("unsupported named fixture")
        if share_target != b"money." and not (batch and share_target == b"moneygod."):
            raise ValueError("unsupported share target")
        options["share_target"] = share_target
        options["batch"] = batch
        options["terminal"] = terminal or b"money."

    elif terminal is not None or batch:
        raise ValueError("named terminal requires v10")
    args = bytes.fromhex(profile["chain_id"]), tuple(map(bytes.fromhex, profile["prefix_payees"]))
    options["price_floor"] = profile["price_floor"]
    if terminal == b"moneygod.":
        options["beneficiary"] = compile_source(*args, **(options | {"terminal": share_target})).lease_code
    return compile_source(*args, **options)


def compile_source(chain_id, prefix_payees, *, price_floor=67_200, term_blocks=TERM_FIXTURE,
                   grace_blocks=0, bid_blocks=3, deploy_digest=b"", five=False, variable_open=False, buyout=False, mixed=False, market=False, transfer_occupancy=0, raises=False, terminal=None, beneficiary=None, batch=False, share_target=b"money."):
    """Build a public fixed-gate experiment for one explicit fixture profile.

    The 20-block lease is a test fixture. The fixed gate is an absolute
    transaction height, not a delay from opening or latest bid confirmation.
    """
    if type(chain_id) is not bytes or len(chain_id) != 32:
        raise ValueError("expected a 32-byte chain ID")
    if type(prefix_payees) not in (list, tuple) or len(prefix_payees) != 6:
        raise ValueError("expected six ordered fixture payees")
    if any(type(p) is not bytes or len(p) != 20 or not any(p) for p in prefix_payees):
        raise ValueError("expected nonzero 20-byte payee hashes")
    rows = quote_capacity(price_floor)
    domain = sha256(b"YNS/mobile-direct-fixed-delivery/v1\0" + chain_id + GENERATOR
                    + pack("<IQII", WINDOW_DOMAIN, price_floor, term_blocks, grace_blocks)
                    + b"".join(prefix_payees) + deploy_digest).digest()
    if batch:
        domain = sha256(b"isolated-two-share-v11" + domain).digest()
    bindings = {
        "exit-free-state": FREE_STATE, "exit-domain": domain,
        "exit-price-floor": pack("<Q", price_floor), "credential-amount": pack("<Q", RESERVE),
        "payout-hash": prefix_payees[0], "close-height": bytes(4), "expiry-height": bytes(4),
        "lease-amount": bytes(8), "paid-transfer-height-slot": pack("<I", 6),
        "rolling-attester-public": GENERATOR, "weighted-empty-root": EMPTY_ROOT,
        "weighted-prefix-payees": b"".join(prefix_payees), "weighted-reward-suffix-hash": bytes(32),
        "direct-prepaid-term": pack("<I", term_blocks), "direct-prepaid-grace": pack("<I", grace_blocks),
    }
    renewal = term_blocks if deploy_digest else 10
    constants = {
        "direct-renewal-credits": renewal,
        "direct-max-quote": MAX_QUOTE, "direct-max-total-weight": 17 * MAX_QUOTE,
        "direct-max-table-bytes": rows * 28,
    }
    for chunk, start in enumerate(range(0, MAX_ROWS, 256)):
        constants[f"direct-reward-steps-{chunk}"] = min(256, max(0, rows - start))
    vocabulary = {name: builder.build_word("", "cell", lambda value=value: value)
                  for name, value in constants.items()}
    lease_source, lease_word = SOURCE / "direct_split_credit_lease.fth", "direct-split-credit-lease"
    if buyout:
        lease_source, lease_word = SOURCE.parent / "buyout-five-v5.fth", "lease-buyout-v5"
    if mixed:
        lease_source, lease_word = SOURCE.parent / "mixed-six.fth", "lease-mixed-v6"
    if market:
        lease_source, lease_word = SOURCE.parent / "market-seven.fth", "lease-market-v7"
    if transfer_occupancy:
        if transfer_occupancy != 2000 or renewal != 52500:
            raise ValueError("unsupported v8 occupancy or term")
        lease_source, lease_word = SOURCE.parent / "transfer-eight.fth", "lease-transfer-v8"
    if raises:
        lease_source, lease_word = SOURCE.parent / "raises-nine.fth", "lease-raises-v9"
    if terminal:
        lease_source, lease_word = SOURCE.parent / ("batch-eleven.fth" if batch else "named-ten.fth"), "named-lease"
        vocabulary["terminal-id"] = builder.build_word("", "bytes", lambda: domain + terminal)
    lease = builder.ScriptBuilder.from_file(lease_source,
                                           bindings=bindings, vocabulary=vocabulary)
    lease_code = lease.emit(lease_word, b"")
    vocabulary["direct-split-lease-code"] = builder.build_word("", "bytes", lambda: lease_code)
    source, word = SOURCE / "direct_fixed_delivery.fth", "direct-fixed-delivery"
    if variable_open:
        if five or price_floor != 1:
            raise ValueError("variable opening requires auction-only minimum of one sat")
        source, word = SOURCE.parent / "auction-five-v4.fth", "auction-five-v4"
    elif five:
        source, word = SOURCE.parent / "free-five.fth", "free-five"
    locked_share = b""
    if beneficiary:
        tx = load_fourthgraph("fourthgraph.bsv.transaction")
        size = 143 + len(beneficiary)
        header = pack("<Q", RESERVE) + tx.compact(size-11) + b"\x4c\x81\x03"
        claim_words = vocabulary | {
            "terminal-id": builder.build_word("", "bytes", lambda: domain + share_target),
            "named-code-hash": builder.build_word("", "bytes", lambda: sha256(beneficiary).digest()),
            "named-output-size": builder.build_word("", "cell", lambda: size),
            "named-header": builder.build_word("", "bytes", lambda: header),
        }
        share = builder.ScriptBuilder.from_file(SOURCE.parent / ("batch-share-eleven.fth" if batch else "claim-ten.fth"),
                                               bindings=bindings, vocabulary=claim_words)
        locked_share = share.emit("batch-share" if batch else "claim-share", b"")
        vocabulary["locked-share"] = builder.build_word("", "bytes", lambda: tx.Output(100, locked_share).serialize())
        source, word = SOURCE.parent / "share-open-ten.fth", "share-auction"
    auction = builder.ScriptBuilder.from_file(
        source,
        bindings=bindings | {"fixed-delivery-sequence": pack("<I", SETTLEMENT_SEQUENCE)},
        vocabulary=vocabulary,
    )
    return DirectFixedSource(domain, lease_code, auction.emit(word, b""),
                             tuple(prefix_payees), price_floor, rows, term_blocks, grace_blocks, bid_blocks, deploy_digest, renewal, variable_open, transfer_occupancy, locked_share)
