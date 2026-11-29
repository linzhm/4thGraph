"""Include Wasmtime's native engine and version metadata in frozen tools."""
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs


datas, binaries, hiddenimports = collect_all("wasmtime")
# PyInstaller's default lib*.so search misses Wasmtime's leading underscore.
# Preserve the package's platform/architecture directories on every target.
for binary in collect_dynamic_libs(
    "wasmtime", search_patterns=["_libwasmtime.so", "_libwasmtime.dylib", "_wasmtime.dll"]
):
    if binary not in binaries:
        binaries.append(binary)
