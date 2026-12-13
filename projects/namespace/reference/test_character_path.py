"""Character Path construction tests. The signer keys are public test fixtures."""
from dataclasses import replace
import unittest

from namespace_project.path import ALPHABET, PathState, compile_path, tx, script
from namespace_project.root import compile_root
from namespace_project.auction import payments
from namespace_project._fixture import _key, funding_witness


def sample():
    _, _, owner = _key(3)
    root = compile_root(chain_id=bytes(32), payout_hash=owner)
    free = tx.Output(root.pair.credential_amount, root.free_lock)
    return root, compile_path(free)


def inputs(path, nonce):
    key, public, _ = _key(7)
    parent = tx.Transaction((tx.Input(bytes([nonce]) * 32, 0),), (path.path(PathState()),))
    sponsor = tx.Transaction((tx.Input(bytes([nonce + 1]) * 32, 0),),
                             (tx.Output(30000, payments.p2pk_lock(public)),))
    def signer(_parent, _candidate, _index, digest):
        return funding_witness(key, digest, 0x41, script.push)
    return parent, sponsor, signer


class PathTests(unittest.TestCase):
    def setUp(self):
        self.root, self.path = sample()
        self.parent, self.sponsor, self.signer = inputs(self.path, 1)

    def test_actual_free_and_sibling_outputs(self):
        p = self.path
        m = p.candidate(self.parent, 0, self.sponsor, 0, "m")
        self.assertEqual(m.outputs[0], tx.Output(self.root.pair.credential_amount, self.root.free_lock))
        signed = p.sign(m, self.parent, self.sponsor, "m", self.signer, min_fee=1, max_fee=10000)
        self.assertEqual(len(signed.inputs), 2)
        self.assertEqual(p.state(signed.outputs[2]).prefix, b"m")
        self.assertEqual(p.state(signed.outputs[1]).mask[ALPHABET.index(ord("m"))], 1)
        o = p.candidate(signed, 2, self.sponsor, 0, "o")
        self.assertEqual(p.state(o.outputs[-1]).prefix, b"mo")
        b = p.candidate(signed, 1, self.sponsor, 0, "b")
        self.assertEqual(p.state(b.outputs[-1]).prefix, b"b")
        with self.assertRaises(ValueError): p.candidate(signed, 1, self.sponsor, 0, "m")

    def test_sign_binds_inputs_outputs_fee_and_free(self):
        p = self.path
        c = p.candidate(self.parent, 0, self.sponsor, 0, "m")
        altered = replace(c, outputs=(tx.Output(c.outputs[0].value + 1, c.outputs[0].script),) + c.outputs[1:])
        with self.assertRaises(ValueError): p.sign(altered, self.parent, self.sponsor, "m", self.signer, min_fee=1, max_fee=10000)
        with self.assertRaises(ValueError): p.sign(c, self.parent, self.parent, "m", self.signer, min_fee=1, max_fee=10000)
        with self.assertRaises(ValueError): p.sign(c, self.parent, self.sponsor, "m", self.signer, min_fee=10000, max_fee=10001)
        other = compile_path(tx.Output(self.root.pair.credential_amount + 1, self.root.free_lock))
        self.assertNotEqual(p.code, other.code)
        with self.assertRaises(ValueError): other.state(self.parent.outputs[0])

    def test_label_boundaries_and_canonical_push(self):
        with self.assertRaises(ValueError): PathState().expand("-")
        with self.assertRaises(ValueError): PathState(b"a" * 62).expand("-")
        with self.assertRaises(ValueError): PathState(b"a" * 63).expand("b")
        with self.assertRaises(ValueError): PathState().expand("中")
        hyphen = PathState(b"a").expand("-")[2]
        self.assertEqual(hyphen.prefix, b"a-")
        self.assertEqual(len(self.path.outputs(PathState(b"a"), "-")), 2)
        for n in (0, 38, 39, 63):
            state = PathState(b"a" * n)
            self.assertEqual(self.path.state(self.path.path(state)), state)
        malformed = self.path.path(PathState())
        with self.assertRaises(ValueError): self.path.state(tx.Output(malformed.value, b"\x4c\x25" + malformed.script[1:]))


if __name__ == "__main__": unittest.main()
