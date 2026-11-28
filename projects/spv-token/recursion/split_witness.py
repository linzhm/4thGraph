"""Python witness assignments for the standard 1→2 Circom profile, using Metal SHA traces."""

from array import array
from hashlib import sha256
from pathlib import Path
import re
from struct import iter_unpack, pack
from time import perf_counter

import wgpu

from field import R
from parent_prefix import INITIAL, MASK, ROUND
from shared.transaction import hash256
from statement import TRANSFER_DOMAIN


def sha_traces(device, pipeline, messages, *, checkpoints=None, complete_blocks=False):
    """Compute SHA working-state wires for messages or unpadded complete blocks."""
    words, spans = array("I"), array("I")
    states = array("I", ROUND)
    if checkpoints is None:
        checkpoints = [(INITIAL, 0)] * len(messages)
    for data, (state, processed) in zip(messages, checkpoints, strict=True):
        if len(state) != 8 or processed < 0 or processed % 64:
            raise ValueError("invalid SHA-256 checkpoint")
        if complete_blocks:
            if not data or len(data) % 64:
                raise ValueError("expected complete unpadded SHA-256 blocks")
            padded = data
        else:
            size = processed + len(data)
            padded = data + b"\x80" + bytes((55 - size) % 64) + pack(">Q", 8 * size)
        start = len(words) // 16
        words.extend(word for word, in iter_unpack(">I", padded))
        spans.extend((start, len(words) // 16))
        states.extend(state)
    storage = wgpu.BufferUsage.STORAGE
    source = [device.create_buffer_with_data(data=data, usage=storage)
              for data in (words, spans, states)]
    trace = device.create_buffer(size=4 * 584 * (len(words) // 16), usage=storage | wgpu.BufferUsage.COPY_SRC)
    bindings = device.create_bind_group(layout=pipeline.get_bind_group_layout(0), entries=[
        {"binding": i, "resource": {"buffer": buf, "offset": 0, "size": buf.size}}
        for i, buf in enumerate((*source, trace))])
    encoder = device.create_command_encoder()
    compute = encoder.begin_compute_pass()
    compute.set_pipeline(pipeline)
    compute.set_bind_group(0, bindings)
    compute.dispatch_workgroups(len(messages))
    compute.end()
    device.queue.submit([encoder.finish()])
    values = device.queue.read_buffer(trace).cast("I")
    return [[values[584*i:584*(i+1)] for i in range(start, end)]
            for start, end in zip(spans[::2], spans[1::2], strict=True)]


class SplitLayout:
    """Reusable Circom O1 wire order and Metal pipelines for a fixed split circuit."""

    def __init__(self, sym, device):
        self.device = device
        module = device.create_shader_module(code=Path(__file__).with_suffix(".wgsl").read_text())
        self.sha_pipeline, self.bits_pipeline = (
            device.create_compute_pipeline(layout="auto", compute={"module": module, "entry_point": entry})
            for entry in ("sha_trace", "expand_wires"))
        self.direct = {}
        self.groups = {}
        # The SHA and Unsigned templates declare these bit-valued arrays.
        bit_array = re.compile(r"\.(?:bits(?:\[\d+\])*|wb\[\d+\]|choose\[\d+\]|"
                               r"xorAB\[\d+\]|majority\[\d+\]|first|result)$")
        descriptors = array("I", [0])
        with sym.open() as stream:
            for line in stream:
                _, wire, _, name = line.rstrip().split(",", 3)
                index = int(wire)
                if index == -1:
                    continue
                if index != len(descriptors):
                    raise ValueError("expected consecutive Circom O1 witness indices")
                descriptor = 0
                group, bracket, last = name.rpartition("[")
                if bracket and bit_array.search(group):
                    bit = int(last[:-1])
                    if not 0 <= bit < 64:
                        raise ValueError("bit wire exceeds the split circuit's word width")
                    word = self.groups.setdefault(group, len(self.groups))
                    descriptor = 1 + 64 * word + bit
                else:
                    self.direct[name] = index
                descriptors.append(descriptor)
        self.count = len(descriptors)
        self.bit_count = self.count - 1 - len(self.direct)
        self.plan = device.create_buffer_with_data(data=descriptors, usage=wgpu.BufferUsage.STORAGE)


class WireAssignments:
    def __init__(self, layout):
        self.layout = layout
        self.direct = {0: 1}
        self.words = [None] * len(layout.groups)

    def put(self, name, value):
        if (index := self.layout.direct.get(name)) is not None:
            self.direct[index] = value

    def vector(self, name, items):
        for i, item in enumerate(items):
            self.put(f"{name}[{i}]", item)

    def bits(self, name, value, width):
        if (word := self.layout.groups.get(name)) is not None:
            self.words[word] = value & ((1 << width) - 1)

    def finish(self):
        layout = self.layout
        if len(self.direct) != len(layout.direct) + 1:
            missing = next(name for name, i in layout.direct.items() if i not in self.direct)
            raise ValueError(f"unsupported Circom wire {missing}")
        if None in self.words:
            missing = next(name for name, i in layout.groups.items() if self.words[i] is None)
            raise ValueError(f"unsupported Circom bit group {missing}")
        device = layout.device
        words = device.create_buffer_with_data(data=array("Q", self.words), usage=wgpu.BufferUsage.STORAGE)
        result = device.create_buffer(size=4 * layout.count, usage=wgpu.BufferUsage.STORAGE | wgpu.BufferUsage.COPY_SRC)
        bind = device.create_bind_group(layout=layout.bits_pipeline.get_bind_group_layout(0), entries=[
            {"binding": i, "resource": {"buffer": buf, "offset": 0, "size": buf.size}}
            for i, buf in enumerate((layout.plan, words, result))])
        encoder = device.create_command_encoder()
        compute = encoder.begin_compute_pass()
        compute.set_pipeline(layout.bits_pipeline)
        compute.set_bind_group(0, bind)
        groups = (layout.count + 127) // 128
        axis_limit = device.limits["max-compute-workgroups-per-dimension"]
        rows = (groups + axis_limit - 1) // axis_limit
        compute.dispatch_workgroups((groups + rows - 1) // rows, rows)
        compute.end()
        device.queue.submit([encoder.finish()])
        values = device.queue.read_buffer(result).cast("I").tolist()
        for index, value in self.direct.items():
            values[index] = value
        return values


def sigma(wires, name, x, a, b, c, *, shift=False):
    def rotate(n):
        return ((x >> n) | (x << (32 - n))) & MASK
    first = rotate(a) ^ rotate(b)
    result = first ^ (x >> c if shift else rotate(c))
    wires.bits(name + ".first", first, 32)
    wires.bits(name + ".result", result, 32)
    wires.put(name + ".value", result)
    return result


def word_add(wires, name, terms, width):
    total = sum(terms)
    wires.vector(name + ".words", terms)
    wires.put(name + ".packed.value", total)
    wires.bits(name + ".packed.bits", total, width)
    wires.bits(name + ".bits", total, 32)
    wires.put(name + ".value", total & MASK)


def sha_wires(wires, name, data, blocks, *, expected_digest=None):
    wires.vector(name + ".data", data)
    for i, value in enumerate(data):
        wires.bits(f"{name}.bytes[{i}].bits", value, 8)
    for block_index, trace in enumerate(blocks):
        base = f"{name}.rounds[{block_index}]"
        schedule, states = trace[:64], trace[64:]
        wires.vector(base + ".initial", states[:8])
        for i, word in enumerate(schedule):
            wires.put(f"{base}.w[{i}]", word)
            wires.bits(f"{base}.wb[{i}]", word, 32)
            if i < 16:
                wires.vector(f"{base}.block[{i}]", ((word >> bit) & 1 for bit in range(32)))
            else:
                s0 = sigma(wires, f"{base}.schedule0[{i-16}]", schedule[i-15], 7, 18, 3, shift=True)
                s1 = sigma(wires, f"{base}.schedule1[{i-16}]", schedule[i-2], 17, 19, 10, shift=True)
                word_add(wires, f"{base}.schedule[{i-16}]", (s0, s1, schedule[i-7], schedule[i-16]), 34)
        for i in range(65):
            state = states[8*i:8*(i+1)]
            wires.vector(f"{base}.v[{i}]", state)
            for j, value in enumerate(state):
                wires.bits(f"{base}.bits[{i}][{j}]", value, 32)
            if i < 64:
                a, b, c, d, e, f, g, h = state
                sa = sigma(wires, f"{base}.sigmaA[{i}]", a, 2, 13, 22)
                se = sigma(wires, f"{base}.sigmaE[{i}]", e, 6, 11, 25)
                choose, majority = g ^ (e & (f ^ g)), (a & b) ^ (a & c) ^ (b & c)
                wires.bits(f"{base}.choose[{i}]", choose, 32)
                wires.bits(f"{base}.majority[{i}]", majority, 32)
                wires.bits(f"{base}.xorAB[{i}]", a ^ b, 32)
                t1 = h + se + choose + ROUND[i] + schedule[i]
                word_add(wires, f"{base}.addA[{i}]", (t1, sa, majority), 35)
                word_add(wires, f"{base}.addE[{i}]", (t1, d), 35)
        result = []
        for j, (initial, final) in enumerate(zip(states[:8], states[-8:], strict=True)):
            word_add(wires, f"{base}.accumulated[{j}]", (initial, final), 33)
            result.append((initial + final) & MASK)
        wires.vector(base + ".state", result)
    digest = pack(">8I", *result)
    if digest != (sha256(data).digest() if expected_digest is None else expected_digest):
        raise ValueError("Metal SHA trace disagrees with the message digest")
    for i, word in enumerate(result):
        wires.bits(f"{name}.words[{i}].bits", word, 32)
    wires.vector(name + ".digest", digest)


def slots(wires, group, rows, first):
    total = 0
    for i, row in enumerate(rows):
        index, quantity = int.from_bytes(row[:4], "little"), int.from_bytes(row[4:], "little")
        if len(row) != 12 or index < first or not quantity:
            raise ValueError("invalid transfer slot")
        wires.put(f"{group}.index[{i}]", index)
        wires.put(f"{group}.quantity[{i}]", quantity)
        wires.put(f"{group}.inverse[{i}]", pow(quantity, -1, R))
        wires.put(f"{group}.ordered[{i}].value", index - first)
        wires.bits(f"{group}.ordered[{i}].bits", index - first, 32)
        total += quantity
        first = index + 1
    wires.put(group + ".total", total)
    return total


def split_witness(layout, signals, *, joint=False):
    wires = WireAssignments(layout)
    base = "main.split" if joint else "main"
    prefix, preimage = bytes(signals["prefix"]), bytes(signals["preimage"])
    ins, outs = [bytes(row) for row in signals["inputSlots"]], [bytes(row) for row in signals["outputSlots"]]
    if (len(prefix), len(preimage), len(ins), len(outs), preimage[-4:]) != (64, 192, 1, 2, b"A\0\0\0"):
        raise ValueError("expected a 1-to-2 split with its ForkID preimage")
    wire = TRANSFER_DOMAIN + prefix + hash256(preimage) + pack("<H", 1) + b"".join(ins) + pack("<H", 2) + b"".join(outs)
    digest = hash256(wire)
    hi, lo = int.from_bytes(digest[:16], "big"), int.from_bytes(digest[16:], "big")
    if (hi, lo) != (int(signals["digestHigh"]), int(signals["digestLow"])):
        raise ValueError("split public digest differs from the transaction statement")
    wires.put("main.digestHigh", hi)
    wires.put("main.digestLow", lo)
    if joint:
        a, b = int(signals["a"]), int(signals["b"])
        if (a * b - hi + lo) % R:
            raise ValueError("invalid joint multiplication witness")
        wires.put("main.a", a % R)
        wires.put("main.b", b % R)
    for name, data in (("prefix", prefix), ("preimage", preimage), ("inputSlots[0]", ins[0]),
                       ("outputSlots[0]", outs[0]), ("outputSlots[1]", outs[1])):
        wires.vector("main." + name, data)
    total = slots(wires, base + ".incoming", ins, 1)
    if total >= 1 << 64 or total != slots(wires, base + ".outgoing", outs, 0):
        raise ValueError("split does not conserve the token quantity")
    wires.bits(base + ".total.bits", total, 64)
    messages = [preimage, sha256(preimage).digest(), wire, sha256(wire).digest()]
    started = perf_counter()
    traces = sha_traces(layout.device, layout.sha_pipeline, messages)
    gpu_seconds = perf_counter() - started
    for name, data, trace in zip(("txDigest.first", "txDigest.second", "commitment.first", "commitment.second"),
                                 messages, traces, strict=True):
        sha_wires(wires, base + "." + name, data, trace)
    for name, data in (("txDigest", preimage), ("commitment", wire)):
        wires.vector(f"{base}.{name}.data", data)
        wires.vector(f"{base}.{name}.digest", hash256(data))
    started = perf_counter()
    values = wires.finish()
    return values, {"gpu_sha_trace_seconds": gpu_seconds, "gpu_sha_blocks": sum(map(len, traces)),
                    "gpu_bit_wires": layout.bit_count, "gpu_bit_expansion_seconds": perf_counter() - started}


def smoke_witness(hi, lo):
    # toolchain_smoke.circom, Circom O1: one, two public inputs, a, b, product.
    difference = (hi - lo) % R
    return [1, hi, lo, 1, difference, difference]
