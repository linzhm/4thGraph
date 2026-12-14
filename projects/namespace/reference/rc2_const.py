"""Compile the first real rc2 quotient identity. Input is the serialized packet."""
from rc2_transcript import SOURCE, builder, compile_phases, trusted_profile, const, P

PATH = SOURCE.parent / "rc2-const.fth"
BUS_WIDTH = 3


def identity():
    # SSA slots. Packet at 0, eight live challenge coordinates in reverse order.
    lines = []
    top = 8

    def pick(i, extra=0):
        return f"{top-i+extra} bsv-num op-pick"

    def slot(code):
        nonlocal top
        lines.append(code)
        top += 1
        return top

    def opening(at):
        return tuple(slot(f"{pick(0)} {i} 8 rc2-slice rc2-gold") for i in (at, at+8))

    def binary(i, j, op):
        return slot(f"{pick(i)} {pick(j,1)} {op}")

    def plus(i, j):
        return binary(i, j, "op-add rc2-prime op-mod")

    def times(i, j):
        return binary(i, j, "op-mul rc2-prime op-mod")

    def add(x, y):
        return tuple(plus(a, b) for a, b in zip(x, y))

    def sub(x, y):
        return tuple(binary(a, b, "rc2-minus") for a, b in zip(x, y))

    seven = slot("op-7")

    def mul(x, y):
        a, b = x
        c, d = y
        return plus(times(a,c), times(seven,times(b,d))), plus(times(a,d), times(b,c))

    def recompose(at):
        a, b = opening(at)
        c, d = opening(at+16)
        return plus(a, times(seven,d)), plus(b,c)

    # Bincode lengths and option discriminants for ConstAir only.
    for offset, data in [(130, (2).to_bytes(8,'little')),
                         (170, b'\0\1' + (4).to_bytes(8,'little')),
                         (244, b'\0' + (1).to_bytes(8,'little') + (2).to_bytes(8,'little')),
                         (293, b'\0' + (4).to_bytes(8,'little')),
                         (366, (4).to_bytes(8,'little'))]:
        lines.append(f"{pick(0)} {offset} {len(data)} rc2-slice bytes-hex {data.hex()} bsv-push op-equalverify")

    lookup, beta, alpha, z = (8,7), (6,5), (4,3), (2,1)
    x, y = opening(138), opening(154)
    count, index, vx, vy = map(opening, (180,196,212,228))
    q, acc, frac, nxt = map(recompose, (261,302,334,374))
    terminal = opening(1151799)
    one = slot("op-1"), slot("op-0")
    last = slot(const(pow(0x9d8f2ad78bfed972, P-2, P))), one[1]
    power = z
    for _ in range(10):
        power = mul(power,power)
    van = sub(power,one)
    lines.append(f"{pick(van[0])} {pick(van[1],1)} op-boolor op-verify")
    first_d, last_d = sub(z,one), sub(z,last)
    # First global bus WitnessChecks. Its prefix uses the widest batch payload.
    gamma = beta
    for _ in range(1, BUS_WIDTH):
        gamma = mul(gamma,beta)
    payload = add(mul(add(mul(index,beta),x),beta),y)
    denominator = sub(add(lookup,gamma),payload)
    # Horner order from VerifierConstraintFolder. Clear both selectors'
    # denominators with a common factor after checking Z_H != 0.
    common = mul(first_d,last_d)
    fold = add(mul(sub(x,vx),alpha),sub(y,vy))
    fold = add(mul(fold,alpha),sub(mul(denominator,frac),count))
    fold = add(mul(mul(fold,common),alpha),mul(mul(van,last_d),acc))
    fold = add(mul(fold,alpha),mul(mul(last_d,common),sub(sub(nxt,acc),frac)))
    fold = add(mul(fold,alpha),mul(mul(van,first_d),sub(sub(terminal,acc),frac)))
    for a,b in zip(fold,mul(mul(q,van),common)):
        lines.append(f"{pick(a)} {pick(b,1)} op-numequalverify")
    lines.append(f"{top//2} 0 do op-2drop loop" + (" op-drop" if top%2 else ""))
    code = PATH.read_text() + "\n: rc2-const ( script -- script )\n" + "\n".join(lines) + "\n;\n"
    return builder.ScriptBuilder(code, source_path=PATH).emit("rc2-const", b"")


def compile_identity():
    src = builder.ScriptBuilder.from_file(PATH)
    a,b,c = compile_phases(trusted_profile())
    draw = src.emit("rc2-draw", b"")
    return (bytes(8) + a + src.emit("rc2-draw-lookup", b"") + b + draw + c + draw
            + src.emit("rc2-unpack", b"") + identity())


def compile_claim():
    """Always closed until all other tables and PCS/FRI are authenticated."""
    return builder.ScriptBuilder.from_file(PATH).emit("rc2-transcript-claim", b"", compile_identity())
