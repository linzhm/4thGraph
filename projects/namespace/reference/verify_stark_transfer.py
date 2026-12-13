"""One synthetic TRANSFER with a Goldilocks STARK in the spent Lease lock."""
from argparse import ArgumentParser
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from namespace_project._fixture import _key, sign_digest
from namespace_project.direct_fixed_bid import payments, script, tx
from namespace_project.direct_fixed_delivery import free_output
from namespace_project.direct_fixed_lease import RENEWAL_CREDITS, lease_state, prepare_lease
from namespace_project.direct_fixed_source import RESERVE, TERM_FIXTURE, compile_source
from verify_direct_fixed_delivery_node import PROFILE, sign_sponsor, mine, confirm, regtest_address
from verify_direct_fixed_auction_matrix import funding_coinbase
from verify_node import node, FLAGS, IMAGE
from fourthgraph.bsv.chain_gang import validate_at_heights
from fourthgraph.compiler.script.builder import ScriptBuilder
from fourthgraph.verification.stark.proof import GOLDILOCKS, Profile, LOG_TRACE, witness_packet
from fourthgraph.verification.stark.script import Script

PROJECTS = Path(__file__).resolve().parents[2]
ROUND = sha256(b"namespace credit test round").digest()
ZONE = sha256(b"namespace credit test zone").digest()
DOMAIN = b"4thgraph/namespace/credit-steps/v1/goldilocks/" + (ROUND + ZONE).hex().encode()
CREDITS = TERM_FIXTURE + 15 * RENEWAL_CREDITS
PUBLIC = (RENEWAL_CREDITS, TERM_FIXTURE, CREDITS)


class CreditProfile(Profile):
    @property
    def domain(self):
        return DOMAIN


FIELD = CreditProfile(**vars(GOLDILOCKS))


def prove(directory):
    # Reuse the pinned PCS, transcript and packet encoder without changing shared fixtures.
    src = PROJECTS / "plonky3-stark-verifier/reference/prover"
    main = (src / "src/main.rs").read_bytes()
    if sha256(main).hexdigest() != "ae320bebd1646db7c6afe6ef294c8ffbd48a847e2e10ef7b22bb863fa550fdc1":
        raise ValueError("review the upstream AIR before adapting it")
    code = main.decode().replace("Fibonacci", "CreditSteps")
    for old, new in (
        ("local[1] - offset.clone(), next[0]", "local[0], next[0]"),
        ("(right, left + right)", "(left, left + right)"),
        ("4thgraph/fibonacci-stark/v1/goldilocks", DOMAIN.decode()),
    ):
        if code.count(old) != 1:
            raise ValueError("unexpected upstream generator")
        code = code.replace(old, new)
    for name in ("Cargo.toml", "Cargo.lock"):
        shutil.copyfile(src / name, directory / name)
    (directory / "src").mkdir()
    (directory / "src/main.rs").write_text(code)
    subprocess.run(["cargo", "+1.95.0", "build", "--offline", "--locked", "--release"],
                   cwd=directory, check=True)
    packet = directory / "credits.proof"
    result = subprocess.check_output([directory / "target/release/fourthgraph-stark-prover",
                                      "goldilocks", str(PUBLIC[0]), str(PUBLIC[1]), packet], text=True)
    if tuple(map(int, result.split())) != PUBLIC:
        raise ValueError("wrong credit boundary")
    return packet.read_bytes()


class CreditScript(Script):
    # Match the native AIR in constraint order. Only the left column recurrence
    # differs from the shared two-column verifier. The increment stays constant.
    def check_air(self, public, alpha, zeta, local, following, quotient_openings):
        omega = self.profile.subgroup_root(LOG_TRACE)
        start = self.sub(zeta, self.one)
        end = self.sub(zeta, self.base(pow(omega, -1, self.p)))
        vanishing = zeta
        for _ in range(LOG_TRACE):
            vanishing = self.mul(vanishing, vanishing)
        vanishing = self.sub(vanishing, self.one)
        self.extension_nonzero(vanishing)
        deltas = self.mul(start, end)
        first = self.mul(vanishing, end)
        step = self.mul(deltas, end)
        last = self.mul(vanishing, start)
        amount, initial, final = map(self.base, public)
        delta, balance = local
        accumulator = self.zero
        for selector, difference in (
            (first, self.sub(delta, amount)),
            (first, self.sub(balance, initial)),
            (step, self.sub(delta, following[0])),
            (step, self.sub(self.add(delta, balance), following[1])),
            (last, self.sub(balance, final)),
        ):
            accumulator = self.add(self.mul(alpha, accumulator), self.mul(selector, difference))
        quotient = self.zero
        for i, value in enumerate(quotient_openings):
            basis = tuple(int(j == i) for j in range(self.d))
            quotient = self.add(quotient, self.mul(basis, value))
        self.extension_equal(accumulator, self.mul(quotient, self.mul(vanishing, deltas)))


def gate():
    source = PROJECTS / "goldilocks-stark-verifier/verifier.fth"
    forth = CreditScript(FIELD, source).generate(PUBLIC)
    verifier = ScriptBuilder(forth, source_path=source).emit("stark-lock")
    # Stack: proof sponsor intent preimage state. Keep the verifier's depth-one check.
    asm, push, number = script.asm, script.push, script.number
    def field(offset, length, expected):
        return (asm("OP_DUP") + number(offset) + asm("OP_SPLIT OP_NIP") + number(length)
                + asm("OP_SPLIT OP_DROP") + push(expected) + asm("OP_EQUALVERIFY"))
    check = (field(1, 32, ROUND) + field(53, 32, ZONE) + field(85, 4, CREDITS.to_bytes(4, "little"))
             + asm("OP_TOALTSTACK OP_TOALTSTACK OP_DUP OP_1 OP_SPLIT OP_DROP OP_1 OP_EQUALVERIFY")
             + asm("OP_TOALTSTACK OP_TOALTSTACK"))
    return check + verifier + asm("OP_VERIFY") + asm("OP_FROMALTSTACK") * 4


def seed(rpc, address, lease, sponsor):
    # Only the public regtest fixture keys. This mints a synthetic state directly.
    miner, public, key_hash = _key(1)
    mine(rpc, address, 101)
    coinbase = funding_coinbase(rpc)
    spent = coinbase.outputs[0]
    change = tx.Output(spent.value - lease.value - sponsor.value - 100_000, payments.p2pkh_lock(key_hash))
    unsigned = tx.Transaction((tx.Input(coinbase.txid_wire(), 0),), (lease, sponsor, change))
    digest = tx.hash256(tx.preimage_forkid(unsigned, 0, spent.value, spent.script, 0x41))
    parent = unsigned.with_script(0, script.push(sign_digest(miner, digest)) + script.push(public))
    return parent, confirm(rpc, address, "synthetic_lease", parent, (coinbase,), events=None)


def node_check(rpc, variants, parent, height):
    answers = {}
    for label, spend in variants.items():
        inputs = [{"tx": spend.serialize().hex(), "n": i, "flags": FLAGS, "reportflags": True,
                   "txo": {"lock": o.script.hex(), "value": o.value, "height": height}}
                  for i, o in enumerate(parent.outputs[:2])]
        proc = subprocess.run(["container", "exec", "--interactive", rpc.container_id, "bitcoin-cli",
                               "-regtest", "-datadir=/data", "-stdin", "verifyscript"],
                              input=json.dumps(inputs) + "\nfalse\n5000\n", text=True, capture_output=True,
                              check=True, timeout=90)
        results = json.loads(proc.stdout)
        answers[label] = [i.get("result") for i in results]
        expected = ["ok" if label == "valid" else "error", "ok"]
        if answers[label] != expected or any(i.get("flags") != FLAGS for i in results):
            raise ValueError(f"{label} unexpected result: {results}")
    return answers


def run():
    parser = ArgumentParser()
    parser.add_argument("--node", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        proof = prove(Path(tmp))
    packet = witness_packet(FIELD, PUBLIC, proof)
    params = json.loads(PROFILE.read_bytes())
    base = compile_source(bytes.fromhex(params["chain_id"]), tuple(map(bytes.fromhex, params["prefix_payees"])))
    prefix = gate()
    policy = replace(base, lease_code=prefix + base.lease_code)
    private, public, owner = _key(5)
    destination = _key(6)[2]
    state = (b"\x03" + ROUND + owner + ZONE + CREDITS.to_bytes(4, "little") + bytes(8)
             + tx.hash256(free_output(policy).serialize()))
    lease = tx.Output(RESERVE, script.push(state) + b"\xab" + policy.lease_code)
    if args.node:
        with TemporaryDirectory() as data, node(data) as (rpc, version):
            if rpc("getblockhash", 0) != params["chain_id"]:
                raise ValueError("wrong network")
            transfer(policy, lease, private, public, destination, proof, packet, len(prefix), rpc, version)
    else:
        transfer(policy, lease, private, public, destination, proof, packet, len(prefix))


def transfer(policy, lease, private, public, destination, proof, packet, gate_bytes, rpc=None, version=None):
    fee = 250_000
    sponsor = tx.Output(fee, payments.p2pk_lock(_key(7)[1]))
    report = {"scope": "synthetic Lease, fixed credit arithmetic only"}
    if rpc:
        address = regtest_address(_key(1)[2])
        parent, creation = seed(rpc, address, lease, sponsor)
        height = creation["height"]
        report.update(node=version, image=IMAGE, creation=creation)
    else:
        parent = tx.Transaction((tx.Input(b"p"*32, 0),), (lease, sponsor))
        height = 120
    request = prepare_lease(policy, parent.serialize(), parent.serialize(), 1, action="transfer",
                            owner=destination, zone=ZONE, credits=CREDITS, owner_public_key=public,
                            min_fee_sats=fee, max_fee_sats=fee)
    plain = request.assemble(lambda *args: sign_digest(private, args[-1]), sign_sponsor)
    def attach(data):
        return plain.with_script(0, script.push(data) + plain.inputs[0].script)
    candidate = attach(packet)
    def validate(spend):
        validate_at_heights(spend, (parent,), spend_height=height+1, activation_height=2,
                            utxo_heights=[height, height])
    start = perf_counter()
    validate(candidate)
    elapsed = perf_counter() - start
    if lease_state(policy, candidate.outputs[0]) != replace(lease_state(policy, lease), owner=destination):
        raise ValueError("successor mismatch")
    controls = {"missing_proof": plain, "changed_proof": attach(packet[:-1] + bytes([packet[-1]^1]))}
    for control in controls.values():
        try:
            validate(control)
        except ValueError:
            continue
        raise ValueError("expected a rejected control")
    if rpc:
        report["script_results"] = node_check(rpc, {"valid": candidate, **controls}, parent, height)
        report["transfer"] = confirm(rpc, address, "transfer", candidate, (parent, parent), events=None)
        if rpc("gettxout", parent.txid(), 0, "false") not in ("", "null"):
            raise ValueError("previous Lease not consumed")
        current = json.loads(rpc("gettxout", candidate.txid(), 0, "false"))
        if current["scriptPubKey"]["hex"] != candidate.outputs[0].script.hex() or current["confirmations"] != 1:
            raise ValueError("unconfirmed or inconsistent successor")
    print(json.dumps(dict(**report, credits=CREDITS, proof_bytes=len(proof), packet_bytes=len(packet),
                     gate_bytes=gate_bytes, lock_bytes=len(lease.script), tx_bytes=len(candidate.serialize()),
                     validation_ms=round(elapsed*1000, 2), txid=candidate.txid()), indent=2))


if __name__ == "__main__":
    run()
