"""Load a pinned 4thGraph namespace project without importing fixture CLIs.

Package approvals are separate from source provenance, chain views and signers.
"""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache, wraps
from hashlib import sha256
import json
import importlib
import importlib.abc
import importlib.machinery
from pathlib import Path
import subprocess
import sys
from threading import RLock, get_ident
from tempfile import TemporaryFile
from types import SimpleNamespace

FOURTHGRAPH_REVISION = "21adb0ead595010092436c34e3a768edde2a0b35"
TRUSTED_PATHS = (
    "src/fourthgraph", "projects/namespace/forth", "projects/namespace/contract",
    "projects/namespace/reference/namespace_project", "projects/namespace/reference/build.py",
    "tools/build_project_contract.py", "sdk/go/contractabi", "sdk/go/go.mod",
)
_IMPORT_LOCK = RLock()
_ACTIVE = ContextVar("yns_namespace_approved_checkout", default=None)
_FINDER = None


def _git(root, *args, **kwargs):
    """Read Git data and report failures through the normal evidence error path."""
    try:
        return subprocess.run(
            ["git", "--no-replace-objects", "-C", str(root), *args],
            check=True, timeout=30, **kwargs,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("unable to read the approved 4thGraph Git data") from error


def _loaded_origins(source, project):
    for name, module in tuple(sys.modules.items()):
        if name == "fourthgraph" or name.startswith("fourthgraph."):
            approved = source
        elif name == "namespace_project" or name.startswith("namespace_project."):
            approved = project
        else:
            continue
        if module is None:
            raise ImportError(f"{name} is unavailable in the approved checkout")
        filename = getattr(module, "__file__", None)
        if not filename or not Path(filename).resolve().is_relative_to(approved):
            raise ImportError(f"{name} was loaded outside the approved checkout")
        if not isinstance(getattr(module, "__loader__", None), _SourceLoader):
            raise ImportError(f"{name} was not loaded by the approved source loader")
        if any(not Path(path).resolve().is_relative_to(approved) for path in getattr(module, "__path__", ())):
            raise ImportError(f"{name} has a package path outside the approved checkout")


@lru_cache(maxsize=4)
def _approved_files(root):
    """Hash raw pinned blobs, ignoring worktree attributes and replacement refs."""
    raw = _git(root, "ls-tree", "-r", "-z", "--full-tree", FOURTHGRAPH_REVISION,
               "--", *TRUSTED_PATHS, stdout=subprocess.PIPE).stdout
    entries = []
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        header, name = entry.split(b"\t", 1)
        mode, kind, oid = header.split(b" ")
        if mode not in (b"100644", b"100755") or kind != b"blob":
            raise ValueError("unexpected non-file in approved source tree")
        entries.append((name.decode("utf-8"), oid))
    if not entries:
        raise ValueError("approved source tree is empty")
    expected = {}
    # Regular files avoid a bidirectional pipe deadlock with macOS Git.
    with TemporaryFile() as requests, TemporaryFile() as stream:
        requests.write(b"".join(oid + b"\n" for _, oid in entries))
        requests.seek(0)
        _git(root, "cat-file", "--batch", stdin=requests, stdout=stream)
        if stream.tell() > 64 * 1024 * 1024:
            raise ValueError("approved source tree is too large")
        stream.seek(0)
        for name, oid in entries:
            actual, kind, size = stream.readline(256).rstrip(b"\n").split(b" ")
            if actual != oid or kind != b"blob":
                raise ValueError("unexpected Git object in approved source tree")
            size = int(size)
            if size > 16 * 1024 * 1024:
                raise ValueError("approved source blob is too large")
            contents = stream.read(size)
            if len(contents) != size or stream.read(1) != b"\n":
                raise ValueError("truncated Git object in approved source tree")
            expected[name] = sha256(contents).digest()
        if stream.read(1):
            raise ValueError("unexpected trailing Git object data")
    return expected


def validate_checkout(checkout, *, force=False):
    """Verify the pinned revision and exact runtime/compiler input bytes."""
    root = Path(checkout).resolve(strict=True)
    source = (root / "src").resolve(strict=True)
    project = (root / "projects/namespace/reference/namespace_project").resolve(strict=True)
    if not source.is_relative_to(root) or not project.is_relative_to(root):
        raise ValueError("approved source path escapes the checkout")
    _loaded_origins(source, project)
    state = _ACTIVE.get()
    if not force and state is not None and state["active"] and state["root"] == root and state["owner"] == _owner():
        return root
    def git(*args):
        return _git(root, *args, text=True, stdout=subprocess.PIPE).stdout.strip()
    if Path(git("rev-parse", "--show-toplevel")).resolve() != root or git("rev-parse", "HEAD") != FOURTHGRAPH_REVISION:
        raise ValueError(f"4thGraph must be a checkout at {FOURTHGRAPH_REVISION}")
    expected = _approved_files(root)
    for name, digest in expected.items():
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file():
            raise ValueError(f"missing or unsafe approved file: {name}")
        if sha256(path.read_bytes()).digest() != digest:
            raise ValueError(f"approved 4thGraph source changed: {name}")
    directories = (source / "fourthgraph", root / "projects/namespace/forth",
                   root / "projects/namespace/contract", project, root / "sdk/go/contractabi")
    for directory in directories:
        for path in directory.rglob("*"):
            if path.is_symlink():
                raise ValueError("symlinks are not allowed in executable namespace source")
            if path.is_file() and path.suffix in (".py", ".so", ".dylib", ".fth", ".go", ".json", ".mjs", ".wasm"):
                relative = path.relative_to(root).as_posix()
                if relative not in expected:
                    raise ValueError(f"untracked executable import input: {relative}")
    return root


def _owner():
    try:
        task = asyncio.current_task()
    except RuntimeError:
        task = None
    return get_ident(), task


class _SourceLoader(importlib.abc.Loader):
    def __init__(self, path, digest):
        self.path, self.digest = path, digest

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        raw = self.path.read_bytes()
        if sha256(raw).digest() != self.digest:
            raise ImportError(f"approved source changed before import: {self.path}")
        exec(compile(raw, str(self.path), "exec", dont_inherit=True), module.__dict__)


class _SourceFinder(importlib.abc.MetaPathFinder):
    """Intercept only our two pinned packages; never consult Python bytecode."""
    def __init__(self, root):
        self.root, self.expected = root, _approved_files(root)

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "fourthgraph" or fullname.startswith("fourthgraph."):
            prefix = "src/" + fullname.replace(".", "/")
        elif fullname == "namespace_project" or fullname.startswith("namespace_project."):
            prefix = "projects/namespace/reference/" + fullname.replace(".", "/")
        else:
            return None
        for name, package in ((prefix + "/__init__.py", True), (prefix + ".py", False)):
            if name in self.expected:
                filename = self.root / name
                spec = importlib.machinery.ModuleSpec(fullname, _SourceLoader(filename, self.expected[name]),
                                                      origin=str(filename), is_package=package)
                spec.has_location = True
                if package:
                    spec.submodule_search_locations = [str(filename.parent)]
                return spec
        raise ModuleNotFoundError(f"module is not in approved source tree: {fullname}")


@contextmanager
def approved_imports(root):
    """Keep lazy imports source-only for the lifetime of this pinned process."""
    global _FINDER
    with _IMPORT_LOCK:
        if _FINDER is None:
            _FINDER = _SourceFinder(root)
            sys.meta_path.insert(0, _FINDER)
        elif _FINDER.root != root:
            raise ValueError("this process is bound to another approved checkout")
        elif not sys.meta_path or sys.meta_path[0] is not _FINDER:
            raise ImportError("approved source finder was removed or displaced")
    yield


@contextmanager
def approved_session(checkout):
    """Check one operation; inherited async contexts cannot outlive its owner."""
    root = Path(checkout).resolve(strict=True)
    current = _ACTIVE.get()
    if current is not None and current["active"]:
        if current["root"] != root or current["owner"] != _owner():
            raise ValueError("cannot share an approved session across checkouts or tasks")
        yield root
        return
    validate_checkout(root, force=True)
    with approved_imports(root):
        state = {"root": root, "owner": _owner(), "active": True}
        token = _ACTIVE.set(state)
        try:
            yield root
        finally:
            state["active"] = False
            _ACTIVE.reset(token)
            validate_checkout(root, force=True)


def approved_operation(function):
    """Enclose a public checkout-first operation in one authenticated session."""
    @wraps(function)
    def call(checkout, *args, **kwargs):
        with approved_session(checkout):
            return function(checkout, *args, **kwargs)
    return call



def load_namespace(checkout):
    """Load the project API; callers keep an approved_session while using it."""
    with approved_session(checkout) as root:
        source = (root / "src").resolve()
        project = (root / "projects/namespace/reference/namespace_project").resolve()
        with approved_imports(root):
            importlib.import_module("fourthgraph")
            modules = {name: importlib.import_module("namespace_project." + name)
                       for name in ("auction", "root", "lease", "contracts")}
            # Load payment helpers while the source-only finder is active.
            payments = modules["auction"].payments
            payments.p2pkh_lock(bytes(20))
            payments.p2pk_lock(bytes.fromhex("0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"))
            _loaded_origins(source, project)
    def bind(function):
        @wraps(function)
        def call(*args, **kwargs):
            with approved_session(root), approved_imports(root):
                return function(*args, **kwargs)
        return call
    return SimpleNamespace(PairState=modules["auction"].PairState,
                           compile_pair=bind(modules["auction"].compile_pair),
                           compile_root=bind(modules["root"].compile_root),
                           LeaseState=modules["lease"].LeaseState,
                           compile_lease=bind(modules["lease"].compile_lease),
                           NamespaceContracts=modules["contracts"].NamespaceContracts)

def read_approved(path, digest):
    """Read locally approved JSON bytes; never derive approval from the object."""
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"{Path(path).name} differs from the approved digest")
    return json.loads(raw)
