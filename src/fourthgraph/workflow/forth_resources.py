"""Read bounded bundled Forth sources without relying on filesystem package paths."""
from importlib.resources import files

from fourthgraph.workflow.path_verify import PathError

_MAX_SOURCE_BYTES = 1024 * 1024
_SOURCES = frozenset(('Solver.fth', 'complex_formula_host.fth', 'wide-reference.fth'))


def read_forth_source(name):
    """Read one allowed package resource, including from a wheel or zipapp."""
    if name not in _SOURCES:
        raise PathError('unknown bundled Forth source')
    try:
        with files('fourthgraph.workflow').joinpath(name).open('rb') as stream:
            raw = stream.read(_MAX_SOURCE_BYTES + 1)
    except (OSError, ModuleNotFoundError) as error:
        raise PathError(f'cannot read bundled Forth source {name}: {error}') from error
    if len(raw) > _MAX_SOURCE_BYTES:
        raise PathError(f'bundled Forth source {name} exceeds size limit')
    return raw
