"""Generate a circuit context from the unchanged deterministic Demo-70 replay."""

from hashlib import sha256
import json
from pathlib import Path

from lifecycle_profile import accounting, digest, require, selected_opening
from fourthgraph.bsv.transaction import Outpoint, Transaction

PROFILE = Path(__file__).resolve().parents[1] / "acceptance/lifecycle-profile.json"
FIELDS = ("policy_hash_hi128", "policy_hash_lo128", "receipt_hash_hi128", "receipt_hash_lo128")


def read(path):
    return json.loads(path.read_bytes())


def limbs(digest_bytes):
    return [int.from_bytes(digest_bytes[i:i + 16], "big") for i in (0, 16)]


def public_signals(policy_hash, domain, transaction, vout):
    require(type(vout) is int and 0 <= vout < len(transaction.outputs), "selected output is absent")
    opening = selected_opening(transaction, vout)
    return [str(value) for value in (*limbs(bytes.fromhex(policy_hash)), *limbs(sha256(domain + opening).digest()))]


def build_context(replay):
    profile = read(PROFILE)
    policy, coins = profile["policy"], profile["coins"]
    policy_hash = digest(policy)
    proof = policy["proof"]
    require(tuple(proof["public_inputs"]) == FIELDS and policy["deployment"] == "synthetic-offline",
            "expected the frozen Demo-70 offline receipt format")
    domain = proof["receipt_hash_domain"].encode() + bytes.fromhex(proof["receipt_hash_domain_terminator"])
    execution = read(replay / "demo-profile.json")
    require(execution["policy_sha256"] == policy_hash and execution["node"] == "not_run",
            "expected an offline Demo-70 acceptance replay")
    require(execution["stage_order"] == [step["id"] for step in profile["steps"]],
            "replay order differs from the deterministic profile")
    rows = []

    def select(step, receipt, available):
        name = step["id"]
        request = read(replay / f"demo-{name}.input.json")
        script = read(replay / f"demo-{name}.json")
        tx = Transaction.parse(bytes.fromhex(request["transaction_hex"]))
        actual_vin = [Outpoint(txin.txid, txin.vout).text() for txin in tx.inputs]
        parents = [available[role] for role in step["vin"]]
        require(script["status"] == "accepted" and script["txid"] == receipt["txid"] == tx.txid(),
                f"{name}: missing offline Script verdict for the actual transaction")
        require(actual_vin == [point for point, _ in parents]
                and set(request["parents"]) == {wire for _, wire in parents},
                f"{name}: exact replay parent mismatch")
        require(len(tx.outputs) == len(step["vout"]) == len(receipt["vout"]),
                f"{name}: output cardinality mismatch")
        amounts = accounting(policy, coins, step)
        is_genesis, is_mint = step["action"] == "genesis", step["action"] == "mint"
        if is_genesis:
            flow = [0, 0, 0, 0, *policy["issuance_rights"], 1, 0]
        else:
            flow = [amounts["input_a"] + amounts["input_b"], amounts["minted"],
                    amounts["output_a"] + amounts["output_b"], amounts["burned"], 0, 0, 0, int(is_mint)]

        for vout, (role, recorded, output) in enumerate(zip(step["vout"], receipt["vout"], tx.outputs, strict=True)):
            point = Outpoint(tx.txid_wire(), vout).text()
            require(recorded["role"] == role and recorded["outpoint"] == point
                    and recorded["locking_script_hex"] == output.script.hex()
                    and recorded["satoshis"] == output.value == coins[role]["satoshis"],
                    f"{name}: selected output differs from replay")
            public = public_signals(policy_hash, domain, tx, vout)
            if coins[role]["kind"] == "token":
                require(public == recorded["receipt_public_inputs"],
                        f"{name}: four limbs disagree with the frozen receipt")
            opening = selected_opening(tx, vout)
            rows.append({"stage": name, "action": step["action"], "role": role, "kind": coins[role]["kind"],
                         "outpoint": point, "vout": vout, "flow": flow, "opening_hex": opening.hex(),
                         "payload_hex": (domain + opening).hex(), "public_signals": public})
        for role in step["vin"]:
            del available[role]
        for i, role in enumerate(step["vout"]):
            if coins[role]["kind"] != "burn-receipt":
                available[role] = (Outpoint(tx.txid_wire(), i).text(), tx.serialize().hex())

    genesis_request = read(replay / "demo-genesis.input.json")
    bootstrap_hex, = genesis_request["parents"]
    bootstrap = Transaction.parse(bytes.fromhex(bootstrap_hex))
    require(bootstrap.txid() == execution["bootstrap_txid"], "bootstrap transaction mismatch")
    available = {role: (Outpoint(bootstrap.txid_wire(), slot).text(), bootstrap_hex)
                 for slot, role in enumerate(profile["bootstrap_vout"])}
    for step in profile["steps"]:
        select(step, execution["main"][step["id"]], available)
        if step["id"] == profile["alternate"]["after"]:
            select(profile["alternate"]["step"], execution["alternate"], available.copy())
    require({role: coins[role]["units"] for role in available} == execution["remaining"]
            and sum(execution["remaining"].values()) == 31, "unexpected terminal supply")
    return {"policy_sha256": policy_hash, "receipt_domain_hex": domain.hex(), "public_fields": FIELDS,
            "profile_sha256": sha256(PROFILE.read_bytes()).hexdigest(), "rows": rows}


def write_include(context, path):
    rows = context["rows"]
    payloads = [list(bytes.fromhex(row["payload_hex"])) for row in rows]
    functions = {
        "receiptCount": len(rows),
        "receiptWidth": len(payloads[0]),
        "receiptPayloads": payloads,
        "lifecycleAmounts": [row["flow"] for row in rows],
        "policyLimbs": limbs(bytes.fromhex(context["policy_sha256"])),
    }
    lines = ["pragma circom 2.2.3;", "// Generated from the pinned Demo-70 offline replay."]
    for name, value in functions.items():
        lines.append(f"function {name}() {{ return {json.dumps(value, separators=(',', ':'))}; }}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
