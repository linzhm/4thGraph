"""Public namespace modules reject foreign 4thGraph imports before use."""
from pathlib import Path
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


if __name__ == '__main__':
    unittest.main()
