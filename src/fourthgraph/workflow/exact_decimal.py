"""Display exact, bounded algebraic components without floating point.

This is a presentation boundary, not a solver or a proof checker.  The
caller supplies an exact comparison with any rational threshold.  In
particular, rounded text must never be used as an exact solution witness.
"""

from fractions import Fraction


def _fraction(value):
    if type(value) is int or isinstance(value, Fraction):
        return Fraction(value)
    raise TypeError('exact rational integer or Fraction required')


def _sign(value):
    return (value > 0) - (value < 0)


def _one_radical_sign(constant, coefficient, radicand):
    """Sign of constant + coefficient * sqrt(radicand), with exact rationals."""
    c_sign = _sign(constant)
    r_sign = _sign(coefficient) if radicand else 0
    if not c_sign or not r_sign:
        return c_sign or r_sign
    if c_sign == r_sign:
        return c_sign
    comparison = _sign(constant * constant - coefficient * coefficient * radicand)
    return c_sign * comparison


def compare_radical_sum(constant, terms, threshold):
    """Compare ``constant + sum(c*sqrt(d))`` with a rational threshold.

    At most two radicals with nonnegative rational radicands are accepted.
    Sign-aware squaring makes equality, cancellation, and ties exact, even
    when the two radicals have different representations of the same number.
    """
    constant, threshold = _fraction(constant), _fraction(threshold)
    terms = tuple((_fraction(c), _fraction(d)) for c, d in terms)
    if len(terms) > 2 or any(d < 0 for _, d in terms):
        raise ValueError('at most two nonnegative rational radicands required')
    terms = tuple((c, d) for c, d in terms if c and d)
    value = constant - threshold
    if not terms:
        return _sign(value)
    c1, d1 = terms[0]
    if len(terms) == 1:
        return _one_radical_sign(value, c1, d1)
    c2, d2 = terms[1]
    u_sign = _one_radical_sign(value, c1, d1)
    v_sign = _sign(c2)
    if not u_sign:
        return v_sign
    if u_sign == v_sign:
        return u_sign
    # Opposite signs: compare squared magnitudes, retaining the first
    # radical in u^2 - v^2.  Equality means the original sum is zero.
    diff_sign = _one_radical_sign(value * value + c1 * c1 * d1 - c2 * c2 * d2,
                                  2 * value * c1, d1)
    return u_sign * diff_sign


def _power_of_ten(exponent):
    return Fraction(10 ** exponent) if exponent >= 0 else Fraction(1, 10 ** -exponent)


def format_significant(compare):
    """Return 10 significant decimal digits, nearest with ties to even.

    ``compare(q)`` must exactly compare the represented real value with the
    rational Fraction ``q`` and return -1, 0, or 1.  The output is normalized
    scientific notation with a decimal exponent in [-99, 99].  Zero has its
    own representation.  Range applies after rounding, so a value just below
    1e-99 may round into range and a value below 1e100 may round out of it.
    The callback is trusted by this display function and does not validate a
    certificate or claim that a value is a root.
    """
    sign = compare(Fraction(0))
    if type(sign) is not int or sign not in (-1, 0, 1):
        raise ValueError('exact comparison must return -1, 0, or 1')
    if not sign:
        return {'status': 'ok', 'text': '0'}

    def abs_compare(q):
        result = compare(q if sign > 0 else -q)
        if type(result) is not int or result not in (-1, 0, 1):
            raise ValueError('exact comparison must return -1, 0, or 1')
        return result if sign > 0 else -result

    if abs_compare(_power_of_ten(-100)) < 0:
        return {'status': 'out_of_range', 'direction': 'underflow'}
    if abs_compare(_power_of_ten(100)) >= 0:
        return {'status': 'out_of_range', 'direction': 'overflow'}
    # The possible -100 exponent must be rounded before the range check.
    exponent = -100
    for candidate in range(-99, 101):
        if abs_compare(_power_of_ten(candidate)) < 0:
            break
        exponent = candidate

    unit = _power_of_ten(exponent - 9)
    low, high = 1_000_000_000, 10_000_000_000
    while low + 1 < high:
        middle = (low + high) // 2
        if abs_compare(middle * unit) >= 0:
            low = middle
        else:
            high = middle
    middle_cmp = abs_compare(Fraction(2 * low + 1, 2) * unit)
    if middle_cmp > 0 or (middle_cmp == 0 and low % 2):
        low += 1
    if low == 10_000_000_000:
        low = 1_000_000_000
        exponent += 1
    if exponent < -99:
        return {'status': 'out_of_range', 'direction': 'underflow'}
    if exponent > 99:
        return {'status': 'out_of_range', 'direction': 'overflow'}
    prefix = '-' if sign < 0 else ''
    return {'status': 'ok', 'text': f'{prefix}{low // 1_000_000_000}.{low % 1_000_000_000:09d}e{exponent:+03d}'}


def format_coordinate(coefficients, radicands):
    """Display two shared radical basis terms, component by component.

    A negative rational radicand denotes the principal root
    ``i*sqrt(abs(radicand))``. Both arguments must contain two exact
    rational values. Each component can independently be outside the
    supported display exponent range.
    """
    coefficients = tuple(_fraction(c) for c in coefficients)
    radicands = tuple(_fraction(d) for d in radicands)
    if len(coefficients) != 2 or len(radicands) != 2:
        raise ValueError('exactly two coefficients and radicands required')
    real = tuple((c, d) for c, d in zip(coefficients, radicands) if d > 0)
    imaginary = tuple((c, -d) for c, d in zip(coefficients, radicands) if d < 0)
    return {name: format_significant(lambda q, terms=terms: compare_radical_sum(0, terms, q))
            for name, terms in (('real', real), ('imaginary', imaginary))}
