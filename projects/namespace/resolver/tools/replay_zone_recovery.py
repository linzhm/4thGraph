"""Two isolated caches. Read only the two Zone entries in the saved v4 log."""
import hashlib
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
SOURCE = HERE.parent / "docs/offline-auction-five-v4.json"
NAME = "money.yes"
KEYS = [{"relative": "@", "kind": kind} for kind in ("YNSOFFLINE", "A")]


def resolver(request):
    # Each invocation gets a new verifier process, with no shared peer state.
    reply = subprocess.run([HERE / "target/debug/namespace-reference"],
                           input=json.dumps(request), text=True, capture_output=True, timeout=10)
    if reply.returncode:
        raise ValueError(reply.stderr.strip())
    return json.loads(reply.stdout)


def evidence(root, value):
    records = [{"key": KEYS[1], "value": value}]
    if resolver(dict(command="zone_root", records=records))["zone"] != root:
        raise ValueError("archive root mismatch")
    # Reconstruct only the ordinary apex guard and A opening from saved values.
    return tuple(json.dumps(dict(command="verify_zone_record", root=root, key=key,
        proof=resolver(dict(command="prove_zone_record", records=records, key=key))),
        sort_keys=True, separators=(",", ":")).encode() for key in KEYS)


def verified(root, packet):
    if len(packet) != 2:
        raise ValueError("incomplete evidence")
    answers = []
    for key, raw in zip(KEYS, packet, strict=True):
        request = json.loads(raw)
        if (request["command"], request["root"], request["key"]) != ("verify_zone_record", root, key):
            raise ValueError("wrong selected root or question")
        answers.append(resolver(request))
    if answers[0] != {"status": "record_absent"} or answers[1]["status"] != "record":
        raise ValueError("not an ordinary apex A record")
    return answers[1]["value"]


class Replica:
    def __init__(self, log):
        self.roots = (log["initial_zone"], log["updated_zone"])
        self.entries = {}

    def read(self, name, root):
        if name != NAME or root not in self.entries:
            raise ValueError("evidence unavailable")
        return self.entries[root]

    def catch_up(self, index, read):
        # The local log selects the version. A peer never supplies the order.
        root = self.roots[index]
        if index != len(self.entries):
            raise ValueError("unexpected local version")
        packet = read(NAME, root)
        verified(root, packet)
        self.entries[root] = tuple(bytes(memoryview(raw)) for raw in packet)

    def lookup(self, index):
        root = self.roots[index]
        packet = self.read(NAME, root)
        return dict(zone_root=root, value=verified(root, packet),
                    evidence_sha256=hashlib.sha256(b"\n".join(packet)).hexdigest())


def replay():
    log = json.loads(SOURCE.read_bytes())
    if log["name"] != NAME or log["chain_verified"] or log["scope"] != "unsigned_offline_fixture":
        raise ValueError("unexpected archive")
    a, b = Replica(log), Replica(log)
    saved = {root: evidence(root, log[key]) for root, key in zip(a.roots, ("before", "after"), strict=True)}

    def read(name, root):
        if name != NAME:
            raise ValueError("unknown name")
        return saved[root]

    a.catch_up(0, read)
    b.catch_up(0, read)
    initial = a.lookup(0)
    assert initial == b.lookup(0)
    a.catch_up(1, read)
    updated = a.lookup(1)
    assert b.lookup(0) == initial and updated != initial

    def corrupt(name, root):
        guard, record = a.read(name, root)
        request = json.loads(record)
        request["proof"]["value"] = initial["value"]
        return guard, json.dumps(request).encode()

    rejected = []
    for label, source in (("missing", b.read), ("stale", lambda n, _: a.read(n, a.roots[0])),
                          ("altered", corrupt)):
        try:
            b.catch_up(1, source)
        except ValueError as exc:
            rejected.append([label, str(exc)])
        else:
            raise AssertionError(label)
        assert a.roots[1] not in b.entries
    b.catch_up(1, a.read)
    recovered = b.lookup(1)
    assert updated == recovered and a.entries == b.entries
    print(json.dumps(dict(name=NAME, source=SOURCE.name, height=None, chain_verified=False,
                          initial_both=initial, A_after=updated, B_missed=initial["value"],
                          B_recovered=recovered, rejected=rejected), indent=2))


LEASED = "api.pay.mo"


class Peer:
    """In-process configured peer. Local heads authorize, notifications only wake."""
    def __init__(self, heads):
        self.heads = json.loads(json.dumps(heads))
        self.cache = {}
        self.online = True
        self.pulls = 0

    def read(self, name, root):
        if not self.online or name != LEASED or root not in self.cache:
            raise LookupError("leased evidence unavailable")
        return self.cache[root]

    def accept(self, packet):
        parent, child = self.heads[len(self.cache)]
        answer = resolver(dict(command="verify_leased_zone", parent=parent, child=child,
                               name=LEASED, kind="A", proof=json.loads(packet)))
        if answer["status"] != "record" or answer["authority"] != child:
            raise ValueError("no verified child record")
        self.cache[child["zone_root"]] = bytes(memoryview(packet))
        return answer["value"]

    def sync(self):
        while self.online and len(self.cache) < len(self.heads):
            root = self.heads[len(self.cache)][1]["zone_root"]
            try:
                packet = self.source.read(LEASED, root)
            except LookupError:
                return
            self.pulls += 1
            self.accept(packet)

    def publish(self, packet):
        self.accept(packet)
        if self.peer.online:
            self.peer.sync()

    def reconnect(self):
        self.online = True
        self.sync()

    def lookup(self):
        parent, child = self.heads[len(self.cache) - 1]
        packet = self.cache[child["zone_root"]]
        answer = resolver(dict(command="verify_leased_zone", parent=parent, child=child,
                               name=LEASED, kind="A", proof=json.loads(packet)))
        return answer["value"], hashlib.sha256(packet).hexdigest()


def leased_fixture():
    fixture = HERE / "scripts/namespace-app"
    parent, child = json.loads((fixture / "heads.json").read_bytes())
    original = (fixture / "proof.json").read_bytes()
    # Synthetic earlier child only. Keep the saved parent cut and final bytes intact.
    records = [dict(key=dict(relative="api", kind="A"), value="192.0.2.10")]
    old = dict(child, zone_root=resolver(dict(command="zone_root", records=records))["zone"],
               outpoint=dict(txid="33"*32, vout=0), target="34"*32, height=99)
    heads = [(dict(parent, target=old["target"], height=99), old), (parent, child)]
    earlier = json.loads(original)
    earlier["record"] = resolver(dict(command="prove_zone_record", records=records,
                                      key=records[0]["key"]))
    return heads, earlier, original


def leased_replay():
    heads, earlier, original = leased_fixture()
    child = heads[1][1]
    # Control run with both notifications delivered over the same local link.
    publisher, follower = Peer(heads), Peer(heads)
    publisher.peer, follower.source = follower, publisher
    publisher.publish(json.dumps(earlier).encode())
    publisher.publish(original)
    assert follower.pulls == 2 and follower.lookup() == publisher.lookup()

    a, b = Peer(heads), Peer(heads)
    a.peer, b.source = b, a
    a.publish(json.dumps(earlier).encode())
    assert b.pulls == 1 and a.lookup() == b.lookup()
    b.online = False
    a.publish(original)
    assert b.lookup()[0] == "192.0.2.10" and b.pulls == 1
    try:
        b.accept(json.dumps(earlier).encode())
    except ValueError as exc:
        stale = str(exc)
    else:
        raise AssertionError("stale proof accepted against new local head")
    assert len(b.cache) == 1
    b.reconnect()
    b.sync()
    assert b.lookup() == follower.lookup()
    assert b.pulls == 2 and a.cache == b.cache and a.lookup() == b.lookup()
    assert b.read(LEASED, child["zone_root"]) == original
    print(json.dumps(dict(name=LEASED, chain_verified=False, synthetic_heights=[99, 100],
                          online_control=follower.lookup()[0], first_notification="192.0.2.10", missed_push=True,
                          recovered=b.lookup(), pulls=b.pulls, stale_rejected=stale)))


if __name__ == "__main__":
    replay()
    leased_replay()
