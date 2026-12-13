"""Run a competing-chain direct Lease fixture on two isolated BSV nodes."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys


PACKER = Path(__file__).resolve().with_name("replay_direct_delegation.py")


class _FixtureComplete(Exception):
    """Return before the producer continues to its separate expiry case."""


def _stdin_rpc(rpc, method, raw):
    return subprocess.run(
        ["container", "exec", "--interactive", rpc.container_id, "bitcoin-cli", "-regtest",
         "-datadir=/data", "-stdin", method],
        input=raw + "\n", text=True, capture_output=True, check=True, timeout=90,
    ).stdout.strip()


def _selected(rpc):
    state = json.loads(rpc("getblockchaininfo"))
    if state["chain"] != "regtest":
        raise ValueError("live direct reorg requires isolated regtest")
    return {"target": state["bestblockhash"], "height": state["blocks"], "chainwork": state["chainwork"]}


def _seed_fork(rpc, fork_rpc, common):
    """Give the second node the common prefix through ordinary block validation."""
    def block_at(index):
        return rpc("getblock", rpc("getblockhash", index), 0)

    with ThreadPoolExecutor(max_workers=4) as executor:
        for raw in executor.map(block_at, range(1, common["height"] + 1)):
            if _stdin_rpc(fork_rpc, "submitblock", raw) not in ("", "null"):
                raise ValueError("the competing node rejected a common-prefix block")
    if _selected(fork_rpc) != common:
        raise ValueError("the competing node selected a different common prefix")


def exercise_live_direct_reorg(work, producer, on_phase):
    """Call on_phase(phase, rpc, evidence_dir, observation) at each active tip.

    The original and reconfirmed directories use the existing signed-delegation
    export. The callback also sees the original tip as ``before_reorg`` just
    before submission, and runs without evidence during disconnection. The
    primary follows the fork by normal work selection after submitblock.
    """
    from bsv_direct_lookup import DIRECT_RULES

    work = Path(work)
    work.mkdir(exist_ok=True)
    work = work.resolve(strict=True)
    reference = Path(producer).resolve(strict=True) / "projects" / "namespace" / "reference"
    sys.path.insert(0, str(reference))
    try:
        from namespace_project._fixture import _key
        from namespace_project.direct_fixed_evidence import confirmed_event, export_delegation
        from verify_direct_fixed_delegation_node import _read_child_records, exercise
        from verify_direct_fixed_delivery_node import mine, regtest_address
        from verify_node import node

        primary, competing = work / "primary", work / "competing"
        primary.mkdir()
        competing.mkdir()
        observations = {}
        records = reference / "fixtures" / "direct-fixed-experiment" / "signed-child-records.json"

        with node(primary) as (rpc, version):
            def observe(phase, export):
                if phase != "child_transfer":
                    return

                original_dir = work / "original"
                original_dir.mkdir()
                original_export = export(original_dir / "evidence.json", original_dir / "view.json")
                archive = json.loads((original_dir / "evidence.json").read_bytes())
                event = archive["events"]["child_transfer"]
                same_tx = archive["routes"]["child"]["lease_outpoint"]
                txid, vout = same_tx["txid"], same_tx["vout"]
                original = _selected(rpc)
                if original["target"] != event["block_hash"]:
                    raise ValueError("the original Lease is not confirmed at the observed tip")
                original_header = json.loads(rpc("getblockheader", original["target"], "true"))
                original.update(txid=txid, vout=vout, confirmation_block=event["block_hash"],
                                confirmation_height=original["height"], merkle_root=original_header["merkleroot"],
                                evidence=original_export)
                observations["original"] = original
                on_phase("original", rpc, original_dir, original.copy())

                initial = archive["views"]["current"]
                header = json.loads(rpc("getblockheader", initial["target"], "true"))
                common = {**initial, "chainwork": header["chainwork"]}
                if original["height"] != common["height"] + 1:
                    raise ValueError("the fixture transfer must follow the common prefix")
                miner = regtest_address(_key(2)[2])
                with node(competing) as (fork_rpc, _):
                    _seed_fork(rpc, fork_rpc, common)
                    fork_tip = mine(fork_rpc, miner, count=2)
                    fork = _selected(fork_rpc)
                    if _selected(rpc)["target"] != original["target"]:
                        raise ValueError("the primary moved before the competing blocks were submitted")
                    on_phase("before_reorg", rpc, None, original.copy())
                    for height in range(common["height"] + 1, fork["height"] + 1):
                        fork_hash = fork_rpc("getblockhash", height)
                        raw = fork_rpc("getblock", fork_hash, 0)
                        result = _stdin_rpc(rpc, "submitblock", raw)
                        if height == original["height"] and result == "inconclusive":
                            # BSV reports a stored, unconnected equal-work block
                            # this way. Only the following heavier tip proves it.
                            side = json.loads(rpc("getblockheader", fork_hash, "true"))
                            if side["confirmations"] == -1 and _selected(rpc)["target"] == original["target"]:
                                continue
                        if result not in ("", "null"):
                            raise ValueError(f"the primary rejected competing block {fork_hash}: {result}")

                disconnected = _selected(rpc)
                old_header = json.loads(rpc("getblockheader", original["target"], "true"))
                if (disconnected != fork or disconnected["target"] != fork_tip
                        or int(disconnected["chainwork"], 16) <= int(original["chainwork"], 16)
                        or old_header["confirmations"] != -1
                        or rpc("gettxout", txid, vout, "false") not in ("", "null")):
                    raise ValueError("the heavier fork did not disconnect the Lease from the active chain")
                disconnected.update(txid=txid, vout=vout, displaced_block=original["target"])
                observations["disconnected"] = disconnected
                on_phase("disconnected", rpc, None, disconnected.copy())

                if txid not in json.loads(rpc("getrawmempool")):
                    if _stdin_rpc(rpc, "sendrawtransaction", event["transaction_hex"]) != txid:
                        raise ValueError("the primary did not accept the exact original Lease transaction")
                new_block = mine(rpc, miner)
                block = json.loads(rpc("getblock", new_block, 1))
                raw_tx = bytes.fromhex(event["transaction_hex"])
                new_event = confirmed_event(rpc, raw_tx, new_block, block["tx"], txid)
                if (new_event["block_hash"] == event["block_hash"]
                        or new_event["transaction_hex"] != event["transaction_hex"]
                        or block["merkleroot"] == original["merkle_root"]):
                    raise ValueError("expected the exact original transaction under a different Merkle root")
                if not json.loads(rpc("gettxout", txid, vout, "false") or "null"):
                    raise ValueError("the reconfirmed successor is no longer unspent")

                reconfirmed_dir = work / "reconfirmed"
                reconfirmed_dir.mkdir()
                events = {**archive["events"], "child_transfer": new_event}
                rows = [{"operation": name, "txid": sha256(sha256(bytes.fromhex(value["transaction_hex"])).digest()).digest()[::-1].hex()}
                        for name, value in events.items()]
                reconfirmed = _selected(rpc)
                views = {**archive["views"], "child_transfer": {k: reconfirmed[k] for k in ("target", "height")}}
                reconfirmed_export = export_delegation(
                    rpc, reconfirmed_dir / "evidence.json", reconfirmed_dir / "view.json",
                    genesis=archive["genesis"], checkpoint=archive["checkpoint"], rows=rows, events=events,
                    views=views, routes=archive["routes"], zones=archive["zones"], signed=True,
                )
                reconfirmed.update(txid=txid, vout=vout, confirmation_block=new_block,
                                   confirmation_height=block["height"], merkle_root=block["merkleroot"],
                                   evidence=reconfirmed_export)
                observations["reconfirmed"] = reconfirmed
                on_phase("reconfirmed", rpc, reconfirmed_dir, reconfirmed.copy())
                raise _FixtureComplete

            try:
                exercise(rpc, version, zone_command=[sys.executable, str(PACKER), "zone-root"],
                         child_rules=bytes.fromhex(DIRECT_RULES), evidence=work / "unused-evidence.json",
                         view_out=work / "unused-view.json", signed_records=_read_child_records(records),
                         transfer_child=True, on_view=observe)
            except _FixtureComplete:
                return {"node_version": version, "phases": observations}
            raise RuntimeError("producer did not reach the live transfer fixture")
    finally:
        sys.path.remove(str(reference))
