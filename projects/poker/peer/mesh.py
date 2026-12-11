"""Loopback mesh with peer certificates pinned by public invitations."""

from datetime import datetime, timedelta, timezone
import os
import json
import socket
import ssl
from struct import pack, unpack
from time import monotonic, sleep

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


SEATS = 6
MAX_FRAME = 24 * 1024 * 1024
TIMEOUT = 120


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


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
    invites = [json.loads(item.read_bytes()) for item in paths]
    require([item["seat"] for item in invites] == list(range(seats)), "invalid invited seat order")
    for field in ("certificate", "identity", "port"):
        require(len({item[field] for item in invites}) == seats, f"duplicate invited {field}")
    return invites


class Mesh:
    def __init__(self, seat, seats, directory, public, identity):
        self.seat = seat
        self.peers = {}
        pem, cert_path, key_path = _certificate(seat, directory)
        with socket.socket() as listener:
            listener.settimeout(TIMEOUT)
            listener.bind(("127.0.0.1", 0))
            listener.listen(seats)
            # The operator-provisioned local invitation channel carries public pins only.
            invite = public / f"{seat}.json"
            pending = invite.with_suffix(".tmp")
            pending.write_bytes(encode({"seat": seat, "port": listener.getsockname()[1],
                                        "identity": identity, "certificate": pem}))
            pending.replace(invite)
            self.invites = _read_invites(public, seats)
            trust = "".join(item["certificate"] for item in self.invites)
            pins = {ssl.PEM_cert_to_DER_cert(item["certificate"]): item["seat"] for item in self.invites}

            def context(protocol):
                tls = ssl.SSLContext(protocol)
                tls.minimum_version = ssl.TLSVersion.TLSv1_3
                tls.check_hostname = False  # The invited leaf certificate is checked explicitly.
                tls.verify_mode = ssl.CERT_REQUIRED
                tls.load_cert_chain(cert_path, key_path)
                tls.load_verify_locations(cadata=trust)
                return tls

            client = context(ssl.PROTOCOL_TLS_CLIENT)
            server = context(ssl.PROTOCOL_TLS_SERVER)
            key_path.unlink()
            for peer in range(seat):
                conn = client.wrap_socket(socket.create_connection(("127.0.0.1", self.invites[peer]["port"]),
                                                                    timeout=TIMEOUT))
                require(pins.get(conn.getpeercert(binary_form=True)) == peer, "wrong invited peer certificate")
                self.peers[peer] = conn
            for _ in range(seat + 1, seats):
                incoming, _ = listener.accept()
                incoming.settimeout(TIMEOUT)
                conn = server.wrap_socket(incoming, server_side=True)
                peer = pins.get(conn.getpeercert(binary_form=True))
                require(peer is not None and peer > seat and peer not in self.peers, "unexpected inbound peer")
                self.peers[peer] = conn

    def close(self):
        for conn in self.peers.values():
            conn.close()

    def send(self, peer, kind, value):
        data = encode([kind, value])
        require(len(data) <= MAX_FRAME, "frame is too large")
        conn = self.peers[peer]
        conn.sendall(pack(">I", len(data)))
        conn.sendall(data)

    def receive(self, peer, kind):
        conn = self.peers[peer]
        length, = unpack(">I", _read_exact(conn, 4))
        require(0 < length <= MAX_FRAME, "invalid frame length")
        entry, value = json.loads(_read_exact(conn, length))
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
