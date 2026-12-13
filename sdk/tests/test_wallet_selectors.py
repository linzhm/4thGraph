"""Bridge selector presence, using a passive adapter and no signing."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from sdk.python.bridge import run, run_wallet
from sdk.python.client import Client, WalletClient


class WalletSelectorTests(unittest.TestCase):
    def setUp(self):
        self.adapter = Mock()
        self.adapter.lock.return_value = b"\x51"
        self.adapter.lock_owner.return_value = b"\x51"
        self.adapter.recognize.return_value = {"template": "p2pkh"}

    def wallet(self, operation, request, project="p2pk-p2pkh-baseline"):
        return run_wallet(project, self.adapter, operation, request, {})

    def test_omission_and_zero_are_distinct(self):
        self.assertEqual(self.wallet("createLock", {"publicKey": "01"}), "51")
        self.adapter.lock.assert_called_once_with(b"\x01", None)
        self.assertEqual(self.wallet(
            "createLock", {"publicKey": "01", "valueSats": "0"}, "p2pkh-r1-deferred"), "51")
        self.adapter.lock.assert_called_with(b"\x01", None, 0)
        self.assertEqual(self.wallet("recognizeLock", {"script": "51"})["template"], "p2pkh")
        self.adapter.recognize.assert_called_once_with(b"\x51", None, include_public_key=True)

    def test_present_empty_or_null_never_selects_a_different_owner_or_default(self):
        for malformed in ("", None):
            invalid = (
                ("createLock", {"publicKey": malformed}),
                ("createLock", {"ownerHash160": malformed}),
                ("createLock", {"ownerSha256": malformed}, "p2pkh-p384"),
                ("createLock", {"ownerHash160": "01", "publicKey": malformed}),
                ("createLock", {"publicKey": "01", "template": malformed}),
                ("createLock", {"publicKey": "01", "valueSats": malformed}),
                ("recognizeLock", {"script": "51", "publicKey": malformed}),
                ("recognizeLock", {"script": "51", "valueSats": malformed}),
            )
            for case in invalid:
                with self.subTest(case=case), self.assertRaises(ValueError):
                    self.wallet(*case)
        self.assertFalse(self.adapter.mock_calls)

    def test_legacy_optional_profile_or_expected_key_is_not_an_empty_fallback(self):
        request = dict(protocol=1, project="p2pk-p2pkh-baseline")
        with patch("sdk.python.bridge.adapter_for", return_value=self.adapter):
            self.assertEqual(run(dict(request, operation="lock", request={"publicKey": "01"})), "51")
            self.adapter.lock.assert_called_once_with(b"\x01", None)
            self.adapter.reset_mock()
            for malformed in ("", None):
                with self.subTest(value=malformed):
                    with self.assertRaises(ValueError):
                        run(dict(request, operation="lock", request={"publicKey": "01", "profile": malformed}))
                    with self.assertRaises(ValueError):
                        run(dict(request, operation="recognize", request={"script": "51", "publicKey": malformed}))
        self.assertFalse(self.adapter.mock_calls)


class WalletSelectorSerializationTests(unittest.TestCase):
    def test_real_clients_with_passive_bridge(self):
        bridge = Path(__file__).with_name("selector_bridge.py")
        project = "p2pk-p2pkh-baseline"
        wallet = WalletClient(project, bridge=bridge)
        deferred = WalletClient("p2pkh-r1-deferred", bridge=bridge)
        legacy = Client(project, bridge=bridge)
        self.assertEqual(wallet.create_lock(public_key=b"\x01"), b"\x51")
        self.assertIsNotNone(wallet.recognize(b"\x51"))
        self.assertEqual(deferred.create_lock(public_key=b"\x01", value_sats=0), b"\x52")
        self.assertIsNotNone(deferred.recognize(b"\x52", public_key=b"\x01", value_sats=0))
        empty_template = WalletClient(project, bridge=bridge, template="")
        for call in (
            lambda: empty_template.create_lock(public_key=b"\x01"),
            lambda: wallet.recognize(b"\x51", public_key=b""),
            lambda: wallet.create_lock(public_key=b"", owner_hash160=b"\x00" * 20),
            lambda: legacy.lock(b"\x01", profile=""),
        ):
            with self.assertRaises(ValueError):
                call()
