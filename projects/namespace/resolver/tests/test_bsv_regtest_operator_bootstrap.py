"""Guard the regtest bootstrap before it submits anything to a node."""

from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from research import regtest_operator_bootstrap as bootstrap


class RegtestOperatorBootstrapTest(unittest.TestCase):
    def test_unapproved_manifest_rejected_before_opening_rpc(self):
        with TemporaryDirectory() as directory:
            fixture = Path(directory)
            (fixture / "manifest.json").write_bytes(b"{}\n")
            args = ["bootstrap", "import", str(fixture), "--manifest-sha256", "00" * 32,
                    "--rpc-url", "http://127.0.0.1:1234", "--rpc-cookie", "cookie", "--through", "112"]
            stderr = StringIO()
            with (patch.object(bootstrap.sys, "argv", args),
                  patch.object(bootstrap, "_BootstrapRPC") as connect,
                  redirect_stderr(stderr), self.assertRaises(SystemExit) as raised):
                bootstrap.main()
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("manifest differs", stderr.getvalue())
        connect.assert_not_called()

    def test_diverged_tip_rejected_before_submitting_blocks(self):
        rpc = Mock(side_effect=[
            {"version": bootstrap.NODE_VERSION}, bootstrap.GENESIS,
            {"chain": "regtest", "blocks": 1, "bestblockhash": "de" * 32},
        ])
        manifest = {"blocks": [{"hash": "ad" * 32}]}
        with self.assertRaisesRegex(ValueError, "not a usable prefix"):
            bootstrap.import_bootstrap(rpc, manifest, [], bootstrap.SETTLEMENT_HEIGHT)
        self.assertEqual([call.args for call in rpc.call_args_list],
                         [("getnetworkinfo",), ("getblockhash", 0), ("getblockchaininfo",)])
