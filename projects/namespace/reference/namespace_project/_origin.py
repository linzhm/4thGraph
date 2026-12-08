"""Bind namespace imports to the 4thGraph checkout containing this project."""
from importlib import import_module
from pathlib import Path
import sys

PROJECT_SOURCE = Path(__file__).resolve().parent
SOURCE = PROJECT_SOURCE.parents[3] / "src"
SOURCE = SOURCE.resolve()


def check_origins():
    """Reject previously loaded modules or package paths from another checkout."""
    for name, module in tuple(sys.modules.items()):
        if name == "fourthgraph" or name.startswith("fourthgraph."):
            approved = SOURCE
        elif name == "namespace_project" or name.startswith("namespace_project."):
            approved = PROJECT_SOURCE
        else:
            continue
        if module is None:
            raise ImportError(f"{name} is unavailable in the namespace checkout")
        filename = getattr(module, "__file__", None)
        if not filename or not Path(filename).resolve().is_relative_to(approved):
            raise ImportError(f"{name} was loaded outside the namespace checkout")
        for directory in getattr(module, "__path__", ()):
            if not Path(directory).resolve().is_relative_to(approved):
                raise ImportError(f"{name} has a package path outside the namespace checkout")


def load_fourthgraph(name):
    """Load a specific module from this checkout, never a cached foreign module."""
    if not name.startswith("fourthgraph."):
        raise ValueError("expected a 4thGraph module name")
    check_origins()
    # A later occurrence is insufficient: an earlier untrusted path could shadow it.
    if not sys.path or sys.path[0] != str(SOURCE):
        sys.path.insert(0, str(SOURCE))
    module = import_module(name)
    check_origins()
    return module
