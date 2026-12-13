"""Reuse a local host for pinned WASM code while verifying every request anew."""

import os
from pathlib import Path
import re
from selectors import DefaultSelector, EVENT_READ, EVENT_WRITE
from struct import pack, unpack
import subprocess
from threading import RLock
from time import monotonic


CALL = Path(__file__).resolve().parents[1] / "namespace" / "call.mjs"
MAX_APPLICATION = 8 * 1024 * 1024
MAX_NATIVE_TAIL = 24 * 1024 * 1024
NAME = re.compile(r"[a-zA-Z0-9_-]{1,255}\Z")


def _ready(selector, deadline):
    remaining = deadline - monotonic()
    if remaining <= 0 or not selector.select(remaining):
        raise TimeoutError("local WASM worker exceeded the request deadline")


class WasmSession:
    """A sequential worker for a single manifest approval. Use as a context manager."""

    def __init__(self, manifest, manifest_sha256, *, timeout=30):
        if not re.fullmatch(r"[0-9a-f]{64}", manifest_sha256):
            raise ValueError("invalid manifest SHA-256")
        if timeout <= 0:
            raise ValueError("WASM request deadline must be positive")
        self._approval = (Path(manifest).resolve(strict=True), manifest_sha256)
        self.timeout = timeout
        self._worker = None
        self._lock = RLock()

    def __enter__(self):
        with self._lock:
            if self._worker is not None:
                raise ValueError("local WASM worker is already open")
            manifest, digest = self._approval
            self._worker = subprocess.Popen(
                ("node", "--no-warnings", str(CALL), str(manifest), digest, "--session"),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
            )
            try:
                os.set_blocking(self._worker.stdin.fileno(), False)
                os.set_blocking(self._worker.stdout.fileno(), False)
            except OSError:
                self.close(abort=True)
                raise
        return self

    def __exit__(self, *_):
        self.close()

    def close(self, *, abort=False):
        with self._lock:
            worker, self._worker = self._worker, None
            if worker is None:
                return
            worker.stdin.close()
            try:
                if abort and worker.poll() is None:
                    worker.kill()
                worker.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()
            finally:
                worker.stdout.close()

    def approved_for(self, manifest, manifest_sha256):
        return self._approval == (Path(manifest).resolve(), manifest_sha256)

    def _write(self, parts, deadline):
        with DefaultSelector() as selector:
            selector.register(self._worker.stdin, EVENT_WRITE)
            for part in parts:
                remaining = memoryview(part)
                while remaining:
                    _ready(selector, deadline)
                    written = self._worker.stdin.write(remaining)
                    if written == 0:
                        raise OSError("local WASM worker stopped accepting the request")
                    if written is not None:
                        remaining = remaining[written:]

    def _read(self, size, deadline):
        result = bytearray(size)
        remaining = memoryview(result)
        with DefaultSelector() as selector:
            selector.register(self._worker.stdout, EVENT_READ)
            while remaining:
                _ready(selector, deadline)
                read = self._worker.stdout.readinto(remaining)
                if read == 0:
                    raise OSError("local WASM worker closed before completing the reply")
                if read is not None:
                    remaining = remaining[read:]
        return bytes(result)

    def call(self, component, operation, request):
        with self._lock:
            return self._call(component, operation, request)

    def _call(self, component, operation, request):
        if self._worker is None:
            raise ValueError("local WASM worker is closed")
        if not NAME.fullmatch(component) or not NAME.fullmatch(operation):
            raise ValueError("invalid WASM component or export name")
        limit = MAX_APPLICATION
        if component == "confirmation" and operation in ("verify_native_tail", "verify_outpoint_tail", "verify_lease_suffix"):
            limit = MAX_NATIVE_TAIL
        if not 0 < len(request) <= limit:
            raise ValueError("request exceeds WASM ABI bounds")
        label = bytes((len(component), len(operation))) + component.encode("ascii") + operation.encode("ascii")
        deadline = monotonic() + self.timeout
        try:
            self._write((pack("<I", len(label) + len(request)), label, request), deadline)
            status, length = unpack("<BI", self._read(5, deadline))
            if status not in (0, 1) or not 0 < length <= (4096 if status else limit):
                raise OSError("local WASM worker returned an invalid reply frame")
            payload = self._read(length, deadline)
        except BaseException:
            self.close(abort=True)
            raise
        if status:
            raise ValueError(payload.decode("utf-8", errors="replace"))
        return payload
