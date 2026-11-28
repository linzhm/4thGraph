"""A bounded, explicitly splittable three-stage counter experiment.

Only a byte-exact pair of u32-wrapping stages and an unconditional final flag
are eligible. Each phase preserves the same PELS successor code and holder.
This is an experimental profile, not a general contract lowering.
"""
from dataclasses import dataclass
from hashlib import sha256

from fourthgraph.bsv.script import asm, is_compressed_public_key, number, push
from fourthgraph.bsv.transaction import Transaction, hash256, preimage_forkid
from fourthgraph.compiler.contract_frontend import linear_stages
from fourthgraph.compiler.lowering import compile_word
from fourthgraph.compiler.script_builder import ScriptBuilder
from fourthgraph.compiler.source import SourceCompiler
from fourthgraph.workflow.protocol import FLAG, Outpoint, SignRequest, authorize, check_version, field


_LIBRARY = 'REQUIRE stdlib/wallet/pels-verify.fth\n'
_REFERENCE = '''
: add ( cell -- cell ) 1+ DUP 4294967296 = IF DROP 0 THEN ;
: scale ( cell -- cell ) DUP + DUP 4294967296 U< 0= IF 4294967296 - THEN ;
: accept ( cell -- cell cell ) 0 0= ;
'''
_ref_words = SourceCompiler(_REFERENCE).words
_ALLOWED = tuple(compile_word(_ref_words[name], check_input_ranges=False).script
                 for name in ('add', 'scale', 'accept'))
_U32 = 1 << 32


def _stages(contract):
    if (not contract.accept_flag or len(contract.inputs) != 1 or len(contract.outputs) != 1
            or contract.authorizers != ('holder',)):
        raise ValueError('profile requires one state, one successor, holder authorization and flag')
    incoming, outgoing = contract.inputs[0], contract.outputs[0]
    if (incoming.type, incoming.visibility, incoming.place) != ('u32', 'public', outgoing.place):
        raise ValueError('profile requires public u32 input and successor in the same place')
    if (outgoing.type, outgoing.visibility) != ('u32', 'public'):
        raise ValueError('profile requires public u32 successor')
    stages = linear_stages(contract)
    if len(stages) != 3:
        raise ValueError('profile requires exactly three named word calls')
    compiled = tuple(compile_word(stage.word, check_input_ranges=False).script for stage in stages)
    if compiled != _ALLOWED:
        raise ValueError('profile supports only checked u32 wrapping add, scale and unconditional acceptance')
    return stages, compiled


def _check_u32():
    return asm('OP_DUP OP_0') + number(_U32) + asm('OP_WITHIN OP_VERIFY')


def _branch(phase, body, remaining_fee, alternative):
    # Main stack is value phase. The alternative consumes that same shape.
    return (asm('OP_DUP') + number(phase) + asm('OP_NUMEQUAL OP_IF OP_DROP')
            + body + number(remaining_fee) + asm('OP_TOALTSTACK OP_ELSE')
            + alternative + asm('OP_ENDIF'))


def _code(compiled, owner, fee, mode):
    prefix = (asm('OP_DEPTH OP_4 OP_NUMEQUALVERIFY OP_3 OP_ROLL') + authorize(owner)
              + asm('OP_OVER') + field(0, 4) + check_version((2,)))
    # Every packed state contains a 32-bit value and a small nonnegative phase.
    decode = (asm('OP_TOALTSTACK OP_BIN2NUM OP_DUP OP_0')
              + number(3 * _U32) + asm('OP_WITHIN OP_VERIFY OP_DUP')
              + number(_U32) + asm('OP_MOD OP_SWAP') + number(_U32) + asm('OP_DIV'))
    reject = asm('OP_2DROP OP_0 OP_VERIFY')
    if mode == 'fused':
        body = b''.join(compiled) + asm('OP_VERIFY') + _check_u32()
        select = _branch(0, body, fee * 3, reject)
    elif mode == 'serial':
        final = compiled[2] + asm('OP_VERIFY') + _check_u32()
        middle = compiled[1] + _check_u32() + number(2 * _U32) + asm('OP_ADD')
        first = compiled[0] + _check_u32() + number(_U32) + asm('OP_ADD')
        select = _branch(0, first, fee * 3,
                         _branch(1, middle, fee * 2, _branch(2, final, fee, reject)))
    else:
        raise ValueError('unknown partition mode')
    # The threshold ensures enough value for all remaining fees, not merely
    # the next one. Output remains positive after the last continuation.
    amount = (number(5) + asm('OP_NUM2BIN OP_FROMALTSTACK OP_FROMALTSTACK OP_DUP OP_2 OP_PICK')
              + asm('OP_GREATERTHAN OP_VERIFY OP_SWAP OP_DROP') + number(fee)
              + asm('OP_SUB') + number(8) + asm('OP_NUM2BIN'))
    return ScriptBuilder(_LIBRARY).emit('pels-verify', prefix, decode + select + amount) + asm('OP_DROP OP_1')


@dataclass(frozen=True)
class PartitionLock:
    mode: str
    code: bytes
    owner_key: bytes
    fee_sats: int
    source_sha256: str
    stages: tuple

    def script(self, phase, value):
        if type(phase) is not int or phase not in range(3) or (self.mode == 'fused' and phase != 0):
            raise ValueError('invalid continuation phase')
        if type(value) is not int or not 0 <= value < _U32:
            raise ValueError('value must be u32')
        packed = value + phase * _U32
        return push(packed.to_bytes(5, 'little')) + asm('OP_CODESEPARATOR') + self.code

    @property
    def code_sha256(self):
        return sha256(self.code).hexdigest()

    def signing_request(self, parent, tx, *, phase, value):
        if not isinstance(parent, Transaction) or not isinstance(tx, Transaction):
            raise ValueError('expected actual parent and unsigned transaction')
        if tx.version != 2 or len(tx.inputs) != 1 or len(tx.outputs) != 1 or tx.inputs[0].script:
            raise ValueError('expected one unsigned input and one output in version 2')
        txin = tx.inputs[0]
        if txin.txid != parent.txid_wire() or not 0 <= txin.vout < len(parent.outputs):
            raise ValueError('input does not match actual parent')
        previous = parent.outputs[txin.vout]
        if previous.script != self.script(phase, value):
            raise ValueError('parent lock differs from expected phase and state')
        preimage = preimage_forkid(tx, 0, previous.value, self.code, FLAG)
        return SignRequest('partition', Outpoint(txin.txid, txin.vout), 'holder', self.owner_key,
                           FLAG, hash256(preimage), tx, previous, (), 0)

    def seal(self, parent, tx, sign, *, phase, value):
        request = self.signing_request(parent, tx, phase=phase, value=value)
        signature = sign(request)
        if not isinstance(signature, bytes) or not signature:
            raise ValueError('signer must return a nonempty DER signature')
        preimage = preimage_forkid(tx, 0, request.previous_output.value, self.code, FLAG)
        return tx.with_script(0, push(signature + bytes([FLAG])) + push(preimage[-8:]) + push(preimage[:-40]))


def compile_partition(contract, *, owner_key, fee_sats=1000):
    """Build alternatives for the supported three-stage contract.

    The caller must supply the actual holder public key. A serial candidate is
    present only when source explicitly permits public intermediate commits.
    """
    if not is_compressed_public_key(owner_key):
        raise ValueError('holder must be a compressed secp256k1 key')
    if type(fee_sats) is not int or not 0 < fee_sats < 1 << 32:
        raise ValueError('fee must be a positive u32 amount')
    stages, compiled = _stages(contract)
    layouts = ('fused', 'serial') if contract.allow_split else ('fused',)
    return {mode: PartitionLock(mode, _code(compiled, owner_key, fee_sats, mode), owner_key,
                                fee_sats, contract.source_sha256, stages) for mode in layouts}
