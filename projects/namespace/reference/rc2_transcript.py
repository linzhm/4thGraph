"""Compile a fixed v11 BatchProof transcript through the D2 OOD point."""
from hashlib import sha256
import json
from pathlib import Path

from namespace_project.direct_fixed_source import builder, SOURCE
from namespace_project.path import script

ROOT = Path(__file__).parent / "recursion-rc2"
PROFILE = ROOT / "transcript.json"
M4 = ((2, 3, 1, 1), (1, 2, 3, 1), (1, 1, 2, 3), (3, 1, 1, 2))
P = 2**64 - 2**32 + 1


def const(n):
    assert 0 <= n < P
    if n <= 16:
        return f"op-{n}"
    return f"bytes-hex {script.encode_num(n).hex()} bsv-push"


def permutation(profile):
    # Eight lanes in ascending order, lane seven on top. Calculate all
    # outputs from the same source row before replacing it via altstack.
    def layer(rows):
        return " ".join(f"{expr} op-toaltstack" for expr in reversed(rows)) + " rc2-replace"

    def pick(i, depth=0):
        return f"op-{7-i+depth} op-pick"

    def linear(row):
        terms = []
        for j, coefficient in enumerate(row):
            op = pick(j, int(j != 0))
            if coefficient != 1:
                op += f" {const(coefficient)} op-mul"
            terms.append(op + (" op-add" if j else ""))
        return " ".join(terms) + " rc2-prime op-mod"

    external = layer([linear([M4[i%4][j%4] * (1 + (i//4 == j//4)) for j in range(8)])
                      for i in range(8)])
    internal = layer([linear([1 + (diag if j == i else 0) for j in range(8)])
                      for i, diag in enumerate(profile["diag"])])
    body = ["rc2-external"]
    for phase in ("begin", "partial", "end"):
        width = 1 if phase == "partial" else 8
        values = profile[phase]
        assert len(values) == (22 if width == 1 else 32)
        for start in range(0, len(values), width):
            body.append(layer([pick(i) + (f" {const(values[start+i])} rc2-sbox" if i < width else "")
                               for i in range(8)]))
            body.append("rc2-internal" if width == 1 else "rc2-external")
    return f"""
: rc2-external ( script -- script ) {external} ;
: rc2-internal ( script -- script ) {internal} ;
: rc2-permute ( script -- script ) {' '.join(body)} ;
"""


def compile_phases(profile):
    path = SOURCE.parent / "rc2-poseidon.fth"
    # Offsets denote actual packet words. Constants come only from the
    # locally compiled verifier, never the proof's legacy common metadata.
    def cap(offset):
        return list(range(offset, offset+32, 8))

    prefix = [const(x) for x in profile["domain"]]
    for bits in profile["degrees"]:
        prefix.extend((const(bits), "op-0"))
    groups = [prefix + cap(8) + list(range(1152341, 1153869, 8))
              + [const(x) for x in profile["pre"]],
              cap(49) + [1151799 + 17*i + j for i in range(7) for j in (0, 8)],
              cap(89)]
    source = path.read_text() + permutation(profile)
    for k, group in enumerate(groups):
        for i in range(0, len(group), 4):
            lines = []
            block = group[i:i+4]
            lines.append("rc2-rate")
            for j, value in enumerate(block):
                lines.append(value if isinstance(value, str)
                             else f"op-{j} op-pick {value} 8 rc2-slice rc2-gold")
            lines.extend(["op-0"] * (4-len(block)))
            lines.append(f"op-{len(block)} rc2-capacity")
            source += f"\n: input-{k}-{i//4} ( script -- script ) {' '.join(lines)} ;\n"
    compiler = builder.ScriptBuilder(source, source_path=path)
    emit = lambda name: compiler.emit(name, b"")
    permute = emit("rc2-permute")
    phases = []
    for k, group in enumerate(groups):
        phases.append(b"".join(emit(f"input-{k}-{i}") + permute
                               for i in range((len(group)+3)//4)))
    return phases


def trusted_profile():
    raw = PROFILE.read_bytes()
    if sha256(raw).hexdigest() != "ec5cdfe4a656ef8fb02a414f045134d8f332a06b925be25e56d28689c432e532":
        raise ValueError("unknown rc2 verifier profile")
    return json.loads(raw)


def compile_claim():
    replay = _challenge_script(trusted_profile())
    source = builder.ScriptBuilder.from_file(SOURCE.parent / "rc2-poseidon.fth")
    return source.emit("rc2-transcript-claim", b"", replay)


def _challenge_script(profile):
    # After a squeeze the next observe discards buffered outputs. The next
    # block overwrites all rate lanes, retaining capacity in the same order.
    parts = compile_phases(profile)
    result = bytearray(script.number(0)*8)
    challenges = profile["challenges"]
    assert len(challenges) == 8
    for block, group in zip(parts, (challenges[:4], challenges[4:6], challenges[6:]), strict=True):
        result.extend(block)
        for i, value in enumerate(group):
            # DuplexChallenger pops rate[3], rate[2], rate[1], rate[0].
            result.extend(script.number(4 + i) + bytes([script.OPS["OP_PICK"]]))
            result.extend(script.number(value) + bytes([script.OPS["OP_NUMEQUALVERIFY"]]))
    result.extend(builder.ScriptBuilder.from_file(SOURCE.parent / "rc2-poseidon.fth").emit("rc2-finish", b""))
    return bytes(result)
