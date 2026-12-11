"""Build the CR03 template for the promoted Foundry project host."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from build_script import build


PLATFORM_REVISION = "75b35d1f9b456242986e000de8f137fde96d528a"
CR03_LOCK_SHA256 = "ee3a9d7af150471e93e8454dbb3c529503fdfe432dcf8ec78d47168231e8f7ed"
HERE = Path(__file__).resolve().parent


def build_package(platform: Path, output: Path) -> dict:
    platform = platform.resolve(strict=True)
    output = output.resolve()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=platform, text=True).strip()
    if revision != PLATFORM_REVISION:
        raise ValueError("expected the pinned Foundry platform checkout")
    subprocess.run(
        ["git", "diff", "--quiet", revision, "--", "tools/build_project_contract.py", "sdk/go", "src"],
        cwd=platform, check=True,
    )
    lock, forth_inputs = build()
    if sha256(lock).hexdigest() != CR03_LOCK_SHA256:
        raise ValueError("the Forth build differs from the approved historical CR03 lock")

    with TemporaryDirectory(prefix="coloroot-foundry-v1-") as directory:
        # The platform builder discovers projects relative to its root.
        # Stage the project inputs without modifying either checkout.
        root = Path(directory)
        config = root / "projects" / "coloroot" / "contract"
        config.mkdir(parents=True)
        for name in ("main.go", "project.json"):
            shutil.copyfile(HERE / "foundry-v1" / name, config / name)
        shutil.copyfile(HERE / "cases.json", config / "cases.json")
        (config / "compiled.forth.script").write_bytes(lock)
        (config / "forth-inputs.json").write_text(json.dumps(forth_inputs), encoding="utf-8")
        (config / "build_script.py").write_text(
            "import json\nfrom pathlib import Path\n"
            "def build():\n"
            "    source = Path(__file__).parent\n"
            "    return ((source / 'compiled.forth.script').read_bytes(),\n"
            "            json.loads((source / 'forth-inputs.json').read_bytes()))\n",
            encoding="utf-8",
        )
        (root / "tools").mkdir()
        shutil.copyfile(platform / "tools" / "build_project_contract.py", root / "tools" / "build_project_contract.py")
        (root / "sdk").symlink_to(platform / "sdk", target_is_directory=True)
        settings = {**os.environ, "PYTHONPATH": str(platform / "src")}
        result = subprocess.check_output(
            [sys.executable, "-B", "-c",
             "from build_project_contract import build; import json, sys; "
             "print(json.dumps(build('coloroot', sys.argv[1])))", str(output)],
            cwd=root / "tools", env=settings, text=True,
        )
    return json.loads(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", required=True, type=Path, help="pinned current Foundry checkout")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(build_package(args.platform, args.output), indent=2))


if __name__ == "__main__":
    main()
