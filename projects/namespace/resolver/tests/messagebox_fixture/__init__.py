"""Isolated SDK-authenticated MessageBox delivery for signed archive tests."""

from base64 import b64decode, b64encode
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
from queue import Empty, Queue
import signal
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Thread


@dataclass(frozen=True)
class MailboxDelivery:
    sender: str
    mailbox_id: str
    body: bytes
    encrypted_bytes: int


class MessageBox:
    def __init__(self, process, responses, errors):
        self._process, self._responses, self._errors = process, responses, errors
        ready = self._read("ready")
        self.origin = ready["origin"]
        self.server_identity = ready["server_identity"]
        self.identities = ready["identities"]

    def _read(self, status):
        try:
            line = self._responses.get(timeout=30)
        except Empty as error:
            raise RuntimeError("MessageBox fixture did not respond") from error
        if line is None:
            self._errors.seek(0)
            detail = self._errors.read(8192).decode("utf-8", errors="replace")
            raise RuntimeError(f"MessageBox fixture exited before replying: {detail}")
        result = json.loads(line)
        if result["status"] != status:
            raise RuntimeError(result.get("reason", f"unexpected MessageBox fixture response {result['status']}"))
        return result

    def _exchange(self, operation, status="ok", **fields):
        request = json.dumps({"op": operation, **fields}, separators=(",", ":")).encode("ascii")
        self._process.stdin.write(request + b"\n")
        self._process.stdin.flush()
        return self._read(status)

    def send(self, sender, recipient, body):
        """Send exact opaque bytes and return the durable mailbox delivery ID."""
        result = self._exchange("send", **{"from": sender, "to": recipient,
                                          "body": b64encode(body).decode("ascii")})
        return result["mailbox_id"]

    def receive(self, recipient):
        """Read the first bounded page. Reading carries no acknowledgement."""
        result = self._exchange("receive", recipient=recipient)
        if result["has_more"]:
            raise RuntimeError("MessageBox fixture exceeded its bounded first page")
        return tuple(MailboxDelivery(item["sender"], item["mailbox_id"], b64decode(item["body"], validate=True),
                                     item["encrypted_bytes"]) for item in result["messages"])

    def acknowledge(self, recipient, mailbox_id):
        """The caller explicitly invokes this after its durable YNS stage."""
        self._exchange("ack", recipient=recipient, mailbox_id=mailbox_id)

    def restart(self):
        ready = self._exchange("restart")
        if (ready["origin"], ready["server_identity"]) != (self.origin, self.server_identity):
            raise RuntimeError("MessageBox listener or identity changed across restart")


@contextmanager
def local_messagebox(harness, server, directory):
    """Run a native helper and own its subprocess group and private fixture files."""
    with TemporaryDirectory(prefix="yns-messagebox-", dir=directory) as root, TemporaryFile() as errors:
        command = [str(Path(binary).resolve(strict=True)) for binary in (harness, server)]
        with subprocess.Popen([*command, str(Path(root).resolve())], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=errors, start_new_session=True, env={}) as process:
            responses = Queue()

            def collect():
                while line := process.stdout.readline(64 * 1024):
                    if not line.endswith(b"\n"):
                        break
                    responses.put(line)
                responses.put(None)

            reader = Thread(target=collect, daemon=True)
            reader.start()
            try:
                box = MessageBox(process, responses, errors)
                yield box
                box._exchange("exit", status="stopped")
                if process.wait(timeout=5):
                    raise RuntimeError("MessageBox fixture did not exit cleanly")
            finally:
                if process.poll() is None:
                    process.stdin.close()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=5)
                reader.join(timeout=2)
