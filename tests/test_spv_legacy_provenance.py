"""Optional public legacy validator check; it does not assert consensus validity."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
LEGACY = ROOT / 'projects/spv-token/workspace/legacy-reference'


@unittest.skipUnless((LEGACY / 'projects/spv-token/reference/confirmed_lineage.py').exists(),
                     'run projects/spv-token/reference/import-legacy.sh')
class LegacyProvenanceProbeTests(unittest.TestCase):
    def test_same_genesis_role_rejection(self):
        paths = (LEGACY, LEGACY / 'projects/spv-token/reference', LEGACY / 'projects/spv-token/recursion',
                 LEGACY / 'projects/groth16/reference')
        env = {**os.environ, 'PYTHONPATH': os.pathsep.join(map(str, paths)), 'PYTHONDONTWRITEBYTECODE':'1'}
        result = subprocess.run([sys.executable, str(ROOT / 'projects/spv-token/reference/check_legacy_provenance.py')],
                                cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('token output is not linked to an authorized administrative input', result.stdout)
        self.assertIn('no signature or consensus validated', result.stdout)
        self.assertIn('State(kind=0, units=0', result.stdout)


if __name__ == '__main__':
    unittest.main()
