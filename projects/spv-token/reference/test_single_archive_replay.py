"""Archived byte replay and fail-closed archive identity checks."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import replay_single_archive as replay


class SingleArchiveReplayTests(unittest.TestCase):
    def test_two_payments(self):
        output = io.StringIO()
        with redirect_stdout(output):
            replay.main()
        self.assertEqual(output.getvalue().count('all inputs accepted'), 2)
        self.assertIn('0404c1511755c21bdaeef9ddfe373d82ffa9b783ed97e17b0c164ed40eb1b258:1', output.getvalue())

    def test_tampered_archive_rejected_before_replay(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in replay.PINS:
                shutil.copyfile(replay.ROOT / name, root / name)
            with (root / 'summary.json').open('ab') as stream:
                stream.write(b' ')
            with patch.object(replay, 'ROOT', root), self.assertRaisesRegex(ValueError, 'archive hash mismatch'):
                replay.main()
