"""Project assertion outcomes onto a bounded 4thGraph CPN and check reachability."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


PIN = "e3fad76214d1587f69ef56969ec4a8dae5606716"
STAGES = (
    ("bind", "E1/E2 · 认证交易与有序模板", "candidate", "layout-ok"),
    ("open", "I1/I2 · 验证每个实际输入槽", "layout-ok", "inputs-ok"),
    ("origin", "P1 · 验固定 VK、来源与本笔声明", "inputs-ok", "origin-ok"),
    ("rules", "O1/C1 · 验完整输出与守恒", "origin-ok", "rules-ok"),
)
GATES = ("bind", "open", "origin", "rules", "commit", "handoff")


def model(failed_gate=None, change=True):
    places, transitions = {}, []

    def place(name, kind, caption, initial=0, units=0):
        places[name] = {"name": name, "type": kind, "initial": initial, "capacity": 1,
                        "metadata": {"caption": caption, "units": units}}
        return name

    def transition(name, caption, ins, outs):
        def arcs(names):
            return [{"name": key, "place": key, "type": places[key]["type"]} for key in names]

        transitions.append({"name": name, "word": None, "inputs": arcs(ins), "outputs": arcs(outs),
                            "metadata": {"caption": caption}})

    for gate in GATES:
        place(f"assumed-{gate}", "fixture-fact", f"本笔 {gate} 断言通过的模型前提", int(gate != failed_gate))

    place("candidate", "effect", "S 的有序模板描述", 1)
    for stage, caption, before, after in STAGES:
        place(after, "judgment", caption + " · 本笔检查结果")
        transition(stage, caption, (before, f"assumed-{stage}"), (after,))

    inputs = (
        place("input-a", "token-utxo", "vin 0 · A:0 · 40", 1, 40),
        place("input-v", "verifier-utxo", "vin 1 · 当前 V", 1),
        place("input-fee", "native-utxo", "vin 2 · 普通聪资金", 1),
        place("input-b", "token-utxo", "vin 3 · B:1 · 60", 1, 60),
    )
    shift = int(change)
    outputs = (
        place("output-a", "token-utxo", "vout 0 · 25", units=25),
        *((place("output-change", "native-utxo", "vout 1 · 聪找零"),) if change else ()),
        place("output-b", "token-utxo", f"vout {1 + shift} · 75", units=75),
        place("output-v", "verifier-utxo", f"vout {2 + shift} · 后继 V"),
        place("marker", "commitment", f"vout {3 + shift} · 声明承诺 · 不可花"),
        place("accepted", "execution", "S 的节点执行结果"),
    )
    transition("commit", "N1 · 节点接受 S 并原子更新 UTXO",
               ("rules-ok", "assumed-commit", *inputs), outputs)
    place("handover", "receipt", f"下一跳来源凭证 · S:{1 + shift} · 75")
    transition("handoff", "H1 · 核对最终 txid、指定输出和批准的执行",
               ("accepted", "assumed-handoff", "output-b", "marker"),
               ("accepted", "output-b", "marker", "handover"))
    return {"schema_version": 1, "places": list(places.values()), "transitions": transitions}


def check(repo, here):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    if head != PIN:
        raise ValueError(f"expected {PIN}, got {head}")
    env = {**os.environ, "PYTHONPATH": str(repo / "src")}
    cases = [("with-change", None, True), ("without-change", None, False)]
    cases.extend((name, gate, True) for name, gate in (
        ("omitted-output", "bind"), ("repeated-outpoint", "bind"),
        ("wrong-verifier", "open"), ("unapproved-token-source", "origin"),
        ("old-proof-on-changed-output", "origin"), ("not-conserved", "rules"),
        ("owner-or-utxo-check-failed", "commit"), ("missing-approved-parent-execution", "handoff"),
    ))
    report = {}
    with tempfile.TemporaryDirectory() as temp:
        for name, failure, change in cases:
            net = model(failure, change)
            dest = (here if failure is None else Path(temp)) / f"{name}.cpn.json"
            dest.write_text(json.dumps(net, ensure_ascii=False, indent=2) + "\n")
            argv = [sys.executable, "-B", "-m", "fourthgraph.cli", "cpn", "check-model", str(dest)]
            result = json.loads(subprocess.check_output(argv, cwd=repo, env=env))
            analysis = result["analysis"]
            reached = {edge["transition"] for edge in analysis["edges"]}
            expected = GATES if failure is None else GATES[:GATES.index(failure)]
            assert result["ok"] and analysis["complete"] and reached == set(expected), name
            amounts = {p["name"]: p["metadata"]["units"] for p in net["places"]}
            for state in analysis["states"]:
                marks = state["marking"]
                assert sum(amounts[p] * n for p, n in marks.items()) == 100, name
                assert marks["input-v"] + marks["output-v"] == 1, name
                assert all(marks[key] == marks["input-v"] for key in ("input-a", "input-b", "input-fee")), name
                assert all(marks[key] == marks["output-v"] for key in ("output-a", "output-b", "marker")), name
                if marks["handover"]:
                    assert marks["output-b"] and marks["accepted"], name
            report[name] = {"assumed_failed_gate": failure, "states": len(analysis["states"]),
                            "commit_reachable": "commit" in reached, "handoff_reachable": "handoff" in reached}
    return {"pin": head, "scope": "Token-count reachability; guard outcomes are supplied as inert fixture facts.",
            "cases": report}


if __name__ == "__main__":
    print(json.dumps(check(Path(sys.argv[1]).resolve(), Path(__file__).resolve().parent), indent=2))
