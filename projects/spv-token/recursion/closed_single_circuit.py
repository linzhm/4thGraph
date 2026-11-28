"""Standard Circom and Python/Metal witness for the closed one-token layout."""

from hashlib import sha256
from pathlib import Path
from struct import unpack

from covenant_backtrace import ISSUANCE_AMOUNTS, TOKEN_SATS
from parent_prefix import INITIAL, sha256_continue
import prepared_closed_single as baseline
from route_d_batch import OWNER_OFFSET, POLICY_OFFSET, QUANTITY_OFFSET, TOKEN_SIZE, token_output
from shared.transaction import amount, compact, hash256
from split_witness import WireAssignments, sha_traces, sha_wires
from statement import public_inputs


PAYLOAD_BYTES = 181
MODE = 108
SCRIPT_FIELD = 8 + 3
MINT_OUTPUT_OFFSET = baseline.MINT_BYTES - 4 - TOKEN_SIZE - SCRIPT_FIELD


def source(profile=baseline, *, pinned_public_inputs=0):
    MINT_BYTES, SUFFIX_BYTES = profile.MINT_BYTES, profile.SUFFIX_BYTES
    DOMAIN, OUTPUT_OFFSET, HOLDER_BYTES = profile.DOMAIN, profile.OUTPUT_OFFSET, profile.HOLDER_BYTES
    shared = profile is not baseline
    COMPANION_BYTES = 0 if shared else profile.COMPANION_BYTES
    COMPANION_LOCK_BYTES = 0 if shared else profile.COMPANION_LOCK_BYTES
    COMPANION_FIELD_OFFSET = COMPANION_BYTES - COMPANION_LOCK_BYTES - 7
    include = Path(__file__).resolve().parents[1] / "circuits/sha256_continuation.circom"
    rules = []
    pins = [f"pin{i}" for i in range(pinned_public_inputs)]
    pin_checks = "".join(f"    signal input {pin};\n    {pin} === 0;\n" for pin in pins)
    public = ", ".join(("digestHigh", "digestLow", *pins))

    def require(name, offset, data, gate=""):
        for pos, value in enumerate(data, offset):
            expression = f"{name}[{pos}]"
            rules.append(f"    {gate} * ({expression} - {value}) === 0;" if gate
                         else f"    {expression} === {value};")

    require("payload", 97 if shared else 96, bytes(3 if shared else 4))
    require("payload", MODE + 1, bytes(72), "isMint")
    require("payload", PAYLOAD_BYTES - 4, bytes(4), "mode")
    require("mint", 4, b"\x01", "isMint")
    require("mint", 37, bytes(4) + b"\x48", "isMint")  # Genesis vout zero and one 72-byte scriptSig.
    require("mint", MINT_OUTPUT_OFFSET - 1, b"\x01", "isMint")
    require("suffix", 0, b"\x75", "mode")  # Consume the exact padding pushed before the checkpoint.
    if shared:
        rules.append("    payload[96] === mode;")
        require("suffix", profile.VERIFIER_OFFSET + 32, bytes(4) + compact(profile.REMAINDER), "mode")
        require("suffix", profile.HOLDER_OFFSET + 36, compact(HOLDER_BYTES), "mode")
        require("suffix", OUTPUT_OFFSET, b"\x02" + profile.RECEIPT_PREFIX, "mode")
        companion_input = ""
        companion_components = ""
        companion_relation = ""
    else:
        require("suffix", 1 + profile.REMAINDER + 4 + 36, compact(HOLDER_BYTES), "mode")
        require("suffix", OUTPUT_OFFSET, b"\x01", "mode")
        require("companion", 4, b"\x01", "mode")
        require("companion", 41, b"\x48", "mode")
        require("companion", COMPANION_FIELD_OFFSET - 9, b"\x01", "mode")
        require("companion", COMPANION_FIELD_OFFSET, compact(COMPANION_LOCK_BYTES), "mode")
        companion_input = f"    signal input companion[{COMPANION_BYTES}];\n"
        companion_components = f"""    component funding = Hash256Bytes({COMPANION_BYTES});
    funding.data <== companion;
    component lock = Sha256Bytes({COMPANION_LOCK_BYTES+3});
    for (var i = 0; i < {COMPANION_LOCK_BYTES+3}; i++) lock.data[i] <== companion[{COMPANION_FIELD_OFFSET}+i];
"""
        companion_relation = f"""        mode * (funding.digest[i] - payload[{MODE+37}+i]) === 0;
        mode * (lock.digest[i] - payload[32+i]) === 0;
"""

    template = token_output(bytes(32), 1, b"\x02" + bytes(32)).script
    variable = (set(range(QUANTITY_OFFSET, QUANTITY_OFFSET + 8)) | set(range(POLICY_OFFSET, POLICY_OFFSET + 32))
                | set(range(OWNER_OFFSET, OWNER_OFFSET + 33)))
    require("chosen", 0, amount(TOKEN_SATS) + compact(TOKEN_SIZE))
    for pos, value in enumerate(template, SCRIPT_FIELD):
        if pos - SCRIPT_FIELD not in variable:
            rules.append(f"    chosen[{pos}] === {value};")
    assertions = "\n".join(rules)
    domain = ",".join(map(str, DOMAIN))
    transfer_output = OUTPUT_OFFSET + 1 + (profile.RECEIPT_SIZE if shared else 0)
    return f'''pragma circom 2.2.3;
include "{include}";
template ClosedSingle() {{
    signal input payload[{PAYLOAD_BYTES}];
    signal input mint[{MINT_BYTES}];
    signal input suffix[{SUFFIX_BYTES}];
{companion_input}    signal input digestHigh;
    signal input digestLow;
{pin_checks}    var domain[{len(DOMAIN)}] = [{domain}];
    component claim = StatementDigest(domain, {len(DOMAIN)}, {PAYLOAD_BYTES});
    claim.payload <== payload;
    claim.digestHigh <== digestHigh;
    claim.digestLow <== digestLow;
    signal mode <== payload[{MODE}];
    mode * (1-mode) === 0;
    signal isMint <== 1-mode;
    var processed = 0;
    for (var i = 0; i < 4; i++) processed += payload[{MODE+33}+i] * (1 << (8*i));
    component checkpointBlocks = Unsigned(26);
    checkpointBlocks.value <== processed / 64;
    component minted = Hash256Bytes({MINT_BYTES});
    minted.data <== mint;
    component tail = Sha256Continuation({SUFFIX_BYTES});
    tail.data <== suffix;
    tail.processed <== processed;
    for (var i = 0; i < 32; i++) tail.midstate[i] <== payload[{MODE+1}+i];
    component second = Sha256Bytes(32);
    second.data <== tail.digest;
{companion_components}    for (var i = 0; i < 32; i++) {{
        payload[64+i] - minted.digest[i] === mode * (second.digest[i] - minted.digest[i]);
        isMint * (mint[5+i] - payload[i]) === 0;
{companion_relation}    }}
    signal chosen[{SCRIPT_FIELD+TOKEN_SIZE}];
    for (var i = 0; i < {SCRIPT_FIELD+TOKEN_SIZE}; i++) chosen[i] <== mint[{MINT_OUTPUT_OFFSET}+i]
        + mode * (suffix[{transfer_output}+i] - mint[{MINT_OUTPUT_OFFSET}+i]);
    for (var i = 0; i < 32; i++) chosen[{SCRIPT_FIELD+POLICY_OFFSET}+i] === payload[32+i];
    for (var i = 0; i < 8; i++) chosen[{SCRIPT_FIELD+QUANTITY_OFFSET}+i] === payload[100+i];
    var quantity = 0;
    for (var i = 0; i < 8; i++) quantity += payload[100+i] * (1 << (8*i));
    signal inverse <-- quantity == 0 ? 0 : 1 / quantity;
    quantity * inverse === 1;
    isMint * (quantity - {ISSUANCE_AMOUNTS[0]}) === 0;
    (chosen[{SCRIPT_FIELD+OWNER_OFFSET}]-2)*(chosen[{SCRIPT_FIELD+OWNER_OFFSET}]-3) === 0;
{assertions}
}}
component main {{public [{public}]}} = ClosedSingle();
'''


def witness(layout, statement, private, profile=baseline, *, scalar_modulus=None, pinned_public_inputs=0):
    from field import R

    MINT_BYTES, SUFFIX_BYTES = profile.MINT_BYTES, profile.SUFFIX_BYTES
    DOMAIN, OUTPUT_OFFSET = profile.DOMAIN, profile.OUTPUT_OFFSET
    shared = profile is not baseline
    COMPANION_BYTES = 0 if shared else profile.COMPANION_BYTES
    payload = statement[len(DOMAIN):]
    if not statement.startswith(DOMAIN) or len(payload) != PAYLOAD_BYTES or payload[MODE] not in (0, 1):
        raise ValueError("invalid single-token opening statement")
    mode = payload[MODE]
    if len(private) != (SUFFIX_BYTES if mode else MINT_BYTES) + COMPANION_BYTES:
        raise ValueError("invalid single-token private opening")
    mint = bytes(MINT_BYTES) if mode else private[:MINT_BYTES]
    suffix = private[:SUFFIX_BYTES] if mode else bytes(SUFFIX_BYTES)
    processed = int.from_bytes(payload[MODE+33:MODE+37], "little")
    state = payload[MODE+1:MODE+33]
    first = sha256_continue(state, processed, suffix)
    fields = WireAssignments(layout)
    hi, lo = public_inputs(statement)
    fields.put("main.digestHigh", hi)
    fields.put("main.digestLow", lo)
    for i in range(pinned_public_inputs):
        fields.put(f"main.pin{i}", 0)
    fields.put("main.mode", mode)
    fields.put("main.isMint", 1-mode)
    fields.put("main.inverse", pow(int.from_bytes(payload[100:108], "little"), -1, scalar_modulus or R))
    fields.vector("main.payload", payload)
    fields.vector("main.mint", mint)
    fields.vector("main.suffix", suffix)
    fields.put("main.checkpointBlocks.value", processed // 64)
    fields.bits("main.checkpointBlocks.bits", processed // 64, 26)
    fields.put("main.tail.processed", processed)
    fields.vector("main.tail.midstate", state)
    fields.put("main.tail.total.value", 8 * (processed + SUFFIX_BYTES))
    fields.bits("main.tail.total.bits", 8 * (processed + SUFFIX_BYTES), 35)
    transfer_output = OUTPUT_OFFSET + 1 + (profile.RECEIPT_SIZE if shared else 0)
    fields.vector("main.chosen", (suffix[transfer_output:-4] if mode else mint[MINT_OUTPUT_OFFSET:-4]))
    for i, value in enumerate(suffix):
        fields.put(f"main.tail.byteValue[{i}].value", value)
        fields.bits(f"main.tail.byteValue[{i}].bits", value, 8)
    hashes = [("main.claim.digest", statement), ("main.minted", mint)]
    if not shared:
        companion = private[-COMPANION_BYTES:]
        fields.vector("main.companion", companion)
        hashes.append(("main.funding", companion))
    messages = [data for _, raw in hashes for data in (raw, sha256(raw).digest())]
    tail_index = len(messages)
    trailing = [("tail", suffix), ("second", first)]
    if not shared:
        companion_field = COMPANION_BYTES - profile.COMPANION_LOCK_BYTES - 7
        trailing.append(("lock", companion[companion_field:-4]))
    messages.extend(data for _, data in trailing)
    states = [(INITIAL, 0)] * len(messages)
    states[tail_index] = (unpack(">8I", state), processed)
    traces = sha_traces(layout.device, layout.sha_pipeline, messages, checkpoints=states)
    for i, (label, raw) in enumerate(hashes):
        fields.vector(label + ".data", raw)
        fields.vector(label + ".digest", hash256(raw))
        sha_wires(fields, label + ".first", raw, traces[2*i])
        sha_wires(fields, label + ".second", messages[2*i+1], traces[2*i+1])
    for (name, data), trace in zip(trailing, traces[tail_index:], strict=True):
        sha_wires(fields, "main." + name, data, trace, expected_digest=first if name == "tail" else None)
    return fields.finish()
