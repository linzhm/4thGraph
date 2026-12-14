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


ROOT = None  # Unique test key outside the character namespace.


def prefix_example(name, fee, weights, eligible):
    """Synthetic exact shares only. Leave missing weights and residuals unresolved."""
    if not weights:
        return {}, fee
    if any(not key or key == name or not name.startswith(key) for key in weights if key is not ROOT):
        raise ValueError("expected strict upstream character prefixes")
    if any(type(w) is not int or w <= 0 for w in weights.values()):
        raise ValueError("expected positive example weights")
    if ROOT not in weights:
        return {}, fee
    total = sum(weights.values())
    if any(fee * w % total for w in weights.values()):
        return {}, fee
    shares = {key: fee * w // total for key, w in weights.items() if key is ROOT or key in eligible}
    return shares, fee - sum(shares.values())


class PrefixOccupancyAccounting(unittest.TestCase):
    def test_root_once_and_two_prefixes_independent_of_bids(self):
        self.assertEqual(67200 + 6 * 66 + 3804, 71400)
        for raises in (0, 1, 7, 31):
            quote = 67200
            for _ in range(raises):
                quote += (quote + 15) // 16
            weights = {ROOT: 2, "a": 5, "ab": 10}
            shares, pending = prefix_example("abc", 17, weights, [ROOT, ROOT, "a", "ab"])
            self.assertEqual(sum(shares.values()), 17)
            self.assertEqual(prefix_example("abc", 17, weights, {"a", "ab"}), (shares, 0))
            self.assertEqual(prefix_example("abc", 17, {"a": 5, "ab": 12}, {"a", "ab"}), ({}, 17))
            self.assertEqual(shares, {ROOT: 2, "a": 5, "ab": 10}, quote)
            # Synthetic accounting units only, independent of quote and leader.
            self.assertEqual(audit_term(17, [17] + [0] * raises, shares.values(), pending, 0), "balanced")

    def test_duplicate_missing_and_delivery_charges(self):
        for charges, delivery in (([17, 17], 0), ([0], 0), ([17], 1), ([0], 17)):
            with self.assertRaises(ValueError):
                audit_term(17, charges, [17], 0, delivery)

    def test_no_eligible_prefix_and_conservation(self):
        self.assertEqual(audit_term(17, [17], [], 17, 0), "unresolved")
        for allocations in ([16], [18], [18, -1]):
            with self.assertRaises(ValueError):
                audit_term(17, [17], allocations, 0, 0)

    def test_bidder_history_cannot_replace_prefix_eligibility(self):
        for key in ("previous-bidder", "abc", "bc"):
            with self.assertRaises(ValueError):
                prefix_example("abc", 17, {key: 1}, {key})

    def test_ineligible_prefix_share_remains_unresolved(self):
        shares, pending = prefix_example("abc", 17, {ROOT: 2, "a": 5, "ab": 10}, {"ab", "previous-bidder"})
        self.assertEqual((shares, pending), ({ROOT: 2, "ab": 10}, 5))
        self.assertEqual(audit_term(17, [17], shares.values(), pending, 0), "unresolved")
        self.assertEqual(prefix_example("abc", 17, {}, set()), ({}, 17))
        self.assertEqual(prefix_example("abc", 17, {ROOT: 1, "a": 1, "ab": 1}, {"a", "ab"}), ({}, 17))
