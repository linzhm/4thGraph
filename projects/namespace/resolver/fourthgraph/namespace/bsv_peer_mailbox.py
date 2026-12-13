"""Bounded local process interface for an operator's authenticated mailbox."""

import os
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ, EVENT_WRITE
import subprocess
from time import monotonic

from bsv_zone_io import decode, json_bytes


MAX_MAILBOX_BODY = 8192
MAX_MAILBOX_PAGE = 8
_MAX_LINE = 128 * 1024


class PeerMailbox:
    """Own one adapter process. Start again after a broken transport session."""

    def __init__(self, command, identity, *, timeout=12):
        if (type(command) is not list or not command or len(command) > 16
                or any(type(arg) is not str or not arg or "\0" in arg for arg in command)
                or not Path(command[0]).is_absolute()):
            raise ValueError("mailbox command must name an absolute executable and its arguments")
        self.command = list(command)
        self.identity = identity
        self.timeout = timeout
        self.process = None

    def _poll(self, stream, event, deadline):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("mailbox adapter exceeded its response deadline")
        with DefaultSelector() as waiter:
            waiter.register(stream, event)
            if not waiter.select(remaining):
                raise TimeoutError("mailbox adapter exceeded its response deadline")

    def _read(self, deadline):
        stream = self.process.stdout
        line = bytearray()
        while len(line) < _MAX_LINE:
            self._poll(stream, EVENT_READ, deadline)
            chunk = os.read(stream.fileno(), min(8192, _MAX_LINE - len(line)))
            if not chunk:
                raise OSError("mailbox adapter closed its response stream")
            line.extend(chunk)
            if b"\n" in chunk:
                if line.count(b"\n") != 1 or not line.endswith(b"\n"):
                    raise ValueError("mailbox adapter returned unsolicited data")
                result = decode(bytes(line))
                if type(result) is not dict:
                    raise ValueError("expected a mailbox adapter response object")
                return result
        raise ValueError("mailbox adapter response exceeds its byte bound")

    def _start(self, deadline):
        self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, env={}, bufsize=0)
        os.set_blocking(self.process.stdin.fileno(), False)
        if self._read(deadline) != {"status": "ready", "identity": self.identity}:
            raise ValueError("mailbox adapter does not match the operator's configured identity")

    def request(self, operation, **fields):
        packet = json_bytes({"op": operation, **fields}) + b"\n"
        if len(packet) > _MAX_LINE:
            raise ValueError("mailbox adapter request exceeds its byte bound")
        deadline = monotonic() + self.timeout
        try:
            if self.process is None:
                self._start(deadline)
            stream = self.process.stdin
            rest = memoryview(packet)
            while rest:
                self._poll(stream, EVENT_WRITE, deadline)
                try:
                    written = os.write(stream.fileno(), rest)
                except BlockingIOError:
                    continue
                rest = rest[written:]
            result = self._read(deadline)
        except (OSError, ValueError):
            self.close()
            raise
        if result.get("status") != "ok":
            reason = result.get("reason", "invalid mailbox adapter response")
            raise OSError(str(reason)[:256])
        return result

    def close(self):
        process, self.process = self.process, None
        if process is None:
            return
        process.stdin.close()
        try:
            process.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        finally:
            process.stdout.close()
