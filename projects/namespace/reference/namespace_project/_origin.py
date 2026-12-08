"""Bind namespace imports to the 4thGraph checkout containing this project."""
from importlib import import_module
from importlib.util import spec_from_file_location
from pathlib import Path
import sys
from threading import RLock

PROJECT_SOURCE = Path(__file__).resolve().parent
SOURCE = PROJECT_SOURCE.parents[3] / "src"
SOURCE = SOURCE.resolve()
_BIND_LOCK = RLock()


class _PackageFinder:
    """Temporarily route just the top-level 4thGraph import to this checkout."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname != "fourthgraph":
            return None
        package = SOURCE / "fourthgraph" / "__init__.py"
        return spec_from_file_location(fullname, package, submodule_search_locations=[str(package.parent)])


def check_origins():
    """Reject previously loaded modules or package paths from another checkout."""
    for name, module in tuple(sys.modules.items()):
        if name == "fourthgraph" or name.startswith("fourthgraph."):
            approved = SOURCE / "fourthgraph"
        elif name == "namespace_project" or name.startswith("namespace_project."):
            approved = PROJECT_SOURCE
        else:
            continue
        if module is None:
            raise ImportError(f"{name} is unavailable in the namespace checkout")
        filename = getattr(module, "__file__", None)
        if not filename or not Path(filename).resolve().is_relative_to(approved):
            raise ImportError(f"{name} was loaded outside the namespace checkout")
        if name == "fourthgraph" and Path(filename).resolve() != approved / "__init__.py":
            raise ImportError("fourthgraph was loaded outside the namespace checkout's package")
        for directory in getattr(module, "__path__", ()):
            if not Path(directory).resolve().is_relative_to(approved):
                raise ImportError(f"{name} has a package path outside the namespace checkout")
        if name == "fourthgraph":
            paths = tuple(Path(path).resolve() for path in getattr(module, "__path__", ()))
            if paths != (approved,):
                raise ImportError("fourthgraph has a package path outside the namespace checkout")


def load_fourthgraph(name):
    """Load a specific module from this checkout, never a cached foreign module."""
    if not name.startswith("fourthgraph."):
        raise ValueError("expected a 4thGraph module name")
    check_origins()
    # A narrow finder lets the normal import machinery serialize concurrent
    # imports, without exposing the source root to unrelated imports.
    with _BIND_LOCK:
        check_origins()
        if "fourthgraph" not in sys.modules:
            finder = _PackageFinder()
            sys.meta_path.insert(0, finder)
            try:
                import_module("fourthgraph")
            finally:
                sys.meta_path.remove(finder)
            check_origins()
    module = import_module(name)
    check_origins()
    return module
