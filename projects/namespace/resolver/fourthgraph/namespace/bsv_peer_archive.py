"""Fetch one exact peer event under a whole-request process deadline."""

from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
import ssl
import subprocess
import sys
from urllib.parse import urlsplit


_REQUEST_SECONDS = 5


def fetch_event(endpoint, ca, size):
    command = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), endpoint, str(size)]
    if ca is not None:
        command.append(str(ca))
    try:
        result = subprocess.run(command, capture_output=True, timeout=_REQUEST_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("peer archive exceeded its event request deadline") from error
    if result.returncode:
        message = result.stderr[:256].decode("utf-8", errors="replace").strip()
        raise ValueError(message or "peer event archive request failed")
    if len(result.stdout) != size:
        raise ValueError("approved archive returned a different event length")
    return result.stdout


def _download(endpoint, size, ca=None):
    address = urlsplit(endpoint)
    if ca is None:
        connection = HTTPConnection(address.hostname, address.port, timeout=5)
    else:
        context = ssl.create_default_context(cafile=ca)
        connection = HTTPSConnection(address.hostname, address.port, timeout=5, context=context)
    try:
        connection.request("GET", address.path, headers={"Accept-Encoding": "identity"})
        reply = connection.getresponse()
        if reply.status != 200 or reply.getheader("Content-Encoding", "identity") != "identity":
            raise ValueError("approved archive did not supply an identity-encoded event")
        length = reply.getheader("Content-Length")
        if length is not None and length != str(size):
            raise ValueError("approved archive declared a different event length")
        return reply.read(size + 1)
    finally:
        connection.close()


if __name__ == "__main__":
    try:
        sys.stdout.buffer.write(_download(sys.argv[1], int(sys.argv[2]), *sys.argv[3:]))
    except (ValueError, OSError, HTTPException) as error:
        sys.exit(str(error)[:256])
