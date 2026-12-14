"""Exercise the actual reference CLI. Compare preparation, never count refusal as proof success."""
import json
import subprocess
import sys
from pathlib import Path
from claim_profiles import ROUTES, prepare
from claim_plonk import capacity


def invoke(*args):
    return subprocess.run([sys.executable, Path(__file__).with_name("offline_registration.py"),
                           "claim-proof", *args], stdout=subprocess.PIPE, text=True, timeout=90)


def rejects(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError("accepted modified statement or field")


def main():
    result = invoke("compare", "--wasm")
    result.check_returncode()
    data = json.loads(result.stdout)
    common = data["baseline"]
    print(common.pop("constructor"))
    print(common["input_lock_bytes"], common["unlock_bytes"], common["tx_bytes"], common["inputs_sats"])
    public = bytes.fromhex(common["statement_hex"])
    assert common["outputs_sats"] == [common["inputs_sats"][0], 200]
    assert common["inputs_sats"][1:] == [100,100,5000] and common["successor_unchanged"]
    for name, route in ROUTES.items():
        status = invoke("verify", "--route", name)
        assert status.returncode == 3
        response = json.loads(status.stdout)
        assert response["baseline"] == common and response["routes"] == {name:data["routes"][name]}
        report = response["routes"][name]
        assert report["native_verified"] is False and report["profile"]["verifier_sha256"] is None
        values = list(map(int, report["public_values"]))
        assert route.decode(values) == public
        for offset in (8,44,77,83,115,151,183,187):
            rejects(prepare, name, public[:offset]+bytes([public[offset]^1])+public[offset+1:], public)
        rejects(route.decode, values[:-1])
        rejects(route.decode, values + [0])
        rejects(route.decode, values[:-1]+[256 if name == "stark" else 1<<40])
        rejects(route.decode, [1<<248]+values[1:])
        rejects(route.decode, [-1]+values[1:])
        print(name, "canonical", len(values), "native verification unavailable, exit", status.returncode)
    assert capacity(None,None) == "unknown"
    assert capacity(1<<25,(1<<25)-1).startswith("within")
    assert capacity(1<<25,1<<25).startswith("outside")
    assert capacity((1<<25)+1,1).startswith("outside")


if __name__ == "__main__":
    main()
