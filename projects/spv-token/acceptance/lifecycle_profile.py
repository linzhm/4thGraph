"""Build the fixed demo graph with synthetic funds and test-only owner keys."""

from hashlib import sha256
import json

from fourthgraph.bsv.native_payments import p2pk_lock
from fourthgraph.bsv.script import asm, push
from fourthgraph.bsv.transaction import Input, Output, Outpoint, Transaction, hash256, preimage_all


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(document):
    return sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def accounting(policy, coins, step):
    name, action = step["id"], step["action"]
    inputs = [coins[coin] for coin in step["vin"]]
    outputs = [coins[coin] for coin in step["vout"]]
    token_in = [coin["units"] for coin in inputs if coin["kind"] == "token"]
    token_out = [coin["units"] for coin in outputs if coin["kind"] == "token"]
    rights = [coin["units"] for coin in outputs if coin["kind"] == "issuance-right"]
    burns = [coin["units"] for coin in outputs if coin["kind"] == "burn-receipt"]
    if action == "genesis":
        require(len(inputs) == 1 and inputs[0]["kind"] == "genesis" and inputs[0]["holder"] == policy["issuer"]
                and len(rights) == len(outputs) and rights == policy["issuance_rights"]
                and sum(rights) == policy["max_units"] and all(c["holder"] == policy["issuer"] for c in outputs),
                f"{name}: invalid issuance rights")
        return None
    if action == "mint":
        require(len(inputs) == 1 and inputs[0]["kind"] == "issuance-right" and inputs[0]["holder"] == policy["issuer"]
                and len(token_out) == len(outputs) == 1, f"{name}: mint must consume a single issuer right")
        minted = inputs[0]["units"]
    else:
        require(action in policy["holder_actions"] and action in ("split", "transfer", "merge", "burn"),
                f"{name}: action unavailable")
        width = 2 if action == "merge" else 1
        kinds = [coin["kind"] for coin in inputs]
        require(kinds in (["token"] * width, ["token"] * width + ["native-fee"]), f"{name}: invalid vin roles")
        require(all(coin["holder"] != policy["issuer"] for coin in inputs[:width]),
                f"{name}: holder spend must be independent of the issuer")
        if action == "burn":
            require(len(burns) == 1 and len(token_out) <= 1 and len(outputs) == len(token_out) + 1
                    and outputs[-1]["kind"] == "burn-receipt"
                    and all(c["holder"] == inputs[0]["holder"] for c in outputs[:-1]),
                    f"{name}: invalid burn output or owner")
        else:
            require(len(token_out) == len(outputs) and len(outputs) in ((1, 2) if action == "transfer" else (2,)),
                    f"{name}: invalid token vout roles")
        minted = 0
    require(sum(token_in) + minted == sum(token_out) + sum(burns), f"{name}: token units do not balance")
    a, b = (token_in + [0, 0])[:2]
    x, y = (token_out + [0, 0])[:2]
    return dict(input_a=a, input_b=b, minted=minted, output_a=x, output_b=y, burned=sum(burns))


def check_declarations(profile, model, cases):
    policy, coins, steps = (profile[name] for name in ("policy", "coins", "steps"))
    require(profile["schema"] == "4thgraph.spv-token.demo-profile/1", "unsupported policy manifest")
    alternate = profile["alternate"]
    require(alternate["after"] in {step["id"] for step in steps}, "alternate must branch from a declared step")
    declared_outputs = profile["bootstrap_vout"] + [coin for step in [*steps, alternate["step"]] for coin in step["vout"]]
    require(len(declared_outputs) == len(coins) and set(declared_outputs) == coins.keys(), "duplicate or missing output role")
    for coin in coins.values():
        units, satoshis = coin["units"], coin["satoshis"]
        require(type(units) is int and 0 <= units <= policy["max_units"] and type(satoshis) is int and satoshis >= 0,
                "invalid units or satoshis")
        require((units == 0) == (coin["kind"] in ("genesis", "native-fee"))
                and (satoshis == 0) == (coin["kind"] == "burn-receipt"), "invalid quantity for output role")
    logical = {row["name"]: row for row in model["transitions"]}
    require(list(logical) == [step["id"] for step in steps], "planned step order differs from the CPN")
    require({place["name"] for place in model["places"] if place["initial"]} == set(profile["bootstrap_vout"]),
            "initial CPN places disagree with bootstrap roles")
    for place in model["places"]:
        coin = coins[place["name"]]
        require(coin["kind"] == place["type"] and coin["units"] == place["metadata"].get("quantity", 0),
                f"{place['name']}: profile and model disagree")
    positive = {case["id"]: case["values"] for case in cases if case["residual"] == 0}
    for step in steps:
        model_step = logical[step["id"]]
        require(step["vin"] == [port["place"] for port in model_step["inputs"]]
                and [coin for coin in step["vout"] if coins[coin]["kind"] != "burn-receipt"]
                == [port["place"] for port in model_step["outputs"]], f"{step['id']}: ordered roles differ from the CPN")
    require(positive == {step["id"]: accounting(policy, coins, step)
                         for step in [*steps, alternate["step"]] if step["action"] != "genesis"},
            "local Forth cases differ from the declared transitions")
    require(steps[0]["action"] == "genesis" and sum(step["action"] == "genesis" for step in steps) == 1,
            "profile must start from one genesis")
    accounting(policy, coins, steps[0])


def selected_opening(tx, vout):
    return bytes.fromhex(tx.txid()) + vout.to_bytes(4, "big") + sha256(tx.outputs[vout].serialize()).digest()


def fixture_key(holder):
    from ecdsa import SECP256k1, SigningKey

    secret = 1 + int(digest(["spv-token/demo-70/test-only", holder]), 16) % (SECP256k1.order - 1)
    return SigningKey.from_secret_exponent(secret, curve=SECP256k1)


def fixture_output(policy_id, role, state, public_key=None):
    commitment = bytes.fromhex(digest([policy_id, role, state]))
    if state["kind"] == "burn-receipt":
        return Output(0, asm("OP_0 OP_RETURN") + push(commitment))
    if public_key is None:
        public_key = fixture_key(state["holder"]).verifying_key.to_string("compressed")
    lock = p2pk_lock(public_key)
    if state["kind"] != "native-fee":
        lock = push(commitment) + asm("OP_DROP") + lock
    return Output(state["satoshis"], lock)


def sign_fixture_input(tx, index, previous, key):
    from ecdsa.util import sigencode_der_canonize

    preimage = preimage_all(tx, index, previous.value, previous.script)
    signature = key.sign_digest_deterministic(hash256(preimage), hashfunc=sha256,
                                              sigencode=sigencode_der_canonize)
    return tx.with_script(index, push(signature + b"\x41"))


def assemble(profile, replay, evidence=None, regtest=None, *, fixture_bootstrap_nonce=0):
    require(type(fixture_bootstrap_nonce) is int and 0 <= fixture_bootstrap_nonce < 1 << 32
            and (regtest is None or fixture_bootstrap_nonce == 0), "bootstrap nonce requires the offline fixture")
    policy, coins = profile["policy"], profile["coins"]
    policy_id = digest(policy)
    holders = sorted({coin["holder"] for coin in coins.values() if "holder" in coin})
    keys = {holder: fixture_key(holder) for holder in holders}
    public = {holder: key.verifying_key.to_string("compressed") for holder, key in keys.items()}

    def output(coin):
        state = coins[coin]
        return fixture_output(policy_id, coin, state, public.get(state.get("holder")))

    def record(coin, tx, vout):
        return {"role": coin, **coins[coin], "outpoint": Outpoint(tx.txid_wire(), vout).text(),
                "locking_script_hex": tx.outputs[vout].script.hex()}

    def selected_output(coin, tx, vout):
        row = record(coin, tx, vout)
        if row["kind"] == "token":
            proof = policy["proof"]
            domain = proof["receipt_hash_domain"].encode() + bytes.fromhex(proof["receipt_hash_domain_terminator"])
            opening = selected_opening(tx, vout)
            data = bytes.fromhex(policy_id) + sha256(domain + opening).digest()
            row["receipt_public_inputs"] = [str(int.from_bytes(data[index:index + 16], "big"))
                                            for index in range(0, len(data), 16)]
        return row

    bootstrap_outputs = tuple(output(coin) for coin in profile["bootstrap_vout"])
    if regtest is None:
        marker = push(bytes.fromhex(policy_id))
        if fixture_bootstrap_nonce:
            marker += push(fixture_bootstrap_nonce.to_bytes(4, "little"))
        bootstrap = Transaction((Input(bytes(32), 0xffffffff, marker),), bootstrap_outputs)
        bootstrap_admission, bootstrap_height = None, 3
    else:
        bootstrap, bootstrap_admission = regtest.fund(bootstrap_outputs)
        bootstrap_height = bootstrap_admission["height"]
    live = {coin: (bootstrap, index, bootstrap_height) for index, coin in enumerate(profile["bootstrap_vout"])}

    if evidence:
        from wallet_fixture import Coin

        evidence.begin(policy["proof"]["profile"], bootstrap, bootstrap_height, bootstrap_admission, output)

    def wallet_coin(role, tx, slot, height):
        state = coins[role]
        return Coin(role, state["kind"], state["units"], state.get("holder", ""), tx, slot, height)

    def sign(tx, step, parents, *, wrong_merge_holder=False):
        for index, (coin, (parent, vout, _)) in enumerate(zip(step["vin"], parents, strict=True)):
            previous = parent.outputs[vout]
            holder = coins[step["vin"][0] if wrong_merge_holder and index == 1 else coin]["holder"]
            tx = sign_fixture_input(tx, index, previous, keys[holder])
        return tx

    def submit(step, state, height, *, branch=False):
        name, vin, vout = (step[key] for key in ("id", "vin", "vout"))
        require(len(vin) == len(set(vin)) and all(coin in state for coin in vin), f"{name}: missing or duplicate parent")
        parents = [state[coin] for coin in vin]
        fixture_inputs = ()
        if evidence and not branch:
            fixture_inputs = tuple(wallet_coin(role, *parent) for role, parent in zip(vin, parents, strict=True))
            fixture_inputs = evidence.next_inputs(name, fixture_inputs)
            parents = [(coin.parent, coin.vout, coin.height) for coin in fixture_inputs]
        if step["action"] == "merge":
            require(parents[0][0].txid() != parents[1][0].txid(), f"{name}: expected two distinct transfer parents")
        tx = Transaction(tuple(Input(parent.txid_wire(), slot) for parent, slot, _ in parents),
                         tuple(output(coin) for coin in vout))
        tx = sign(tx, step, parents)
        script = replay(name, tx, parents, height)
        admission = regtest.admit(tx) if regtest and not branch else None
        if admission:
            require(admission["height"] == height, "regtest mined outside the expected fixture height")
        if step["action"] == "merge":
            replay("wrong-merge-holder", sign(tx, step, parents, wrong_merge_holder=True), parents, height, rejected=True)
        for coin in vin:
            del state[coin]
        for slot, coin in enumerate(vout):
            if coins[coin]["kind"] != "burn-receipt":
                state[coin] = (tx, slot, height)
        row = {"txid": tx.txid(), "height": height, "script": "accepted", "bytes": len(tx.serialize()),
               "script_receipt": script,
               "input_script_bytes": sum(len(item.script) for item in tx.inputs),
               "output_script_bytes": sum(len(item.script) for item in tx.outputs),
               "vin": [record(coin, parent, slot) for coin, (parent, slot, _) in zip(vin, parents, strict=True)],
               "vout": [selected_output(coin, tx, slot) for slot, coin in enumerate(vout)],
               "proof_status": "unavailable", "node_acceptance": admission or "not_run"}
        if evidence and not branch:
            created = tuple(wallet_coin(coin, tx, slot, height) for slot, coin in enumerate(vout))
            evidence.stage(name, tx, fixture_inputs, created, row, admission)
            if name == "partial-burn":
                evidence.spend_update(fixture_inputs[0], evidence.blocks[tx.txid_wire()], name)
        return row

    alternate = profile["alternate"]
    main = {}
    for height, step in enumerate(profile["steps"], bootstrap_height + 1):
        main[step["id"]] = submit(step, live, height)
        if step["id"] == alternate["after"]:
            branch = submit(alternate["step"], live.copy(), height + 1, branch=True)
    remaining = {coin: coins[coin]["units"] for coin in live if coins[coin]["kind"] == "token"}
    measured = {field: sum(row[field] for row in main.values())
                for field in ("bytes", "input_script_bytes", "output_script_bytes")}
    measured.update(bootstrap_transaction_bytes=len(bootstrap.serialize()), proof_bytes=None)
    return {"policy_sha256": policy_id, "asset_id": policy["asset_id"], "policy_version": policy["version"],
            "proof": {**policy["proof"], **profile["proof_artifacts"]}, "node": "mined_isolated_regtest" if regtest else "not_run", "bootstrap_txid": bootstrap.txid(),
            "bootstrap_admission": bootstrap_admission, "bundle_measurement": measured,
            "chain_view": evidence.view() if evidence else None,
            "recipients": evidence.recipients if evidence else None,
            "test_public_keys": {holder: key.hex() for holder, key in public.items()},
            "stage_order": list(main), "main": main,
            "alternate": {"after": alternate["after"], "step": alternate["step"]["id"], **branch},
            "remaining": remaining, "outstanding_units": sum(remaining.values()),
            "controls": {"wrong-merge-holder": "script_rejected"}}
