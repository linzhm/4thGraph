import assert from 'node:assert/strict'
import test from 'node:test'
import { Beef, LockingScript, Transaction, UnlockingScript } from '@bsv/sdk'
import { stageDesktopAction } from './desktop_action.mjs'

const fundingLock = '76a914' + 'ab'.repeat(20) + '88ac'
const output = (satoshis, lock = '51') => ({ satoshis, lockingScript: LockingScript.fromHex(lock) })
const parent = (tag, sats, lock) => new Transaction(2, [{
  sourceTXID: tag.repeat(32), sourceOutputIndex: 1, unlockingScript: UnlockingScript.fromHex(''), sequence: 0xffffffff
}], [output(sats, lock)])
const externalA = parent('11', 1000, '51')
const externalB = parent('22', 1000, '51')
const funding = parent('33', 3000, fundingLock)
const otherFunding = parent('44', 3000, fundingLock)
const input = (sourceTransaction, script = '') => ({
  sourceTransaction, sourceOutputIndex: 0, unlockingScript: UnlockingScript.fromHex(script), sequence: 0xffffffff
})
const transaction = ({ first = '51', second = '', feeInput = '', parentFunding = funding, expectedAmount = 4900 } = {}) =>
  new Transaction(2, [input(externalA, first), input(externalB, second), input(parentFunding, feeInput)],
    [output(expectedAmount)], 37)
const externalBeef = new Beef()
externalBeef.mergeTransaction(externalA)
externalBeef.mergeTransaction(externalB)
const makeResult = tx => ({ tx: tx.toAtomicBEEF(true), txid: tx.id('hex') })

function fake ({ proposal = transaction(), signed = transaction({ second: '52', feeInput: '53' }),
  noSendChange } = {}) {
  const calls = []
  return {
    calls,
    async getNetwork () {
      calls.push(['getNetwork'])
      return { network: 'testnet' }
    },
    async createAction (args) {
      calls.push(['createAction', args])
      return { signableTransaction: { reference: 'aW5lcnQ=', tx: proposal.toAtomicBEEF(true) }, noSendChange }
    },
    async signAction (args) {
      calls.push(['signAction', args])
      return makeResult(signed)
    },
    async abortAction (args) {
      calls.push(['abortAction', args])
      return { aborted: true }
    }
  }
}

const args = wallet => ({
  wallet,
  candidateHex: transaction().toHex(),
  fundingParentHex: funding.toHex(),
  inputBEEF: externalBeef.toBinary(),
  maxFeeSatoshis: 100,
  maxFundingSatoshis: 3000,
  deferredLengths: { 1: 1 },
  async confirmCandidate (proposal) {
    assert.equal(proposal.candidateHex, transaction().toHex())
    assert.equal(proposal.fundingSatoshis, 3000)
    return true
  },
  async prepareWitnesses (_raw, vins) {
    assert.deepEqual(vins, [1])
    return { 1: '52' }
  },
  async verifySigned (raw) {
    assert.equal(raw, transaction({ second: '52', feeInput: '53' }).toHex())
    return true
  }
})

test('preserves preselected witnesses, finishes only deferred Charter slots, and holds the signed action', async () => {
  const wallet = fake()
  const result = await stageDesktopAction(args(wallet))
  assert.equal(result.status, 'signed_nosend')
  assert.equal(result.publication, 'not_run')
  assert.deepEqual(wallet.calls.map(([method]) => method), ['getNetwork', 'createAction', 'getNetwork', 'signAction'])
  const [, create] = wallet.calls[1]
  assert.deepEqual(create.options, { signAndProcess: false, randomizeOutputs: false, noSend: true, returnTXIDOnly: false })
  assert.equal(create.inputs.length, 2)
  assert.equal(create.inputs[0].unlockingScript, '51')
  assert.equal(create.inputs[1].unlockingScriptLength, 1)
  assert.equal(create.lockTime, 37)
  assert.deepEqual(wallet.calls[3][1], {
    reference: 'aW5lcnQ=', spends: { 1: { unlockingScript: '52' } },
    options: { noSend: true, returnTXIDOnly: false }
  })
})

test('declining review aborts the pending action before signAction', async () => {
  const wallet = fake()
  const result = await stageDesktopAction({ ...args(wallet), confirmCandidate: async () => false })
  assert.deepEqual(result, { status: 'declined', publication: 'not_run' })
  assert.deepEqual(wallet.calls.map(([method]) => method), ['getNetwork', 'createAction', 'getNetwork', 'abortAction'])
})

test('accepts the exact four fixed outputs when 5000 input satoshis fund 4900 output satoshis and a 100-satoshi fee', async () => {
  const slots = [output(2900), output(2000), output(0, '6a'), output(0, '006a')]
  const withSlots = (tx, outputs) => new Transaction(tx.version, tx.inputs, outputs, tx.lockTime)
  const proposal = withSlots(transaction(), slots)
  assert.equal(proposal.getFee(), 100)
  const signed = withSlots(transaction({ second: '52', feeInput: '53' }), slots)
  const wallet = fake({ proposal, signed, noSendChange: [] })
  const confirmed = []
  const result = await stageDesktopAction({
    ...args(wallet),
    candidateHex: proposal.toHex(),
    async confirmCandidate (details) {
      confirmed.push(details)
      return true
    },
    async prepareWitnesses (raw, vins) {
      assert.equal(raw, proposal.toHex())
      assert.deepEqual(vins, [1])
      return { 1: '52' }
    },
    async verifySigned (raw) {
      assert.equal(raw, signed.toHex())
      return true
    }
  })
  assert.equal(confirmed.length, 1)
  assert.equal(confirmed[0].candidateHex, proposal.toHex())
  assert.equal(confirmed[0].feeSatoshis, 100)
  assert.equal(confirmed[0].walletGeneratedChangeSatoshis, 0)
  assert.equal(result.feeSatoshis, 100)
  assert.equal(result.walletGeneratedChangeSatoshis, 0)
})

test('rejects wallet-generated change after the fixed slots even when the declared change and fee match', async () => {
  const slots = [output(2800), output(2000), output(0, '6a'), output(0, '006a')]
  const proposedInputs = transaction().inputs
  const candidate = new Transaction(2, proposedInputs, slots, 37)
  const proposal = new Transaction(2, proposedInputs, [...slots, output(100, fundingLock)], 37)
  assert.equal(proposal.getFee(), 100)
  const wallet = fake({ proposal, noSendChange: [`${proposal.id('hex')}.4`] })
  await assert.rejects(stageDesktopAction({
    ...args(wallet), candidateHex: candidate.toHex(), maxFeeSatoshis: 200,
    confirmCandidate: assert.fail, prepareWitnesses: assert.fail
  }), /requires no wallet-generated change/)
  assert.deepEqual(wallet.calls.map(([method]) => method), ['getNetwork', 'createAction', 'getNetwork', 'abortAction'])
})

test('rejects an unmarked appended output and malformed change metadata', async () => {
  const original = transaction()
  const proposal = new Transaction(original.version, original.inputs,
    [...original.outputs, output(1, fundingLock)], original.lockTime)
  const unmarked = fake({ proposal })
  await assert.rejects(stageDesktopAction({ ...args(unmarked), confirmCandidate: assert.fail }), /Desktop changed/)
  const malformed = fake({ noSendChange: 'not-an-array' })
  await assert.rejects(stageDesktopAction({ ...args(malformed), confirmCandidate: assert.fail }), /malformed noSendChange/)
  for (const wallet of [unmarked, malformed]) {
    assert.deepEqual(wallet.calls.map(([method]) => method), ['getNetwork', 'createAction', 'getNetwork', 'abortAction'])
  }
})

test('rejects different wallet-selected funding, changed output, or changed preselected witness before signing', async () => {
  for (const proposal of [
    transaction({ parentFunding: otherFunding }), transaction({ expectedAmount: 4890 }), transaction({ first: '55' })
  ]) {
    const wallet = fake({ proposal })
    await assert.rejects(stageDesktopAction({ ...args(wallet), confirmCandidate: assert.fail }), /Desktop changed/)
    assert.deepEqual(wallet.calls.map(([method]) => method), ['getNetwork', 'createAction', 'getNetwork', 'abortAction'])
  }
})

test('keeps the Testnet reference without signing or aborting after a network switch during review', async () => {
  for (const decision of [true, false, new Error('review failed')]) {
    const wallet = fake()
    let network = 'testnet'
    wallet.getNetwork = async () => {
      wallet.calls.push(['getNetwork'])
      return { network }
    }
    await assert.rejects(stageDesktopAction({
      ...args(wallet),
      async confirmCandidate () {
        network = 'mainnet'
        if (decision instanceof Error) throw decision
        return decision
      }
    }), (error) => {
      assert.match(error.message, /Reconcile the pending action on its original network/)
      assert.deepEqual(error.pendingAction, { network: 'testnet', reference: 'aW5lcnQ=' })
      return true
    })
    assert.deepEqual(wallet.calls.map(([method]) => method), ['getNetwork', 'createAction', 'getNetwork'])
  }
})

test('keeps the pending action when Testnet cannot be read after cancellation', async () => {
  const wallet = fake()
  let unreadable = false
  wallet.getNetwork = async () => {
    wallet.calls.push(['getNetwork'])
    if (unreadable) throw new Error('Desktop unavailable')
    return { network: 'testnet' }
  }
  await assert.rejects(stageDesktopAction({
    ...args(wallet),
    async confirmCandidate () {
      unreadable = true
      return false
    }
  }), (error) => {
    assert.deepEqual(error.pendingAction, { network: 'testnet', reference: 'aW5lcnQ=' })
    assert.match(error.cause.message, /Desktop unavailable/)
    return true
  })
  assert.deepEqual(wallet.calls.map(([method]) => method), ['getNetwork', 'createAction', 'getNetwork'])
})

test('rejects altered signed witness and does not retry a wallet write', async () => {
  const wallet = fake({ signed: transaction({ first: '55', second: '52', feeInput: '53' }) })
  await assert.rejects(stageDesktopAction(args(wallet)), /preserve the exact authorized witnesses/)
  assert.deepEqual(wallet.calls.map(([method]) => method), ['getNetwork', 'createAction', 'getNetwork', 'signAction'])
})

test('wrong network, oversized fee and wallet refusal stop before signing', async () => {
  const mainnet = { getNetwork: async () => ({ network: 'mainnet' }), createAction: assert.fail }
  await assert.rejects(stageDesktopAction(args(mainnet)), /must be on Testnet/)
  await assert.rejects(stageDesktopAction({ ...args({ getNetwork: assert.fail }), maxFeeSatoshis: 99 }), /approved budget/)
  await assert.rejects(stageDesktopAction({ ...args({ getNetwork: assert.fail }), maxFundingSatoshis: 2999 }),
    /approved amount/)
  const refused = { getNetwork: async () => ({ network: 'testnet' }),
    createAction: async () => { throw new Error('User denied Desktop permission') },
    signAction: assert.fail, abortAction: assert.fail }
  await assert.rejects(stageDesktopAction(args(refused)), /denied Desktop permission/)
})
