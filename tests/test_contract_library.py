"""Exercise the contract description library in a real host Forth system."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "src/fourthgraph/stdlib/contract.fth"
COUNTER = ROOT / "projects/workflow-examples/contract-counter.fth"
GFORTH = shutil.which(os.environ.get("GFORTH", "gforth"))


@unittest.skipUnless(GFORTH, "requires Gforth with the String word set")
class ContractLibraryTests(unittest.TestCase):
    def run_forth(self, source, *, success=True):
        command = [GFORTH]
        if os.environ.get("GFORTH_IMAGE"):
            command += ["-i", os.environ["GFORTH_IMAGE"]]
        if os.environ.get("GFORTH_PATH"):
            command += ["-p", os.environ["GFORTH_PATH"]]
        command += ["-e", f"INCLUDE {LIBRARY} INCLUDE {COUNTER} {source} BYE"]
        result = subprocess.run(command, text=True, capture_output=True, cwd=ROOT)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_counter_records_and_frozen_execution_token(self):
        self.run_forth('''
          : CHECK ( flag -- ) 0= ABORT" check failed" ;
          ' ADVANCE? CONSTANT ORIGINAL
          COUNTER CONSTANT COUNTER-CONTRACT
          : ADVANCE? DROP 7 0 0= ;
          COUNTER-CONTRACT 4G-CONTRACT-WORD ORIGINAL = CHECK
          COUNTER-CONTRACT 4G-HAS-ACCEPT-FLAG CHECK
          COUNTER-CONTRACT 4G-ALLOWS-SPLIT 0= CHECK
          COUNTER-CONTRACT 4G-INPUTS DUP 4G-NAME S" current" COMPARE 0= CHECK
          DUP 4G-PORT-PLACE S" counter-state" COMPARE 0= CHECK
          DUP 4G-PORT-TYPE@ 4G-U32 = CHECK
          DUP 4G-PORT-VISIBILITY@ 4G-PUBLIC = CHECK
          4G-NEXT 0= CHECK
          COUNTER-CONTRACT 4G-OUTPUTS DUP 4G-NAME S" next" COMPARE 0= CHECK
          4G-NEXT 0= CHECK
          COUNTER-CONTRACT 4G-ROLES DUP 4G-NAME S" holder" COMPARE 0= CHECK
          4G-NEXT 0= CHECK
          DEPTH 0= CHECK
        ''')

    def test_strings_are_copied_and_split_is_explicit(self):
        self.run_forth('''
          : CHECK ( flag -- ) 0= ABORT" check failed" ;
          CREATE MUTABLE CHAR x C,
          : EXAMPLE ( -- contract )
            ['] ADVANCE? 4G-CONTRACT MUTABLE 1 4G-U32
            S" place" 4G-PUBLIC 4G-CONSUME 4G-ALLOW-SPLIT ;
          EXAMPLE CONSTANT EXAMPLE-CONTRACT
          CHAR z MUTABLE C!
          EXAMPLE-CONTRACT 4G-INPUTS 4G-NAME S" x" COMPARE 0= CHECK
          EXAMPLE-CONTRACT 4G-ALLOWS-SPLIT CHECK
          DEPTH 0= CHECK
        ''')

    def test_duplicate_port_role_and_policy_are_rejected(self):
        cases = {
            "duplicate port name": '''
              : BAD ['] ADVANCE? 4G-CONTRACT
                S" x" 4G-U32 S" p" 4G-PUBLIC 4G-CONSUME
                S" x" 4G-U32 S" p" 4G-PUBLIC 4G-PRODUCE ; BAD
            ''',
            "duplicate authorization role": '''
              : BAD ['] ADVANCE? 4G-CONTRACT
                S" holder" 4G-AUTHORIZE S" holder" 4G-AUTHORIZE ; BAD
            ''',
            "duplicate acceptance flag": '''
              : BAD ['] ADVANCE? 4G-CONTRACT 4G-ACCEPT-FLAG 4G-ACCEPT-FLAG ; BAD
            ''',
            "duplicate split policy": '''
              : BAD ['] ADVANCE? 4G-CONTRACT 4G-ALLOW-SPLIT 4G-ALLOW-SPLIT ; BAD
            ''',
        }
        for message, source in cases.items():
            with self.subTest(message=message):
                self.assertIn(message, self.run_forth(source, success=False).stderr)


if __name__ == "__main__":
    unittest.main()
