"""Export trusted rc2 constants and upstream challenge reference, without proving."""
from pathlib import Path
import sys
import json
from prepare import HERE

def install(work):
    driver = work / "candidate/src/transfer_binding/recursive.rs"
    code = driver.read_text()
    assert code == (HERE / 'recursive.rs').read_text()
    prefix = code[:code.index('    vk.verify(')]
    prefix = prefix.replace('let verify_only = file.exists();', 'let verify_only = file.is_file(); assert!(verify_only);')
    driver.write_text(prefix + (HERE / 'transcript.rs').read_text() + '\n}\n')
    manifest = work / 'outer/Cargo.toml'
    manifest.write_text(manifest.read_text().replace('[[bin]]', '''p3-batch-stark = "=0.9.0-rc.2"
p3-lookup = "=0.9.0-rc.2"
rand = "0.10.3"

[[bin]]'''))

if __name__ == '__main__':
    if sys.argv[1] == "--check-log":
        rows = {}
        for line in Path(sys.argv[2]).read_text().splitlines():
            if line.startswith("rc2 "):
                _, key, data = line.split(" ", 2)
                if key in rows:
                    raise ValueError(key)
                rows[key] = json.loads(data)
        if rows != json.loads((HERE / "transcript.json").read_bytes()):
            raise ValueError("verifier export differs")
        print("matched", len(rows), "rc2 vectors")
    else:
        install(Path(sys.argv[1]))
