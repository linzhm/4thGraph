"""Public namespace modules reject foreign 4thGraph imports before use."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

REFERENCE = Path(__file__).resolve().parent
ROOT = REFERENCE.parents[2]


class OriginTests(unittest.TestCase):
    def child(self, source, *args):
        return subprocess.run([sys.executable, '-c', source, str(REFERENCE), *map(str, args)],
                              capture_output=True, text=True)

    def test_direct_root_and_lease_imports_prefer_checkout_over_shadow_path(self):
        with TemporaryDirectory() as directory:
            shadow = Path(directory)
            (shadow / 'fourthgraph').mkdir()
            marker = shadow / 'executed'
            (shadow / 'fourthgraph/__init__.py').write_text(
                'from pathlib import Path\nPath(' + repr(str(marker)) + ').write_text("executed")\n')
            for module in ('root', 'lease'):
                with self.subTest(module=module):
                    code = ('import sys; sys.path[:0]=[sys.argv[2],sys.argv[1]]; '
                            'import namespace_project.' + module + '; import fourthgraph; print(fourthgraph.__file__)')
                    result = self.child(code, shadow)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(Path(result.stdout.strip()).resolve().is_relative_to((ROOT / 'src').resolve()))
                    self.assertFalse(marker.exists(), 'shadow module executed before validation')

    def test_direct_public_imports_reject_foreign_cached_modules(self):
        for module in ('root', 'lease', 'auction', 'contracts'):
            with self.subTest(module=module):
                code = ('import sys,types; sys.path.insert(0,sys.argv[1]); '
                        'm=types.ModuleType("fourthgraph.bsv.transaction"); m.__file__="/tmp/foreign.py"; '
                        'sys.modules[m.__name__]=m; import namespace_project.' + module)
                result = self.child(code)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('outside the namespace checkout', result.stderr)

    def test_mutated_package_path_is_rejected_before_public_submodule(self):
        code = ('import sys; sys.path.insert(0,sys.argv[1]); import namespace_project; '
                'namespace_project.__path__.append("/tmp/unapproved"); import namespace_project.root')
        result = self.child(code)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('package path outside the namespace checkout', result.stderr)

    def test_import_does_not_expose_untracked_source_root_modules(self):
        with TemporaryDirectory() as directory:
            repo = Path(directory) / 'checkout'
            reference = repo / 'projects/namespace/reference'
            shutil.copytree(REFERENCE / 'namespace_project', reference / 'namespace_project',
                            ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(ROOT / 'src/fourthgraph', repo / 'src/fourthgraph',
                            ignore=shutil.ignore_patterns('__pycache__'))
            marker = repo / 'executed'
            (repo / 'src/inspect.py').write_text('raise RuntimeError("shadow inspect executed")\n')
            (repo / 'src/unrelated_import_probe.py').write_text(
                'from pathlib import Path\nPath(' + repr(str(marker)) + ').touch()\n')
            code = '''import sys
sys.path.insert(0, sys.argv[1])
before = sys.path[:]
import namespace_project.root
assert sys.path == before
try:
    import unrelated_import_probe
except ModuleNotFoundError:
    pass
else:
    raise AssertionError('source root leaked into sys.path')
'''
            result = subprocess.run([sys.executable, '-B', '-c', code, str(reference)],
                                    capture_output=True, text=True, cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(marker.exists())

    def test_concurrent_imports_share_one_bound_package(self):
        code = '''import concurrent.futures, sys
sys.path.insert(0, sys.argv[1])
before = sys.path[:]
finders = sys.meta_path[:]
def run(name):
    import importlib
    return importlib.import_module('namespace_project.' + name)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    list(pool.map(run, ('root', 'lease', 'auction', 'contracts') * 4))
import fourthgraph
assert sys.path == before
assert sys.meta_path == finders
assert fourthgraph.__file__ == sys.argv[2]
'''
        result = self.child(code, ROOT / 'src/fourthgraph/__init__.py')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_external_pycache_prefix_and_approved_cached_package(self):
        with TemporaryDirectory() as directory:
            code = '''import sys
sys.path.insert(0, sys.argv[1])
if sys.argv[2] == 'cached':
    import fourthgraph
    before = fourthgraph
import namespace_project.root
if sys.argv[2] == 'cached':
    assert sys.modules['fourthgraph'] is before
'''
            env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
            env.pop('PYTHONDONTWRITEBYTECODE', None)
            for mode in ('fresh', 'cached'):
                with self.subTest(mode=mode):
                    result = subprocess.run([sys.executable, '-X', 'pycache_prefix=' + directory,
                                             '-c', code, str(REFERENCE), mode],
                                            env=env, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(any(Path(directory).rglob('*.pyc')))

    def test_cached_wrong_top_level_package_inside_src_is_rejected(self):
        code = '''import sys, types
sys.path.insert(0, sys.argv[1])
m = types.ModuleType('fourthgraph')
m.__file__ = sys.argv[2]
m.__path__ = [sys.argv[3]]
sys.modules['fourthgraph'] = m
import namespace_project.root
'''
        result = self.child(code, ROOT / 'src/other.py', ROOT / 'src/fourthgraph')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('outside the namespace checkout', result.stderr)



if __name__ == '__main__':
    unittest.main()
