"""Arithmetic examples for one hypothetical term. No contract or wallet imports."""
import unittest


def audit_term(fee, charges, allocated, pending, settle_charge):
    """Check aggregate conservation only. No choice of payer or recipient."""
    amounts = (fee, *charges, *allocated, pending, settle_charge)
    if any(type(x) is not int or x < 0 for x in amounts) or not fee:
        raise ValueError("expected nonnegative integer satoshis and positive test fee")
    if settle_charge or sum(charges) != fee:
        raise ValueError("expected one term total without delivery surcharge")
    if sum(allocated) + pending != fee:
        raise ValueError("unbalanced occupancy allocation")
    return "unresolved" if pending else "balanced"


class OccupancyAccounting(unittest.TestCase):
    def test_auction_spread_has_no_rent_component(self):
        self.assertEqual(67200 + 6 * 66 + 3804, 71400)
        for raises in (0, 1, 7, 31):
            # Synthetic accounting units only, independent of quote and leader.
            self.assertEqual(audit_term(17, [17] + [0] * raises, [5, 12], 0, 0), "balanced")

    def test_duplicate_missing_and_delivery_charges(self):
        for charges, delivery in (([17, 17], 0), ([0], 0), ([17], 1), ([0], 17)):
            with self.assertRaises(ValueError):
                audit_term(17, charges, [17], 0, delivery)

    def test_no_recipient_and_conservation(self):
        self.assertEqual(audit_term(17, [17], [], 17, 0), "unresolved")
        for allocations in ([16], [18], [18, -1]):
            with self.assertRaises(ValueError):
                audit_term(17, [17], allocations, 0, 0)
