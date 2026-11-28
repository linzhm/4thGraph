"""Compute a two-limb Groth16 verification-key combination in Bitcoin Script."""

from compiler import Program
from projective import Jacobian
from verifier import Curve, Host, check_point_host

LIMB_BITS = 128
INFINITY = (0, 1, 0)


def _choose(field, condition, yes, no):
    return tuple(field.select(condition, a, b) for a, b in zip(yes, no, strict=True))


def _add_fixed(curve, jacobian, accumulator, point):
    """Complete the mixed Jacobian formula at infinity and when X coordinates match."""
    field = curve.field
    x, y, z = accumulator
    point_x, point_y = point
    z_squared = field.mul(z, z)
    dx = field.sub(field.mul(point_x, z_squared), x)
    dy = field.sub(field.mul(point_y, field.mul(z, z_squared)), y)

    mixed, _ = jacobian.add_mixed(accumulator, point)
    doubled, _ = jacobian.double(accumulator)
    same_x = _choose(field, field.nonzero(dy), INFINITY, doubled)
    finite = _choose(field, field.nonzero(dx), mixed, same_x)
    return _choose(field, field.nonzero(z), finite, jacobian.lift(point))


def verification_key_point(ic, public_inputs):
    """Affine reference for the point consumed by the pairing verifier."""
    ic0, high_base, low_base = ic
    high, low = public_inputs
    if any(type(limb) is not int or not 0 <= limb < 2**LIMB_BITS for limb in (high, low)):
        raise ValueError("expected two unsigned 128-bit public scalars")
    host = Curve(Host())
    result = host.add_host(ic0, host.mul_host(high_base, high))
    return host.add_host(result, host.mul_host(low_base, low))


def public_input_check(ic, *, window_bits=1):
    """Check affine VK_x against two authenticated limbs, with (0, 0) for infinity.

    Initial stack, bottom to top: claimed y, claimed x, high limb, low limb.
    This standalone predicate leaves one truth value.
    """
    field = Program()
    low, high, claimed_x, claimed_y = (field.wire_field() for _ in range(4))
    require_public_input_point(field, ic, high, low, claimed_x, claimed_y, window_bits=window_bits)
    return field.compile()[0]


def require_public_input_point(field, ic, high, low, claimed_x, claimed_y, *, window_bits=1):
    ic0, high_base, low_base = ic
    return require_affine_msm(
        field, ic0, ((high, high_base, LIMB_BITS), (low, low_base, LIMB_BITS)), claimed_x, claimed_y,
        window_bits=window_bits,
    )


def _point_for_window(field, host, base, digit, width):
    """Select a fixed-base multiple by bounded digit. Zero selects base as a dummy."""
    multiples = [base, base]
    for _ in range(2, 1 << width):
        multiples.append(host.add_host(multiples[-1], base))
    while len(multiples) > 1:
        quotient = field.divide(digit, 2) if len(multiples) > 2 else 0
        bit = field.sub(digit, field.mul(quotient, 2))
        multiples = [_choose(field, bit, odd, even)
                     for even, odd in zip(multiples[::2], multiples[1::2], strict=True)]
        digit = quotient
    return multiples[0]


def _add_windowed_term(field, curve, jacobian, host, accumulator, scalar, base, width, window_bits):
    for offset in range(0, width, window_bits):
        take = min(window_bits, width - offset)
        continued = offset + take < width
        quotient = field.divide(scalar, 1 << take) if continued else 0
        digit = field.sub(scalar, field.mul(quotient, 1 << take))
        point = _point_for_window(field, host, base, digit, take)
        added = _add_fixed(curve, jacobian, accumulator, point)
        enabled = digit if take == 1 else field.nonzero(digit)
        accumulator = _choose(field, enabled, added, accumulator)
        scalar = quotient
        if continued:
            for _ in range(take):
                base = host.add_host(base, base)
    return accumulator


def require_affine_msm(field, constant, terms, claimed_x, claimed_y, *, checked_offset=None, window_bits=1):
    """Check a bounded fixed-base sum with an optional already authenticated G1 offset."""
    if type(window_bits) is not int or window_bits not in (1, 2, 3):
        raise ValueError("expected a fixed-base MSM window of 1, 2 or 3 bits")
    for point in (constant, *(base for _, base, _ in terms)):
        if point is not None:
            check_point_host(point)
    for scalar, _, width in terms:
        field.require(field.less_than(scalar, 2**width))
    curve = Curve(field)
    jacobian = Jacobian(curve)
    host = Curve(Host())
    if checked_offset is None:
        accumulator = INFINITY if constant is None else jacobian.lift(constant)
    else:
        accumulator = jacobian.lift(checked_offset)
        if constant is not None:
            accumulator = _add_fixed(curve, jacobian, accumulator, constant)
    for scalar, base, width in terms:
        if base is None:
            continue
        accumulator = _add_windowed_term(field, curve, jacobian, host, accumulator, scalar, base, width,
                                         window_bits)

    x, y, z = accumulator
    finite = field.nonzero(z)
    z_squared = field.mul(z, z)
    difference_x = field.sub(x, field.mul(claimed_x, z_squared))
    difference_y = field.sub(y, field.mul(claimed_y, field.mul(z, z_squared)))
    field.zero(field.select(finite, difference_x, claimed_x))
    field.zero(field.select(finite, difference_y, claimed_y))
    return finite


def transaction_verifier_lock(issuance_outpoint, key, *, compact_preimage=False):
    """Authenticate the spending transaction and verify a two-public-input proof."""
    from transfer import compact_verifier_binding, statement_script
    from verifier import locking_script

    body, _, _ = locking_script(
        key, None, projective_g1=True, projective_g2=True, reuse_constants=True,
    )
    prefix = statement_script(issuance_outpoint, compact_preimage=compact_preimage)
    suffix = compact_verifier_binding() if compact_preimage else b""
    return prefix + body + suffix


def transaction_verifier_unlock(statement, transaction, verifier_index, funding, key, proof):
    """Build the proof witness for the current transaction and verifier input."""
    from shared.script import push
    from verifier import unlocking_fields, unlocking_script

    inputs = statement.public_inputs(transaction, verifier_index, funding)
    point = verification_key_point(key.ic, inputs)
    coordinates = point if point is not None else (0, 0)
    proof_data = unlocking_fields(key, inputs, proof, projective_g1=True, projective_g2=True)
    preimage = statement.preimage(transaction, verifier_index, funding)
    return unlocking_script((*coordinates, *proof_data)) + push(preimage)
