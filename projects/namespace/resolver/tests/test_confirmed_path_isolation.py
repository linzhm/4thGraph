"""The research revision must never replace an importing host's YNS policy."""
# Preload the research modules' standard-library dependencies so exact module
# comparisons below detect project imports rather than routine stdlib imports.
import os
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'python'))
import yns_namespace


def load_script(filename):
    spec = importlib.util.spec_from_file_location('_yns_test_' + filename, ROOT / 'research' / (filename + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ResearchIsolationTests(unittest.TestCase):
    def test_private_workers_refuse_imported_execution(self):
        live = load_script('confirmed_path_open')
        archive = load_script('verify_confirmed_path_open')
        pin = yns_namespace.FOURTHGRAPH_REVISION
        with self.assertRaisesRegex(RuntimeError, 'dedicated worker'):
            live._run_isolated(Path('/unused'), Path('/unused'))
        with self.assertRaisesRegex(RuntimeError, 'dedicated worker'):
            archive._run_isolated(Path('/unused'), Path('/unused'))
        self.assertEqual(yns_namespace.FOURTHGRAPH_REVISION, pin)

    def test_live_public_entry_uses_worker(self):
        live = load_script('confirmed_path_open')
        pin = yns_namespace.FOURTHGRAPH_REVISION
        result = subprocess.CompletedProcess([], 0, '{"status":"pass"}', '')
        with patch.object(live.subprocess, 'run', return_value=result) as invoke:
            self.assertEqual(live.run('/tmp/checkout', '/tmp/data'), {'status': 'pass'})
        self.assertIn('--worker', invoke.call_args.args[0])
        self.assertEqual(yns_namespace.FOURTHGRAPH_REVISION, pin)

    @unittest.skipUnless(os.environ.get('YNS_4THGRAPH_CHECKOUT') and os.environ.get('YNS_TEST_4THGRAPH'),
                         'requires separately approved YNS and research 4thGraph checkouts')
    def test_archive_real_worker_preserves_parent_approved_import_state(self):
        production = os.environ['YNS_4THGRAPH_CHECKOUT']
        test_checkout = os.environ['YNS_TEST_4THGRAPH']
        with yns_namespace.approved_session(production):
            yns_namespace.load_namespace(production)
            pin = yns_namespace.FOURTHGRAPH_REVISION
            finder = yns_namespace._FINDER
            original_path = sys.path[:]
            modules = dict(sys.modules)
            live = load_script('confirmed_path_open')
            archive = load_script('verify_confirmed_path_open')
            self.assertEqual(sys.path, original_path)
            self.assertEqual(sys.modules, modules)
            self.assertEqual(yns_namespace.FOURTHGRAPH_REVISION, pin)
            self.assertIs(yns_namespace._FINDER, finder)
            completed = subprocess.CompletedProcess([], 0, '{"status":"pass"}', '')
            with patch.object(live.subprocess, 'run', return_value=completed):
                self.assertEqual(live.run('/tmp/checkout', '/tmp/data'), {'status': 'pass'})
            self.assertEqual(sys.path, original_path)
            self.assertEqual(sys.modules, modules)
            result = archive.run(test_checkout, ROOT / 'tests/fixtures/confirmed-path-open.json')
            self.assertEqual(result['status'], 'pass')
            self.assertTrue(result['same_script_fake_open_rejected'])
            self.assertEqual(yns_namespace.FOURTHGRAPH_REVISION, pin)
            self.assertIs(yns_namespace._FINDER, finder)
            self.assertEqual(sys.path, original_path)
            self.assertEqual(sys.modules, modules)
            for name, module in modules.items():
                self.assertIs(sys.modules[name], module)
            # The original approved source can still be loaded after the child exits.
            yns_namespace.load_namespace(production)

    @unittest.skipUnless(os.environ.get('YNS_TEST_CONFIRMED_PATH_NODE') == '1' and
                         os.environ.get('YNS_TEST_4THGRAPH') and os.environ.get('YNS_4THGRAPH_CHECKOUT'),
                         'explicit isolated node test and approved checkout required')
    def test_live_worker_creates_and_cleans_its_own_node(self):
        with yns_namespace.approved_session(os.environ['YNS_4THGRAPH_CHECKOUT']):
            yns_namespace.load_namespace(os.environ['YNS_4THGRAPH_CHECKOUT'])
            original_path, modules = sys.path[:], dict(sys.modules)
            pin, finder = yns_namespace.FOURTHGRAPH_REVISION, yns_namespace._FINDER
            live = load_script('confirmed_path_open')
            with TemporaryDirectory(prefix='yns-parent-isolation-') as directory:
                result = live.run(os.environ['YNS_TEST_4THGRAPH'], directory)
            self.assertEqual(result['status'], 'pass')
            self.assertTrue(result['fake_step_rejected'])
            self.assertEqual(yns_namespace.FOURTHGRAPH_REVISION, pin)
            self.assertIs(yns_namespace._FINDER, finder)
            self.assertEqual(sys.path, original_path)
            self.assertEqual(sys.modules, modules)
            for name, module in modules.items():
                self.assertIs(sys.modules[name], module)


if __name__ == '__main__':
    unittest.main()
