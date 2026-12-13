"""Build and replay both approved running-sum formats on the existing fixtures."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from fourthgraph.benchmark.verifier_fixture import replay_request, synthetic_spend
from fourthgraph.bsv.artifacts import script_listing
from fourthgraph.bsv.script import push
from fourthgraph.verification.stark.cli import measure_stack
from fourthgraph.verification.stark.proof import witness_packet
from fourthgraph.workflow.project_contract import ProjectContract
from fourthgraph.workflow import script_sig

from measure_merkle_sharing import decode, encode, segments
import running_sum_package as package
from running_sum_matrix import SHARED_ENGINE_COMMIT, STATEMENTS, proof_bytes, run, CLI


def check(fixtures, go):
    raw = {case: witness_packet(package.PROFILE, public, proof_bytes(case, fixtures / case / "native.proof"))
           for case, public in STATEMENTS.items()}
    indexed = {case: encode(packet) for case, packet in raw.items()}
    for case, packet in raw.items():
        expected, = script_listing((fixtures / case / "unlock.bin").read_bytes())
        assert bytes.fromhex(expected["data_hex"]) == decode(indexed[case]) == packet
    with TemporaryDirectory() as temp:
        for profile, packets, other in ((package.PACKAGE_PROFILE, raw, indexed),
                                         (package.INDEXED_PROFILE, indexed, raw)):
            for case, public in STATEMENTS.items():
                out = Path(temp) / profile / case
                build = package.build(public, out, go, profile)
                assert build == package.build(public, out.with_name(case + "-again"), go, profile)
                host = ProjectContract(out / "manifest.json", build["sha256"])
                assert host.package["profile"] == profile
                lock = host.build_script_pubkey(profile + "@" + host.package["template_version"], {})
                assert lock == host.template
                if profile == package.PACKAGE_PROFILE:
                    assert lock == (fixtures / case / "lock.bin").read_bytes()
                parent, candidate = synthetic_spend(lock, max_unlock_bytes=max(len(push(x)) for x in packets.values()))
                assert host.recognize(parent, 0) == {
                    "status": "Match", "parameters": b"".join(map(package.PROFILE.encode, public)).hex()}
                request = host.request(parent, candidate, 0, "verify", b"")
                prepared = host.prepare(parent, candidate, 0, "verify")
                packet = packets[case]
                invalid = [other[case], packet[:-1], packet + b"\x00"]
                if profile == package.INDEXED_PROFILE:
                    count = int.from_bytes(packet[:2], "little")
                    first = 2 + count * 32 + sum(width for width, _ in tuple(segments())[:2])
                    invalid.extend((b"\x00\x00" + packet[2:], packet[:first] + count.to_bytes(2, "little") + packet[first+2:],
                                    packet[:first] + b"\x01\x00" + packet[first+2:]))
                for malformed in invalid:
                    reply = host.call("build_script_sig", {**request, "prepared": prepared,
                                                            "authorizations": [malformed.hex()]})
                    assert reply["status"] == "InvalidWitnessEncoding", reply
                for proof_case, packet in packets.items():
                    build_request = {"schema": script_sig.REQUEST_SCHEMA, "parent_hex": parent.serialize().hex(),
                                     "transaction_hex": candidate.serialize().hex(), "path": "verify",
                                     "input_index": 0, "authorizations": [packet.hex()]}
                    receipt = script_sig.build_receipt(host, build_request)
                    assert script_sig.verify_receipt(host, receipt)["status"] == "verified"
                    unlock = bytes.fromhex(receipt["script_sig"])
                    assert unlock == push(packet)
                    spend = candidate.with_script(0, unlock)
                    matched = case == proof_case
                    start = perf_counter()
                    verdict = json.loads(run(*CLI, "validate-spend", "-", "--engine-commit", SHARED_ENGINE_COMMIT,
                                             request=replay_request(parent, spend), expected=0 if matched else 3))
                    ms = round(1000 * (perf_counter() - start), 2)
                    assert verdict["engine"]["version"] == "0.14.0"
                    assert verdict["status"] == ("accepted" if matched else "rejected")
                    ok, peaks = measure_stack(lock, unlock)
                    assert ok == matched
                    yield dict(profile=profile, case=case, proof=proof_case, status=verdict["status"],
                               manifest_sha256=build["sha256"], lock_sha256=sha256(lock).hexdigest(),
                               lock=len(lock), unlock=len(unlock), bundle=len(parent.serialize()) + len(spend.serialize()),
                               stack=peaks, cli_ms=ms, invalid_packets=len(invalid))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("--go", default="go")
    args = parser.parse_args()
    print(json.dumps(list(check(args.fixtures, args.go)), indent=2))
