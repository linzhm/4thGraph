"""Source provenance and operation-scope checks for namespace integration."""
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from yns_namespace import FOURTHGRAPH_REVISION, _git
CHECKOUT = os.environ.get("YNS_4THGRAPH_CHECKOUT")


@unittest.skipUnless(CHECKOUT, "set YNS_4THGRAPH_CHECKOUT to the pinned source checkout")
class NamespaceLoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory(prefix="yns-namespace-source-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.checkout = Path(cls.temp.name) / "4thGraph"
        subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", CHECKOUT, str(cls.checkout)], check=True)
        subprocess.run(["git", "-C", str(cls.checkout), "checkout", "--quiet", "--detach",
                        FOURTHGRAPH_REVISION], check=True)

    def child(self, code, *options):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "python"))
        return subprocess.run([sys.executable, *options, "-c", code, str(self.checkout)], cwd=ROOT,
                              env=env, text=True, capture_output=True, timeout=30)

    def test_git_errors_use_the_evidence_error_path(self):
        errors = (subprocess.TimeoutExpired("git", 30), subprocess.CalledProcessError(1, "git"))
        for error in errors:
            with self.subTest(error=type(error).__name__), patch("yns_namespace.subprocess.run", side_effect=error):
                with self.assertRaisesRegex(ValueError, "unable to read the approved 4thGraph Git data"):
                    _git(self.checkout, "rev-parse", "HEAD", capture_output=True)

    def test_callback_can_wait_for_another_approved_operation(self):
        code = '''from concurrent.futures import ThreadPoolExecutor
import sys
from yns_namespace import approved_session
def work(root):
    with approved_session(root):
        return True
with approved_session(sys.argv[1]):
    with ThreadPoolExecutor(max_workers=1) as executor:
        assert executor.submit(work, sys.argv[1]).result(timeout=10)
'''
        result = self.child(code)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unrelated_worktree_change_does_not_block_approved_code(self):
        readme = self.checkout / "README.md"
        original = readme.read_bytes()
        try:
            readme.write_bytes(original + b"\nlocal documentation edit\n")
            result = self.child("import sys; from yns_namespace import validate_checkout; validate_checkout(sys.argv[1])")
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            readme.write_bytes(original)

    def test_changed_source_is_rejected(self):
        source = self.checkout / "projects/namespace/forth/lease.fth"
        original = source.read_bytes()
        try:
            source.write_bytes(original + b"\n")
            result = self.child("import sys; from yns_namespace import validate_checkout; validate_checkout(sys.argv[1])")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("source changed", result.stderr)
        finally:
            source.write_bytes(original)

    def test_replacement_commit_cannot_rewrite_pinned_source(self):
        source = self.checkout / "src/fourthgraph/bsv/transaction.py"
        original = source.read_bytes()
        def git(*args, **kwargs):
            return subprocess.check_output(["git", "-C", str(self.checkout), *args], **kwargs).decode().strip()
        env = dict(os.environ, GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                   GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        try:
            source.write_bytes(original + b"\n# replaced source\n")
            git("add", "src/fourthgraph/bsv/transaction.py")
            tree = git("write-tree")
            replacement = git("commit-tree", tree, "-p", FOURTHGRAPH_REVISION, input=b"test\n", env=env)
            git("replace", FOURTHGRAPH_REVISION, replacement)
            self.assertEqual(git("rev-parse", "HEAD"), FOURTHGRAPH_REVISION)
            self.assertEqual(git("show", FOURTHGRAPH_REVISION + ":src/fourthgraph/bsv/transaction.py"),
                             source.read_text().strip())
            result = self.child("import sys; from yns_namespace import validate_checkout; validate_checkout(sys.argv[1])")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("source changed", result.stderr)
        finally:
            subprocess.run(["git", "-C", str(self.checkout), "replace", "-d", FOURTHGRAPH_REVISION],
                           capture_output=True)
            subprocess.run(["git", "-C", str(self.checkout), "reset", "--quiet", FOURTHGRAPH_REVISION], check=True)
            source.write_bytes(original)

    def test_pinned_blobs_ignore_archive_export_substitution(self):
        code = '''import hashlib, io, subprocess, tarfile, tempfile
from pathlib import Path
import yns_namespace as n
with tempfile.TemporaryDirectory() as name:
    root = Path(name)
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args])
    git("init", "--quiet")
    path = root / "src/fourthgraph/__init__.py"
    path.parent.mkdir(parents=True)
    raw = b"# $Format:%H$\\n"
    path.write_bytes(raw)
    (root / ".gitattributes").write_text("src/fourthgraph/__init__.py export-subst\\n")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--quiet", "-m", "test")
    n.FOURTHGRAPH_REVISION = git("rev-parse", "HEAD").decode().strip()
    archive = git("archive", "HEAD", "src/fourthgraph/__init__.py")
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        expanded = tar.extractfile("src/fourthgraph/__init__.py").read()
    if expanded == raw:
        raise AssertionError("export-subst fixture did not exercise archive transformation")
    if n._approved_files(root)["src/fourthgraph/__init__.py"] != hashlib.sha256(raw).digest():
        raise AssertionError("approved tree was not hashed as raw Git blobs")
'''
        result = self.child(code)
        self.assertEqual(result.returncode, 0, result.stderr)
    def test_state_restored_and_later_source_change_fails(self):
        source = self.checkout / "projects/namespace/forth/lease.fth"
        original = source.read_bytes()
        code = '''import sys
from pathlib import Path
from yns_namespace import load_namespace, approved_session
before = (sys.dont_write_bytecode, sys.path[:])
with approved_session(sys.argv[1]):
    api = load_namespace(sys.argv[1])
    lease = api.compile_lease()
    program = api.compile_root(chain_id=bytes(32), payout_hash=bytes(20), lease_code=lease.code, credential_amount=22000)
    program.pair.payments.p2pkh_lock(bytes(20))
assert before == (sys.dont_write_bytecode, sys.path)
p = Path(sys.argv[1]) / "projects/namespace/forth/lease.fth"
p.write_bytes(p.read_bytes() + b"\\n")
with approved_session(sys.argv[1]):
    program.pair.payments.p2pkh_lock(bytes(20))
'''
        try:
            result = self.child(code)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("source changed", result.stderr)
        finally:
            source.write_bytes(original)

    def test_foreign_cached_module_fails_before_project_import(self):
        code = '''import sys, types
from yns_namespace import load_namespace
m = types.ModuleType("namespace_project.root")
m.__file__ = "/tmp/foreign.py"
sys.modules[m.__name__] = m
load_namespace(sys.argv[1])
'''
        result = self.child(code)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside the approved checkout", result.stderr)

    def test_module_with_approved_filename_but_unapproved_loader_is_rejected(self):
        code = '''import sys, types
from pathlib import Path
from yns_namespace import load_namespace
m = types.ModuleType("fourthgraph")
m.__file__ = str(Path(sys.argv[1]) / "src/fourthgraph/__init__.py")
sys.modules[m.__name__] = m
load_namespace(sys.argv[1])
'''
        result = self.child(code)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not loaded by the approved source loader", result.stderr)

    def test_top_level_shadows_never_execute_or_enter_global_path(self):
        shadows = [self.checkout / "src/yns_shadow_probe.py",
                   self.checkout / "projects/namespace/reference/yns_shadow_probe.py",
                   self.checkout / "src/inspect.py",
                   self.checkout / "projects/namespace/reference/inspect.py"]
        for path in shadows:
            path.write_text("raise RuntimeError('UNAPPROVED_SHADOW_EXECUTED')\n")
        code = '''import sys, threading
from yns_namespace import load_namespace
before = sys.path[:]
errors = []
def other_thread():
    for _ in range(100):
        try:
            __import__("yns_shadow_probe")
        except ModuleNotFoundError:
            continue
        except Exception as e:
            errors.append(str(e))
        else:
            errors.append("shadow imported")
t = threading.Thread(target=other_thread)
t.start()
load_namespace(sys.argv[1])
t.join()
if errors or sys.path != before:
    raise RuntimeError((errors, before, sys.path))
'''
        try:
            result = self.child(code)
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            for path in shadows:
                path.unlink()

    def test_forged_external_bytecode_is_never_executed(self):
        code = '''import sys, py_compile, marshal
from pathlib import Path
from yns_namespace import load_namespace
source = (Path(sys.argv[1]) / "src/fourthgraph/bsv/transaction.py").resolve()
cache = Path(py_compile.compile(str(source), doraise=True))
header = cache.read_bytes()[:16]
cache.write_bytes(header + marshal.dumps(compile("raise RuntimeError('FORGED_BYTECODE_EXECUTED')", str(source), "exec")))
load_namespace(sys.argv[1])
'''
        with TemporaryDirectory(prefix="yns-external-pyc-") as prefix:
            result = self.child(code, "-X", "pycache_prefix=" + prefix)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_async_child_cannot_reuse_expired_parent_session(self):
        source = self.checkout / "projects/namespace/forth/lease.fth"
        original = source.read_bytes()
        code = '''import asyncio, sys
from pathlib import Path
from yns_namespace import approved_session
async def main():
    ready = asyncio.Event()
    async def child():
        await ready.wait()
        with approved_session(sys.argv[1]):
            pass
    with approved_session(sys.argv[1]):
        task = asyncio.create_task(child())
    p = Path(sys.argv[1]) / "projects/namespace/forth/lease.fth"
    p.write_bytes(p.read_bytes() + b"\\n")
    ready.set()
    await task
asyncio.run(main())
'''
        try:
            result = self.child(code)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("source changed", result.stderr)
        finally:
            source.write_bytes(original)

    def test_async_child_cannot_share_active_parent_session(self):
        code = '''import asyncio, sys
from yns_namespace import approved_session
async def child():
    with approved_session(sys.argv[1]):
        pass
async def main():
    with approved_session(sys.argv[1]):
        await asyncio.create_task(child())
asyncio.run(main())
'''
        result = self.child(code)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot share an approved session", result.stderr)

    def test_lazy_imports_stay_source_only_and_unrelated_imports_work(self):
        code = '''import importlib, sys
from yns_fourthgraph import _backend
from yns_namespace import _SourceFinder, load_namespace
before = sys.path[:]
payments, = _backend(sys.argv[1], ("native_payments",))
finders = [finder for finder in sys.meta_path if isinstance(finder, _SourceFinder)]
if len(finders) != 1 or finders[0].find_spec("fractions") is not None:
    raise AssertionError("unexpected finder registration")
payments.p2pkh_lock(bytes(20))
importlib.import_module("fractions")
load_namespace(sys.argv[1])
if len([finder for finder in sys.meta_path if isinstance(finder, _SourceFinder)]) != 1 or sys.path != before:
    raise AssertionError("duplicate finder or changed search path")
'''
        result = self.child(code)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_lazy_module_source_change_is_rejected_before_execution(self):
        source = self.checkout / "src/fourthgraph/compiler/source.py"
        original = source.read_bytes()
        code = '''import sys
from pathlib import Path
from yns_fourthgraph import _backend
payments, = _backend(sys.argv[1], ("native_payments",))
source = Path(sys.argv[1]) / "src/fourthgraph/compiler/source.py"
source.write_bytes(source.read_bytes() + b"\\nraise RuntimeError('UNAPPROVED_CODE_EXECUTED')\\n")
payments.p2pkh_lock(bytes(20))
'''
        try:
            result = self.child(code)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("approved source changed before import", result.stderr)
            self.assertNotIn("UNAPPROVED_CODE_EXECUTED", result.stderr)
        finally:
            source.write_bytes(original)

    def test_process_rejects_second_checkout(self):
        code = '''import subprocess, sys, tempfile
from pathlib import Path
from yns_fourthgraph import _backend
from yns_namespace import _SourceFinder
_backend(sys.argv[1])
with tempfile.TemporaryDirectory() as directory:
    other = Path(directory) / "other"
    subprocess.run(["git", "clone", "--quiet", "--shared", sys.argv[1], str(other)], check=True)
    try:
        _backend(other)
    except (ImportError, ValueError):
        pass
    else:
        raise AssertionError("second checkout accepted")
    if len([finder for finder in sys.meta_path if isinstance(finder, _SourceFinder)]) != 1:
        raise AssertionError("duplicate finder")
'''
        result = self.child(code)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_removing_the_finder_fails_closed(self):
        code = '''import sys
from yns_fourthgraph import _backend
from yns_namespace import _SourceFinder
_backend(sys.argv[1])
finder, = [item for item in sys.meta_path if isinstance(item, _SourceFinder)]
sys.meta_path.remove(finder)
_backend(sys.argv[1])
'''
        result = self.child(code)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("approved source finder was removed or displaced", result.stderr)

    def test_parallel_normal_cache_writes_do_not_break_validation(self):
        code = '''import sys, subprocess
from pathlib import Path
from yns_namespace import load_namespace
source = str(Path(sys.argv[1]) / "src/fourthgraph/compiler/source.py")
worker = subprocess.Popen([sys.executable, "-c", "import py_compile,sys; [py_compile.compile(sys.argv[1], doraise=True) for _ in range(12)]", source])
try:
    for _ in range(5):
        load_namespace(sys.argv[1])
    if worker.wait() != 0:
        raise RuntimeError("cache writer failed")
finally:
    worker.wait()
    import importlib.util
    Path(importlib.util.cache_from_source(source)).unlink(missing_ok=True)
'''
        result = self.child(code)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
