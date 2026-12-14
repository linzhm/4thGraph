"""Opt-in historical intake through the public preview CLI."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from sdk.interop.cctp_pending import pending, require_release


@unittest.skipUnless(os.getenv("CHARTER_ARCHIVE_REPLAY") == "1", "requires pinned chain-gang")
class PendingArchive(unittest.TestCase):
    def test_restart_and_redelivery(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "app.sqlite"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE reserve(step TEXT PRIMARY KEY, ref TEXT UNIQUE, delta INTEGER, payload TEXT)")
                db.execute("INSERT INTO reserve VALUES ('deposit','sentinel',100,'{}')")
            for request in ("first", "redelivery"):
                output = subprocess.check_output([
                    sys.executable, "-B", str(Path(__file__).with_name("foundry_archive_preview.py")),
                    "--verify-archive", "--pending-db", str(path), "--request-ref", request,
                ], text=True)
                with closing(sqlite3.connect(path)) as db:
                    events = pending(db)
                    self.assertEqual(events, json.loads(output))
                    self.assertEqual(sorted(e["burned_units"] for e in events), ["125", "300"])
                    self.assertEqual({e["burn_vout"] for e in events}, {2})
                    for event in events:
                        self.assertEqual(event["state"], "pending_finality")
                        self.assertIsNone(event["inclusion"])
                        self.assertIsNone(event["finality"])
                    for key, in db.execute("SELECT identity FROM pending_burn"):
                        with self.assertRaisesRegex(PermissionError, "missing verified inclusion"):
                            require_release(db, key)
                    self.assertEqual(db.execute("SELECT * FROM reserve").fetchall(),
                                     [("deposit", "sentinel", 100, "{}")])
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM intake_request").fetchone(), (2,))
                self.assertEqual(len(pending(db)), 2)


if __name__ == "__main__":
    unittest.main()
