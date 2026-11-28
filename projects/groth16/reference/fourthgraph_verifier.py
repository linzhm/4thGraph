"""BLS12-381 verifier adapter for the pinned 4thGraph implementations."""

from functools import cache, cached_property
import json
from pathlib import Path
from subprocess import check_output
import sys

from shared.script import push


REVISION = "61b40a8624447a3bc554311a52fc8cb9509efcc8"
PROJECTIVE_V08_REVISION = "306d982d1dd1bdf7d872b63bb6170938d195b344"
PROJECTIVE_V011_REVISION = "7614c7598451122426752bfaefa65666b108742f"
PROJECTIVE_BLOCKS_REVISION = "34dfba3029521ef049bb30609112cd81ff3c2eef"
V012_REVISION = "50deff16f4b92aa2a8f93b6ceab89cba9cc473d6"
V012_BLOCKS_REVISION = "11c48a1fb605c26ab2d508cc44febbfbcff31249"
V013_REVISION = "4b890113aab1ebf5cea6030ae143a68772925a3e"
V013_BLOCKS_REVISION = "be56e3bd6ca53466b0993211bcffe6247ae780a3"
CLOUD_COFACTOR_REVISION = "8231559769593d700b82670a76d28faf452d7e88"
V014_COFACTOR_REVISIONS = ("e8c4333a3c400847ce43164536cf6d4272586974",
                           "71774e95baa6e42ae1b83c89cc8646a34146c6bc")
AFFINE_RELEASES = {
    "affine-inline-v012": ("v0.12.0", (V012_REVISION, V012_BLOCKS_REVISION)),
    "affine-inline-v013": ("v0.13.0", (V013_REVISION, V013_BLOCKS_REVISION)),
}
MODULAR_REVISIONS = (V012_REVISION, V012_BLOCKS_REVISION, V013_REVISION, V013_BLOCKS_REVISION,
                     *V014_COFACTOR_REVISIONS)
BLOCKS_REVISIONS = (PROJECTIVE_BLOCKS_REVISION, V012_BLOCKS_REVISION, V013_BLOCKS_REVISION)
LAYOUTS = ("projective", "projective-cofactor", "affine-inline", "projective-blocks", *AFFINE_RELEASES)
PUBLIC_BITS = 128


@cache
def checkout_revision(path):
    return check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()


@cache
def load_checkout(directory):
    path = Path(directory).resolve()
    revision = checkout_revision(path)
    if revision not in (REVISION, PROJECTIVE_V08_REVISION, PROJECTIVE_V011_REVISION, PROJECTIVE_BLOCKS_REVISION,
                        CLOUD_COFACTOR_REVISION, *MODULAR_REVISIONS):
        raise ValueError(f"unsupported 4thGraph verifier revision {revision}")
    modified = check_output(["git", "-C", str(path), "status", "--porcelain", "--",
                             "src/fourthgraph", "projects/groth16-verifier", "projects/groth16-bls12-381"],
                            text=True).strip()
    if modified:
        raise ValueError("the 4thGraph compiler or verifier sources differ from the pinned revision")
    sys.path.insert(0, str(path / "src"))
    from fourthgraph.verification.bls12381 import build

    if not Path(build.__file__).resolve().is_relative_to(path / "src"):
        raise ValueError("the loaded 4thGraph verifier is from another checkout")
    return path


def proof_packets(layout):
    """Packet widths for two 128-bit inputs, excluding the public packet."""
    from fourthgraph.verification.bls12381.affine_witness import slope_packet_bytes
    from fourthgraph.verification.bls12381.verifier import AFFINE_BYTES, PACKET_BYTES

    if layout in ("projective", "projective-blocks"):
        return (PACKET_BYTES + AFFINE_BYTES,)
    if layout == "projective-cofactor":
        from fourthgraph.verification.bls12381.verifier import G1_PREIMAGE_BYTES

        return (PACKET_BYTES + AFFINE_BYTES + G1_PREIMAGE_BYTES,)
    if layout == "affine-inline":
        # Two fixed-base terms of 128 bits each, grouped in two-bit windows.
        return slope_packet_bytes(PUBLIC_BITS), PACKET_BYTES
    if layout in AFFINE_RELEASES:
        from fourthgraph.compiler.curve_windows import signed_radix4

        windows_per_term = sum(1 for _ in signed_radix4((1 << PUBLIC_BITS) - 1))
        return slope_packet_bytes(2 * windows_per_term), PACKET_BYTES
    raise ValueError(f"unknown 4thGraph verifier layout {layout}")


def proof_wire_bytes(layout):
    return sum(len(push(bytes(size))) for size in proof_packets(layout))


def _coordinates(point):
    if point is None:
        return ["0", "1", "0"]
    if isinstance(point[0], tuple):
        return [list(map(str, limb)) for limb in (*point, (1, 0))]
    return list(map(str, (*point, 1)))


class Verifier:
    """Compile the selected upstream Forth and adapt the repository's validated key and proof."""

    def __init__(self, checkout, layout, key):
        if layout not in LAYOUTS:
            raise ValueError(f"unknown 4thGraph verifier layout {layout}")
        if len(key.ic) != 3 or any(point is None for point in key.ic[1:]):
            raise ValueError("expected two finite public input bases")
        self.checkout = load_checkout(checkout)
        self.revision = checkout_revision(self.checkout)
        if layout == "affine-inline" and self.revision != REVISION:
            raise ValueError("the pinned CCTP affine layout requires v0.7")
        if layout in AFFINE_RELEASES and self.revision not in AFFINE_RELEASES[layout][1]:
            raise ValueError(f"{layout} requires its pinned 4thGraph source")
        if layout == "projective-cofactor" and self.revision not in (CLOUD_COFACTOR_REVISION, *V014_COFACTOR_REVISIONS):
            raise ValueError("projective-cofactor requires a pinned cofactor compiler")
        if layout == "projective-blocks" and self.revision not in BLOCKS_REVISIONS:
            raise ValueError("the fixed field blocks require a pinned compiler branch")
        self.layout = layout
        self.key = key

    @cached_property
    def sources(self):
        from fourthgraph.verification.bls12381.verifier import Dynamic

        return (Dynamic(PUBLIC_BITS),) * 2

    @cached_property
    def compiler(self):
        from fourthgraph.verification.bls12381.build import ForthVerifier

        if self.revision in MODULAR_REVISIONS:
            project = self.checkout / "projects/groth16-bls12-381"
            source = project / "forth/verifier.fth"
        else:
            project = self.checkout / "projects/groth16-verifier"
            entry = "verifier.fth" if self.revision == CLOUD_COFACTOR_REVISION else "experiments/high-level/verifier.fth"
            source = project / entry
        layout = self.layout
        options = {}
        cofactor_release = layout == "projective-cofactor" and self.revision in V014_COFACTOR_REVISIONS
        if cofactor_release or layout in ("affine-inline", "projective-blocks", *AFFINE_RELEASES):
            from fourthgraph.verification.bls12381.build import ArithmeticPlan

        if cofactor_release:
            report = json.loads((project / "versions/v0.14.0/replay-plan-projective-cofactor.json").read_text())
            options["plan"] = ArithmeticPlan(**report["script_eras"]["chronicle"]["arithmetic_plan"])
        elif layout == "affine-inline":
            report = json.loads((project / "versions/v0.7.0/measurements.json").read_text())
            options["plan"] = ArithmeticPlan(**report["rounds"][report["selected_round"]]["eras"]["chronicle"]["selected_plan"])
        elif layout in AFFINE_RELEASES:
            version, _ = AFFINE_RELEASES[layout]
            report = json.loads((project / "versions" / version / "replay-plan.json").read_text())
            options["plan"] = ArithmeticPlan(**report["script_eras"]["chronicle"]["arithmetic_plan"])
            layout = "affine-inline"
        elif layout == "projective-blocks":
            plan = {"projective_schedule": "field-blocks-direct"}
            if self.revision in (V012_BLOCKS_REVISION, V013_BLOCKS_REVISION):
                plan["g1_reductions"] = "paired-doubles"
            if self.revision == V013_BLOCKS_REVISION:
                plan.update(g1_z_batch=8, compact_booleans=True)
            options["plan"] = ArithmeticPlan(**plan)
            layout = "projective"
        key = self.key
        artifact = {"protocol": "groth16", "curve": "bls12381", "nPublic": 2,
                    "vk_alpha_1": _coordinates(key.alpha), "vk_beta_2": _coordinates(key.beta),
                    "vk_gamma_2": _coordinates(key.gamma), "vk_delta_2": _coordinates(key.delta),
                    "IC": [_coordinates(point) for point in key.ic]}
        return ForthVerifier(json.dumps(artifact), source.read_bytes(), source_path=source, entry="verify-proof",
                             witness_layout=layout, script_era="chronicle", **options)

    @cached_property
    def script(self):
        return self.compiler.compile(self.sources)

    def witness(self, public, proof):
        from fourthgraph.verification.bls12381.verifier import public_packet

        artifact = {"protocol": "groth16", "curve": "bls12381", "pi_a": _coordinates(proof.a),
                    "pi_b": _coordinates(proof.b), "pi_c": _coordinates(proof.c)}
        witness = self.compiler.witness(public, json.dumps(artifact), sources=self.sources)
        packet = push(public_packet(self.sources, public))
        if not witness.endswith(packet):
            raise ValueError("unexpected public payload in the 4thGraph witness")
        prefix = witness[:-len(packet)]
        if len(prefix) != proof_wire_bytes(self.layout):
            raise ValueError("unexpected 4thGraph proof width")
        return prefix
