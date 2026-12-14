"""Synthetic eligibility only. Never simulate settlement of historical burns."""

import unittest

from cctp_archive_depth import check_depth, observe
from shared.transaction import hash256
from spv_payment import RegtestHeaderChain
import test_spv_payment as fixture


class Depth(unittest.TestCase):
    def test_archive_observation_only(self):
        rows = observe()
        self.assertEqual([(r["units"], r["height"], r["tip_height"], r["archive_confirmations"])
                          for r in rows.values()], [(300, 138, 139, 2), (125, 142, 143, 2)])
        self.assertTrue(all(r["live_finality"] is None for r in rows.values()))

    def test_fixture_gate(self):
        case = fixture.SpvPaymentTest()
        case.setUp()
        tip = fixture.child_header(case.chain.headers[-1], bytes(32))
        selected = RegtestHeaderChain((*case.chain.headers, tip))
        released = []

        def simulate(chain, packet, checkpoint, output=case.payment.outputs[0]):
            check_depth(chain, packet, selected_tip=checkpoint, expected_txid=case.payment.txid(),
                        vout=0, expected_output=output, minimum=2)
            event = (case.payment.txid(), 0)
            if event not in released:
                released.append(event)

        pin = hash256(tip)[::-1].hex()
        early = hash256(case.chain.headers[-1])[::-1].hex()
        with self.assertRaisesRegex(ValueError, "missing inclusion"):
            simulate(selected, None, pin)
        with self.assertRaisesRegex(ValueError, "insufficient confirmations"):
            simulate(case.chain, case.payment_packet, early)
        with self.assertRaisesRegex(ValueError, "unselected tip"):
            simulate(selected, case.payment_packet, early)
        with self.assertRaisesRegex(ValueError, "different settlement"):
            simulate(selected, case.payment_packet, pin, case.parent.outputs[0])
        fork_tip = fixture.child_header(fixture.GENESIS, bytes(32))
        fork = RegtestHeaderChain((fixture.GENESIS, fork_tip))
        with self.assertRaisesRegex(ValueError, "outside the adopted"):
            simulate(fork, case.payment_packet, hash256(fork_tip)[::-1].hex())
        self.assertFalse(released)
        for _ in range(2):
            simulate(selected, case.payment_packet, pin)
        self.assertEqual(len(released), 1)


if __name__ == "__main__":
    unittest.main()
