"""Check that the host fixes the lookup destination and CA before discovery."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fourthgraph" / "namespace"))
from bsv_signed_overlay_client import operator_overlay_lookup


class OperatorOverlayConfigTests(unittest.TestCase):
    def test_origin_maps_to_locally_configured_transport(self):
        first, second = "https://first.yns.test", "https://second.yns.test"
        sources = {
            first: "http://127.0.0.1:1234",
            second: {"endpoint": "https://localhost:1235", "tls_ca": "second-ca.pem"},
        }
        question = {"service": "ls_yns_index", "query": {"origin": "https://unlisted.yns.test"}}
        reply = {"outputs": []}
        with TemporaryDirectory() as directory:
            send = operator_overlay_lookup(sources, directory=directory)
            sources[second]["endpoint"] = "https://replacement.yns.test"
            ca = Path(directory).resolve() / "second-ca.pem"
            with patch("bsv_signed_overlay_client._sdk_lookup", Mock(return_value=reply)) as sdk:
                self.assertEqual(send(first, question), reply)
                sdk.assert_called_once_with("http://127.0.0.1:1234", question, tls_ca=None)
                sdk.reset_mock()
                self.assertEqual(send(second, question), reply)
                sdk.assert_called_once_with("https://localhost:1235", question, tls_ca=ca)
                with self.assertRaises(KeyError):
                    send(question["query"]["origin"], question)
                self.assertEqual(sdk.call_count, 1)

    def test_configuration_requires_explicit_trust_and_loopback_for_http(self):
        origin = "https://proof.yns.test"
        invalid = [
            {},
            {"http://proof.yns.test": "http://127.0.0.1:1234"},
            {origin: "http://192.0.2.1:1234"},
            {origin: "http://127.0.0.1:99999"},
            {origin: "https://proof.yns.test"},
            {origin: {"endpoint": "http://proof.yns.test", "tls_ca": "ca.pem"}},
            {origin: {"endpoint": "https://proof.yns.test"}},
            {origin: {"endpoint": "https://proof.yns.test", "tls_ca": ""}},
        ]
        for config in invalid:
            with self.subTest(config=config), self.assertRaises(ValueError):
                operator_overlay_lookup(config, directory=".")
