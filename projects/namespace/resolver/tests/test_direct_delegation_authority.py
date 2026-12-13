"""The effective authorizing Lease is selected at the exact child OPEN position."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python")]

from yns_direct_fixed_source import VerifiedDirectLease, _LeaseHead


def _head(height, position, zone, expiry):
    return _LeaseHead(SimpleNamespace(position=(height, position)), b"o" * 20, zone, expiry)


class DelegationAuthorizationPositionTests(unittest.TestCase):
    def test_earlier_same_block_update_authorizes_the_open(self):
        old_zone, grant_zone = b"a" * 32, b"b" * 32
        lease = VerifiedDirectLease(None,
                                    (_head(120, 1, old_zone, 130), _head(124, 2, grant_zone, 130)),
                                    b"r" * 32, (115, 1), ())
        self.assertEqual(lease.zone_before((124, 1)), old_zone.hex())
        self.assertEqual(lease.zone_before((124, 2)), old_zone.hex())
        self.assertEqual(lease.zone_before((124, 3)), grant_zone.hex())

    def test_later_renewal_does_not_restore_historical_liveness(self):
        zone = b"a" * 32
        lease = VerifiedDirectLease(None, (_head(120, 1, zone, 130), _head(130, 3, zone, 140)),
                                    b"r" * 32, (115, 1), ())
        with self.assertRaisesRegex(ValueError, "expired at child OPEN"):
            lease.zone_before((130, 2))
        self.assertEqual(lease.zone_before((130, 4)), zone.hex())

    def test_parent_must_be_delivered_before_the_child_opens(self):
        lease = VerifiedDirectLease(None, (_head(120, 1, b"a" * 32, 130),),
                                    b"r" * 32, (115, 1), ())
        with self.assertRaisesRegex(ValueError, "not been delivered before child OPEN"):
            lease.zone_before((120, 1))


if __name__ == "__main__":
    unittest.main()
