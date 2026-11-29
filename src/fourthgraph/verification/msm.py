"""Fixed-base Script MSM lowering for short Weierstrass curve backends."""

from dataclasses import dataclass

from fourthgraph.compiler.curve_windows import SignedRadix4Window, double_from_affine_slope, signed_radix4

INFINITY = (0, 1, 0)
MSM_TABLES = ("points", "doubling-slopes", "deferred-doubling-slopes")


@dataclass(frozen=True)
class MsmWindow:
    index: int
    bit: int
    points: tuple
    signed: SignedRadix4Window | None = None


def signed_msm_windows(host, index, base, maximum):
    """Derive trusted fixed points for each low-first window of a bounded scalar."""
    for window, digits in enumerate(signed_radix4(maximum)):
        if digits.maximum_magnitude == 1:
            yield MsmWindow(index, window * 2, (base,), digits)
        else:
            twice = host.add_host(base, base)
            yield MsmWindow(index, window * 2, (base, twice), digits)
            if digits.carry:
                base = host.add_host(twice, twice)


def _double_msm_point(field, host, point, trusted_point, *, defer_reductions):
    _, (_, slope) = host.affine_line(trusted_point, trusted_point, doubling=True)
    # Give the compiler the slope as a shared Script value. A constant-folded
    # square here would materialize a second full-width field literal.
    slope = field.value(slope)
    if defer_reductions:
        # A full public scalar needs at most 256 table doublings. The x
        # recurrence increases by at most one bit per doubling after the
        # slope square, and y uses only a constant times x plus its old value.
        with field.residue_block():
            return double_from_affine_slope(field, point, slope)
    return double_from_affine_slope(field, point, slope)


def signed_msm_points(f, host, scalars, windows, *, table):
    scalars = dict(scalars)
    derive = table != "points"
    defer_reductions = table == "deferred-doubling-slopes"
    bases = {}

    def divmod_script(value, radix):
        return f.op("OP_DIV", value, radix), f.op("OP_MOD", value, radix)

    for window in windows:
        index, points, step = window.index, window.points, window.signed
        shifted = defer_reductions and step.carry
        digit, scalars[index] = step.split(scalars[index], add=f.add, sub=f.sub, divide=divmod_script,
                                          shifted=shifted)
        point = points[0]
        if derive:
            point = bases.get(index)
            if point is None:
                point = tuple(map(f.value, points[0]))
        if len(points) == 2:
            twice = f.op("OP_NUMEQUAL", digit, 3 if shifted else 2)
            doubled = (_double_msm_point(f, host, point, points[0], defer_reductions=defer_reductions)
                       if derive else points[1])
            px, py = (f.select(twice, high, low) for low, high in zip(point, doubled, strict=True))
            if derive and step.carry:
                # The next radix-4 window's base is four times this base.
                bases[index] = _double_msm_point(f, host, doubled, points[1], defer_reductions=defer_reductions)
            if shifted:
                py = f.op("OP_IF OP_NEGATE OP_ENDIF", py, f.op("OP_NOT", digit))
            elif step.carry:
                negative = f.op("OP_LESSTHAN", digit, 0)
                py = f.select(negative, f.sub(0, py), py)
            point = px, py
        yield digit, point, shifted


def choose_point(f, condition, yes, no):
    return tuple(f.select(condition, a, b) for a, b in zip(yes, no, strict=True))


def add_homogeneous_a0(curve, point, affine):
    """Mixed RCB Algorithm 8 for a=0. The inputs must not differ by a point of order two."""
    three_b = 3 * curve.b
    x, y, z = point
    ax, ay = affine
    xx, yy = curve.mul(x, ax), curve.mul(y, ay)
    xy = curve.add(curve.mul(x, ay), curve.mul(y, ax))
    yz = curve.add(curve.mul(z, ay), y)
    xz = curve.add(curve.mul(z, ax), x)
    bz = curve.scale(z, three_b)
    lower, upper = curve.sub(yy, bz), curve.add(yy, bz)
    nx = curve.sub(curve.mul(xy, lower), curve.mul(curve.scale(yz, three_b), xz))
    ny = curve.add(curve.mul(upper, lower), curve.mul(curve.scale(xx, 3 * three_b), xz))
    nz = curve.add(curve.mul(yz, upper), curve.mul(curve.scale(xx, 3), xy))
    return tuple(map(curve.reduce, (nx, ny, nz)))


def require_signed_msm_claim(curve, host, initial, scalars, windows, claim, *, table):
    """Bind an affine claim to a fixed-base MSM with caller-range-checked scalars.

    Both the initial point and the fixed table points lie in the odd-order subgroup.
    The affine encoding of an infinite result is the pair (0, 0).
    """
    field = curve.tower.fp
    acc = INFINITY if initial is None else (*initial, 1)
    for digit, point, shifted in signed_msm_points(field, host, scalars, windows, table=table):
        active = field.op("OP_NUMNOTEQUAL", digit, 1) if shifted else field.op("OP_0NOTEQUAL", digit)
        acc = choose_point(field, active, add_homogeneous_a0(curve, acc, point), acc)

    x, y, z = acc
    gx, gy = claim
    finite = field.nonzero(z)
    dx = field.sub(x, field.mul(gx, z))
    dy = field.sub(y, field.mul(gy, z))
    field.all((field.equal(field.select(finite, dx, gx), 0), field.equal(field.select(finite, dy, gy), 0)))
    return finite
