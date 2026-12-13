#!/usr/bin/env python3
"""Rebuild archived Forth byte ranges and replay two historical SPV payments."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

COMPILER = '894f92cf45fafab97e21fb8871789558a0a00aa3'
FORTH_EVIDENCE = '77c46a1f7ef81f5c9a16ac51d784abea2a16dd66'
PROJECT = Path(__file__).resolve().parents[1]
PROJECT_REL = Path('projects/spv-token')
DATA = 'closed-single-v014-cofactor-regtest'
VERSIONS = 'versions/evidence-2026-11/closed-single-71774e9/forth-fixtures'
SOURCES = (
    'forth/companion-lock.fth', 'forth/holder-unlock.fth', 'forth/token-lock.fth',
    'forth/verifier-complete.fth', 'forth/verifier-unlock.fth', 'forth/verifier-wrapper.fth',
    'reference/groth16-link.json', 'reference/extract_holder_fields.py',
    'reference/extract_verifier_fields.py',
    *(f'{VERSIONS}/{name}.fth' for name in ('companion', 'first', 'mint-parent', 'second', 'verifier-complete')),
)
ARCHIVE_FILES = (
    'summary.json', 'packets.json.xz', 'verification_key.json', 'upstream-replay-plan.json',
    '1-proof.json', '2-proof.json', 'recipient.json',
)


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args])


def snapshot(repo, root, relative, revision):
    dest = root / relative
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(git(repo, 'show', f'{revision}:{relative.as_posix()}'))


def execute(compiler):
    if git(compiler, 'rev-parse', 'HEAD').decode().strip() != COMPILER:
        raise ValueError(f'compiler checkout must be pinned at {COMPILER}')
    if git(compiler, 'status', '--porcelain', '--untracked-files=no'):
        raise ValueError('compiler checkout must have no tracked modifications')
    try:
        git(compiler, 'cat-file', '-e', FORTH_EVIDENCE + '^{commit}')
    except subprocess.CalledProcessError as exc:
        raise ValueError(f'fetch the historical Forth fixture commit {FORTH_EVIDENCE} in the compiler checkout') from exc

    with TemporaryDirectory(prefix='spv-forth-archive-') as tmp:
        root = Path(tmp)
        (root / 'src').symlink_to(compiler / 'src', target_is_directory=True)
        (root / 'projects').mkdir()
        (root / 'projects/groth16-bls12-381').symlink_to(
            compiler / 'projects/groth16-bls12-381', target_is_directory=True)
        for name in SOURCES:
            snapshot(compiler, root, PROJECT_REL / name, FORTH_EVIDENCE)
        snapshot(compiler, root, Path('tests/test_spv_imported_fixture.py'), FORTH_EVIDENCE)
        (root / 'tests/__init__.py').touch()
        archive = root / PROJECT_REL / 'workspace/fixture-7112c52'
        archive.mkdir(parents=True)
        for name in ARCHIVE_FILES:
            (archive / name).write_bytes((PROJECT / 'fixtures' / DATA / name).read_bytes())
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=os.pathsep.join((str(root / 'src'), str(root))))
        subprocess.run(
            [sys.executable, '-m', 'unittest', '-v', 'tests.test_spv_imported_fixture'],
            cwd=root, env=env, check=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler-root', required=True, type=Path,
                        help='clean 4thGraph checkout at the pinned compiler commit')
    args = parser.parse_args()
    try:
        execute(args.compiler_root.resolve(strict=True))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f'Forth archive replay failed: {exc}\n')


if __name__ == '__main__':
    main()
