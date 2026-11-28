"""Compile the documented counter contract to an authorized successor lock.

This exploratory profile accepts only the documented ``ADVANCE?`` computation.
The role key is supplied by the deployer and signing remains external.
"""

from dataclasses import dataclass
from hashlib import sha256

from fourthgraph.bsv.script import asm, is_compressed_public_key, number, push
from fourthgraph.bsv.transaction import Transaction, hash256, preimage_forkid
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.compiler.source import SourceCompiler
from fourthgraph.workflow.protocol import FLAG, Outpoint, SignRequest, authorize, check_version, field


_REFERENCE = ': reference ( cell -- cell cell ) DUP 100 U< IF 1+ 0 0= ELSE 0 THEN ;'
_REFERENCE_CODE = compile_word(SourceCompiler(_REFERENCE).words['reference'], check_input_ranges=False).script
_LIBRARY = 'REQUIRE stdlib/wallet/pels-verify.fth\n'
_STATE_BYTES = 5


def _matches_contract(contract):
    """Keep unsupported contract semantics out of this profile."""
    if (not contract.accept_flag or contract.authorizers != ('holder',)
            or len(contract.inputs) != 1 or len(contract.outputs) != 1):
        raise ValueError('counter profile requires one input, one output, holder, and acceptance flag')
    incoming, outgoing = contract.inputs[0], contract.outputs[0]
    if (incoming.type != 'u32' or outgoing.type != 'u32'
            or incoming.visibility != 'public' or outgoing.visibility != 'public'
            or incoming.place != outgoing.place):
        raise ValueError('counter profile requires public u32 input and successor in the same place')
    if (contract.word.takes, contract.word.gives) != (('cell',), ('cell', 'cell')):
        raise ValueError('counter word must have one input and next plus flag outputs')
    compiled = compile_word(contract.word, check_input_ranges=False).script
    if compiled != _REFERENCE_CODE:
        raise ValueError('counter profile supports only the documented ADVANCE? relation')
    return compiled


def _range_check():
    return asm('OP_DUP OP_0') + number(1 << 32) + asm('OP_WITHIN OP_VERIFY')


def _successor_code(word_code, owner_key, fee_sats):
    # Runtime before prefix: signature tail head state. The checksig and PELS
    # binding both use the code after the state separator as their scriptCode.
    prefix = (asm('OP_DEPTH OP_4 OP_NUMEQUALVERIFY OP_3 OP_ROLL') + authorize(owner_key)
              + asm('OP_OVER') + field(0, 4) + check_version((2,)))
    # The library leaves scriptCode and the preimage head on the alt stack.
    # Preserve amount above them while the compiled ordinary word executes.
    rule = (asm('OP_TOALTSTACK OP_BIN2NUM') + _range_check() + word_code
            + asm('OP_VERIFY') + _range_check() + number(_STATE_BYTES) + asm('OP_NUM2BIN OP_FROMALTSTACK')
            + number(fee_sats) + asm('OP_SUB OP_DUP OP_0 OP_GREATERTHAN OP_VERIFY')
            + number(8) + asm('OP_NUM2BIN'))
    return ScriptBuilder(_LIBRARY).emit('pels-verify', prefix, rule) + asm('OP_DROP OP_1')


@dataclass(frozen=True)
class CounterLock:
    state: int
    owner_key: bytes
    code: bytes
    source_sha256: str
    fee_sats: int
    role: str = 'holder'

    @property
    def script(self):
        return push(self.state.to_bytes(_STATE_BYTES, 'little')) + asm('OP_CODESEPARATOR') + self.code

    @property
    def code_sha256(self):
        return sha256(self.code).hexdigest()

    def successor(self, state):
        if type(state) is not int or not 0 <= state < 1 << 32:
            raise ValueError('successor state must be u32')
        return push(state.to_bytes(_STATE_BYTES, 'little')) + asm('OP_CODESEPARATOR') + self.code

    def signing_request(self, parent, tx):
        if not isinstance(parent, Transaction) or not isinstance(tx, Transaction):
            raise ValueError('expected actual parent and unsigned transaction')
        if (tx.version != 2 or len(tx.inputs) != 1 or len(tx.outputs) != 1
                or tx.inputs[0].script):
            raise ValueError('counter requires a version 2 transaction with one unsigned input and one output')
        txin = tx.inputs[0]
        if txin.txid != parent.txid_wire() or not 0 <= txin.vout < len(parent.outputs):
            raise ValueError('input must identify the actual parent output')
        previous = parent.outputs[txin.vout]
        if previous.script != self.script:
            raise ValueError('actual parent does not have this counter lock')
        preimage = preimage_forkid(tx, 0, previous.value, self.code, FLAG)
        return SignRequest('counter', Outpoint(txin.txid, txin.vout), self.role, self.owner_key, FLAG,
                           hash256(preimage), tx, previous, (), 0)

    def seal(self, parent, tx, sign):
        """Call an external signer and assemble its signature and context witness."""
        request = self.signing_request(parent, tx)
        signature = sign(request)
        if not isinstance(signature, bytes) or not signature:
            raise ValueError('signer must return a nonempty DER signature')
        preimage = preimage_forkid(tx, 0, request.previous_output.value, self.code, FLAG)
        witness = push(signature + bytes([FLAG])) + push(preimage[-8:]) + push(preimage[:-40])
        return tx.with_script(0, witness)


def compile_counter(contract, *, state, owner_key, fee_sats=1000):
    """Compile a validated single-state contract to a BIP143 ALL successor lock."""
    if type(state) is not int or not 0 <= state < 1 << 32:
        raise ValueError('initial state must be u32')
    if not is_compressed_public_key(owner_key):
        raise ValueError('holder key must be a valid compressed secp256k1 key')
    if type(fee_sats) is not int or not 0 < fee_sats < 1 << 32:
        raise ValueError('fixed fee must be a positive u32 amount')
    compiled = _matches_contract(contract)
    return CounterLock(state, owner_key, _successor_code(compiled, owner_key, fee_sats),
                       contract.source_sha256, fee_sats)
