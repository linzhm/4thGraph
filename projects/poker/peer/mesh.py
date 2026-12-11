"""Direct TLS mesh with peer certificates pinned by public invitations."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import json
import os
import re
import socket
import ssl
from struct import pack, unpack
from time import monotonic, sleep
from zlib import compress, decompressobj

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


SEATS = 6
MAX_FRAME = 24 * 1024 * 1024
TIMEOUT = 120
LOOPBACK = "127.0.0.1"
PRIVATE_NETWORKS = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
TAILNET_SHARED_ADDRESS_SPACE = IPv4Network("100.64.0.0/10")


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def parse_endpoint(value):
    host, _, port = value.partition(":")
    address = IPv4Address(host)
    require(address.is_loopback or address in TAILNET_SHARED_ADDRESS_SPACE or
            any(address in network for network in PRIVATE_NETWORKS),
            "direct invitations require a loopback, RFC 1918, or Tailscale IPv4 address")
    require(port.isascii() and port.isdecimal() and 1 <= int(port) <= 65535, "expected IPv4:port")
    return str(address), int(port)


def _endpoint(invite):
    return invite.get("host", LOOPBACK), invite["port"]


def _fingerprint(invite):
    return sha256(ssl.PEM_cert_to_DER_cert(invite["certificate"])).hexdigest()


def _write_invite(path, invite):
    pending = path.with_suffix(".tmp")
    pending.write_bytes(encode(invite))
    pending.replace(path)


def _certificate(seat, path):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"poker-406-seat-{seat}")])
    now = datetime.now(timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=1))
                   .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                   .sign(key, hashes.SHA256()))
    key_path = path / "tls.key"
    with open(key_path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as file:
        file.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    pem = certificate.public_bytes(serialization.Encoding.PEM)
    cert_path = path / "tls.crt"
    cert_path.write_bytes(pem)
    return pem.decode(), cert_path, key_path


def _read_exact(conn, count):
    buffer = bytearray(count)
    remaining = memoryview(buffer)
    while len(remaining):
        got = conn.recv_into(remaining)
        if not got:
            raise EOFError("peer disconnected before completing its frame")
        remaining = remaining[got:]
    return buffer


def _read_invites(path, seats):
    paths = [path / f"{seat}.json" for seat in range(seats)]
    deadline = monotonic() + TIMEOUT
    while not all(item.is_file() for item in paths):
        if monotonic() >= deadline:
            raise TimeoutError("public invitations did not arrive")
        sleep(0.02)
    return [json.loads(item.read_bytes()) for item in paths]


def _check_roster(invites, seats):
    require([item["seat"] for item in invites] == list(range(seats)), "invalid invited seat order")
    require(len({_endpoint(item) for item in invites}) == seats, "duplicate invited endpoint")
    require(len({item["identity"] for item in invites}) == seats, "duplicate invited identity")
    require(len({_fingerprint(item) for item in invites}) == seats, "duplicate invited certificate")


def _direct_invites(public, own, seats, console):
    own_path = public / f"{own['seat']}.json"
    _write_invite(own_path, own)
    console.offer_invite(own_path, f"{own['host']}:{own['port']}", own["identity"], _fingerprint(own))
    invites = []
    for peer in range(seats):
        if peer == own["seat"]:
            invites.append(own)
            continue
        path = public / f"{peer}.json"
        endpoint, identity, fingerprint = console.approve_invite(path, peer)
        invite = json.loads(path.read_bytes())
        require(isinstance(invite, dict) and set(invite) == {"seat", "seats", "host", "port", "identity", "certificate"}
                and type(invite["seat"]) is int and invite["seat"] == peer
                and type(invite["seats"]) is int and invite["seats"] == seats, "invalid direct invitation")
        host, port = _endpoint(invite)
        require(type(port) is int and parse_endpoint(f"{host}:{port}") == (host, port), "invalid invited endpoint")
        require(isinstance(invite["identity"], str) and re.fullmatch(r"0[23][0-9a-f]{64}", invite["identity"])
                and invite["identity"] == identity and _fingerprint(invite) == fingerprint
                and parse_endpoint(endpoint) == (host, port), "invitation pin mismatch")
        invites.append(invite)
    return invites


def _dial(endpoint, local):
    deadline = monotonic() + TIMEOUT
    source = (local[0], 0) if local is not None else None
    while True:
        try:
            return socket.create_connection(endpoint, timeout=max(0.001, deadline - monotonic()), source_address=source)
        except ConnectionRefusedError:
            if local is None or monotonic() >= deadline:
                raise
            sleep(0.05)


class Mesh:
    def __init__(self, seat, seats, directory, public, identity, endpoint=None, console=None):
        self.seat = seat
        self.peers = {}
        pem, cert_path, key_path = _certificate(seat, directory)
        with socket.socket() as listener:
            listener.settimeout(TIMEOUT)
            try:
                own = {"seat": seat, "identity": identity, "certificate": pem}
                if endpoint is None:
                    listener.bind((LOOPBACK, 0))
                    listener.listen(seats)
                    _write_invite(public / f"{seat}.json", {**own, "port": listener.getsockname()[1]})
                    self.invites = _read_invites(public, seats)
                else:
                    host, port = endpoint
                    self.invites = _direct_invites(public, {**own, "seats": seats, "host": host, "port": port}, seats, console)
                _check_roster(self.invites, seats)
                self.compress_frames = endpoint is not None and all(
                    IPv4Address(_endpoint(invite)[0]) in TAILNET_SHARED_ADDRESS_SPACE
                    for invite in self.invites
                )
                trust = "".join(item["certificate"] for item in self.invites)
                client = self._context(ssl.PROTOCOL_TLS_CLIENT, cert_path, key_path, trust)
                server = self._context(ssl.PROTOCOL_TLS_SERVER, cert_path, key_path, trust)
            finally:
                key_path.unlink()
            if endpoint is not None:
                listener.bind(endpoint)
                listener.listen(seats)
            try:
                self._connect(listener, client, server, seats, endpoint)
            except BaseException:
                self.close()
                raise

    @staticmethod
    def _context(protocol, cert_path, key_path, trust):
        tls = ssl.SSLContext(protocol)
        tls.minimum_version = ssl.TLSVersion.TLSv1_3
        tls.check_hostname = False  # The invited leaf certificate is checked explicitly.
        tls.verify_mode = ssl.CERT_REQUIRED
        tls.load_cert_chain(cert_path, key_path)
        tls.load_verify_locations(cadata=trust)
        return tls

    def _connect(self, listener, client, server, seats, endpoint):
        pins = {ssl.PEM_cert_to_DER_cert(item["certificate"]): item["seat"] for item in self.invites}
        for peer in range(self.seat):
            raw = _dial(_endpoint(self.invites[peer]), endpoint)
            raw.settimeout(TIMEOUT)
            conn = client.wrap_socket(raw)
            if pins.get(conn.getpeercert(binary_form=True)) != peer:
                conn.close()
                raise ValueError("wrong invited peer certificate")
            self.peers[peer] = conn
        for _ in range(self.seat + 1, seats):
            incoming, _ = listener.accept()
            incoming.settimeout(TIMEOUT)
            conn = server.wrap_socket(incoming, server_side=True)
            peer = pins.get(conn.getpeercert(binary_form=True))
            if peer is None or peer <= self.seat or peer in self.peers:
                conn.close()
                raise ValueError("unexpected inbound peer")
            self.peers[peer] = conn

    def close(self):
        for conn in self.peers.values():
            conn.close()

    def public_roster(self):
        return [{"seat": invite["seat"], "endpoint": "{}:{}".format(*_endpoint(invite)),
                 "identity_key": invite["identity"], "certificate_sha256": _fingerprint(invite)}
                for invite in self.invites]

    def send(self, peer, kind, value):
        data = encode([kind, value])
        require(len(data) <= MAX_FRAME, "frame is too large")
        if self.compress_frames:
            data = compress(data, level=1)
            require(len(data) <= MAX_FRAME, "compressed frame is too large")
        conn = self.peers[peer]
        conn.sendall(pack(">I", len(data)))
        conn.sendall(data)

    def receive(self, peer, kind):
        conn = self.peers[peer]
        length, = unpack(">I", _read_exact(conn, 4))
        require(0 < length <= MAX_FRAME, "invalid frame length")
        data = _read_exact(conn, length)
        if self.compress_frames:
            decoder = decompressobj()
            data = decoder.decompress(data, MAX_FRAME + 1)
            require(len(data) <= MAX_FRAME and decoder.eof and not decoder.unused_data,
                    "invalid compressed frame")
        entry, value = json.loads(data)
        require(entry == kind, f"unexpected message from seat {peer}: expected {kind}")
        return value

    def exchange(self, kind, value_for):
        messages = {}
        for peer in sorted(self.peers):
            if self.seat < peer:
                self.send(peer, kind, value_for(peer))
                messages[peer] = self.receive(peer, kind)
            else:
                messages[peer] = self.receive(peer, kind)
                self.send(peer, kind, value_for(peer))
        return messages

    def broadcast(self, kind, sender, value=None):
        if sender != self.seat:
            return self.receive(sender, kind)
        for peer in self.peers:
            self.send(peer, kind, value)
        return value

    def agree(self, kind, value):
        require(all(item == value for item in self.exchange(kind, lambda _: value).values()),
                f"peers disagree on {kind}")
