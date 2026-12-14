"""Feed the eight unmodified v11 predecessors into offline Plonky3 constraint evaluation."""
import gzip
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
with gzip.open(HERE/"fixtures/claim-v11/base.hex.gz") as stream:
    raw = bytes.fromhex(stream.read(1100000).decode("ascii"))
subprocess.run(["cargo", "run", "--release", "--offline", "--locked", "--quiet"],
               cwd=HERE/"base-air", input=raw, check=True)
