"""Invoke one MOSAIC Poker application through its 9P request file."""

import argparse
import json
from pathlib import Path
from struct import pack, unpack, unpack_from
import subprocess

from mesh import encode


class NinePError(ValueError):
    pass


def wire_string(value):
    raw = value.encode("utf-8")
    return pack("<H", len(raw)) + raw


class Poker9P:
    def __init__(self, host, root, target, *, viewer=None):
        self.command = [str(host), "--root", str(root), "--target", target]
        self.viewer = viewer
        if viewer is not None:
            self.command.extend(("--viewer", viewer))
        self.process = None

    def __enter__(self):
        self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            version = self.exchange(100, pack("<I", 32768) + wire_string("9P2000"), tag=65535)
            size, count = unpack_from("<IH", version)
            if not 16432 <= size <= 32768 or version[6:] != b"9P2000" or count != 6:
                raise NinePError("MOSAIC did not negotiate the required 9P2000 message size")
            self.exchange(104, pack("<II", 1, 0xFFFFFFFF) + wire_string("poker") + wire_string(""))
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_):
        with self.process:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()

    def exchange(self, message, payload, *, tag=1):
        self.process.stdin.write(pack("<IBH", 7 + len(payload), message, tag) + payload)
        self.process.stdin.flush()
        header = self.process.stdout.read(7)
        if len(header) != 7:
            raise NinePError("MOSAIC 9P returned an incomplete header")
        size, reply, returned_tag = unpack("<IBH", header)
        if not 7 <= size <= 32768 or returned_tag != tag:
            raise NinePError("MOSAIC 9P returned an invalid frame")
        data = self.process.stdout.read(size - 7)
        if len(data) != size - 7:
            raise NinePError("MOSAIC 9P returned an incomplete body")
        if reply == 107:
            raise NinePError(data[2:].decode("utf-8", errors="replace"))
        if reply != message + 1:
            raise NinePError("unexpected MOSAIC 9P reply")
        return data

    def request(self, app, payload):
        if self.viewer is not None or app not in ("poker-lobby", "poker"):
            raise ValueError("unknown Poker App")
        raw = encode(payload)
        if len(raw) > 16 * 1024:
            raise ValueError("Poker App request exceeds 16 KiB")
        self.walk_file(("apps", app, "request"))
        try:
            self.exchange(112, pack("<IB", 2, 2))  # ORDWR
            written = self.exchange(118, pack("<IQI", 2, 0, len(raw)) + raw)
            if unpack("<I", written)[0] != len(raw):
                raise NinePError("MOSAIC did not accept the complete Poker App request")
            return self.read_file()
        finally:
            self.exchange(120, pack("<I", 2))

    def view_table(self):
        if self.viewer is None:
            raise ValueError("table views use the viewer-only Plan 9 export")
        self.walk_file(("apps", "poker-viewer", "table"))
        try:
            self.exchange(112, pack("<IB", 2, 0))  # OREAD
            return self.read_file()
        finally:
            self.exchange(120, pack("<I", 2))

    def walk_file(self, names):
        walked = self.exchange(110, pack("<IIH", 1, 2, len(names)) + b"".join(map(wire_string, names)))
        if unpack_from("<H", walked)[0] != len(names):
            raise NinePError("MOSAIC did not walk the complete Poker App path")

    def read_file(self):
        result = bytearray()
        while True:
            chunk = self.exchange(116, pack("<IQI", 2, len(result), 4096))
            count = unpack_from("<I", chunk)[0]
            if count != len(chunk) - 4 or len(result) + count > 16 * 1024:
                raise NinePError("invalid Poker App response length")
            if count == 0:
                return json.loads(result)
            result.extend(chunk[4:])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("target")
    parser.add_argument("app", choices=("poker-lobby", "poker"), nargs="?")
    parser.add_argument("request", type=json.loads, nargs="?")
    parser.add_argument("--viewer", metavar="ROOM_COMMITMENT", help="read the permitted public table view")
    args = parser.parse_args()
    if args.viewer is None and (args.app is None or args.request is None):
        parser.error("supply an app and request, or a viewer room commitment")
    if args.viewer is not None and (args.app is not None or args.request is not None):
        parser.error("viewer mode accepts only a room commitment")
    with Poker9P(args.host, args.root, args.target, viewer=args.viewer) as connection:
        response = connection.view_table() if args.viewer is not None else connection.request(args.app, args.request)
    print(json.dumps(response, separators=(",", ":")))
    return int("error" in response)


if __name__ == "__main__":
    raise SystemExit(main())
