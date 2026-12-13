"""Wallet-client fixture tests, independent of Script compilation and real signing."""
from pathlib import Path
import unittest

from sdk.python.client import Client, Prevout, WalletClient

ARITY_BRIDGE = Path(__file__).with_name("arity_bridge.py")


class WalletBridgeTests(unittest.TestCase):
    def test_signer_arity(self):
        def legacy(project, signer):
            return Client(project, bridge=ARITY_BRIDGE).sign_spend(b"", b"", 0, b"", signer)

        def wallet(project, signer):
            return WalletClient(project, bridge=ARITY_BRIDGE).sign_input(
                b"", 0, Prevout("", 0, 0, b""), b"", signer)

        for mode in ("missing", "0", "1", "2", "3"):
            for send in (legacy, wallet):
                with self.subTest(mode=mode, client=send.__name__):
                    calls = []

                    def signer(*args):
                        calls.append(args)
                        return b"\x02"

                    if mode in ("1", "2"):
                        self.assertEqual(send(f"arity-{mode}", signer), b"\x03")
                        self.assertEqual(len(calls), 1)
                        if send is legacy:
                            self.assertEqual(calls[0], (b"\x01",) * int(mode))
                        else:
                            request, = calls[0]
                            self.assertEqual(request.payload, b"\x01")
                            self.assertEqual(request.user_id, b"\x01" if mode == "2" else None)
                    else:
                        with self.assertRaisesRegex(ValueError, "invalid signing request arguments"):
                            send(f"arity-{mode}", signer)
                        self.assertEqual(calls, [])
