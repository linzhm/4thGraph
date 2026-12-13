// An explicit BRC-100 staged action. The caller supplies the Desktop wallet client
// and the human confirmation, Charter witness provider, and independent verifier.
import { Beef, Transaction } from '@bsv/sdk'

const unsignedOptions = { signAndProcess: false, randomizeOutputs: false, noSend: true, returnTXIDOnly: false }
const signingOptions = { noSend: true, returnTXIDOnly: false }

const txid = input => input.sourceTXID ?? input.sourceTransaction.id('hex')
const outpoint = input => [txid(input), input.sourceOutputIndex].join('.')
const witness = input => input.unlockingScript?.toHex() ?? ''
const shape = tx => JSON.stringify({
  version: tx.version,
  lockTime: tx.lockTime,
  inputs: tx.inputs.map(input => [outpoint(input), input.sequence]),
  outputs: tx.outputs.map(output => [output.satoshis, output.lockingScript.toHex()])
})
const hex = value => typeof value === 'string' && /^([0-9a-f]{2})+$/.test(value)

function canonicalTransaction (raw) {
  if (!hex(raw)) throw new Error('Expected lower-case canonical transaction hex')
  const tx = Transaction.fromBinary(Array.from(Buffer.from(raw, 'hex')))
  if (tx.toHex() !== raw) throw new Error('Transaction bytes are not canonical')
  return tx
}

async function requireTestnet (wallet) {
  if ((await wallet.getNetwork({})).network !== 'testnet') {
    throw new Error('BSV Desktop must be on Testnet')
  }
}

async function requirePendingTestnet (wallet, reference) {
  try {
    await requireTestnet(wallet)
  } catch (cause) {
    const error = new Error('Desktop Testnet cannot be confirmed. Reconcile the pending action on its original network.', { cause })
    error.pendingAction = { network: 'testnet', reference }
    throw error
  }
}

function checkPlan (tx, candidate, parents) {
  if (shape(tx) !== shape(candidate)) {
    throw new Error('Desktop changed the approved funding, inputs, outputs or transaction fields')
  }
  for (const input of tx.inputs) {
    if (input.sourceTransaction?.toHex() !== parents.get(txid(input))?.toHex()) {
      throw new Error('Desktop Atomic BEEF differs from an approved input parent')
    }
  }
}

/**
 * Return a verified, held transaction or a declined result. The wallet selects
 * its managed fee input; the app accepts only the exact expected no-change plan.
 * This function has no publisher or implicit retry.
 */
export async function stageDesktopAction ({
  wallet, candidateHex, fundingParentHex, inputBEEF, maxFeeSatoshis, maxFundingSatoshis,
  deferredLengths = {}, confirmCandidate, prepareWitnesses, verifySigned
}) {
  if (typeof confirmCandidate !== 'function' || typeof verifySigned !== 'function') {
    throw new Error('Explicit candidate confirmation and independent verification are required')
  }
  const candidate = canonicalTransaction(candidateHex)
  const fundingVin = candidate.inputs.length - 1
  const funding = candidate.inputs[fundingVin]
  const fundingParent = canonicalTransaction(fundingParentHex)
  const fundingOutput = fundingParent.outputs[funding?.sourceOutputIndex]
  if (!funding || fundingVin < 1 || witness(funding) || txid(funding) !== fundingParent.id('hex') ||
      !fundingOutput || !/^76a914[0-9a-f]{40}88ac$/.test(fundingOutput.lockingScript.toHex())) {
    throw new Error('Expected one unsigned, wallet-managed P2PKH funding input in the last slot')
  }
  if (new Set(candidate.inputs.map(outpoint)).size !== candidate.inputs.length) {
    throw new Error('Candidate repeats an input outpoint')
  }
  if (!Number.isSafeInteger(maxFundingSatoshis) || fundingOutput.satoshis > maxFundingSatoshis) {
    throw new Error('The selected funding input exceeds the approved amount')
  }

  const rawParents = Beef.fromBinary(inputBEEF)
  const parents = new Map([[fundingParent.id('hex'), fundingParent]])
  const deferred = new Set()
  let inputTotal = fundingOutput.satoshis
  const inputs = candidate.inputs.slice(0, fundingVin).map((input, vin) => {
    const parent = rawParents.findTxid(txid(input))?.tx
    const previous = parent?.outputs[input.sourceOutputIndex]
    if (!previous || parent.id('hex') !== txid(input)) throw new Error('Input BEEF is missing an exact Charter parent')
    parents.set(txid(input), parent)
    inputTotal += previous.satoshis
    const request = { outpoint: outpoint(input), inputDescription: `Charter input ${vin}`, sequenceNumber: input.sequence }
    const selected = witness(input)
    if (selected) return { ...request, unlockingScript: selected }
    const length = deferredLengths[vin]
    if (!Number.isSafeInteger(length) || length < 1) throw new Error('Missing declared Charter witness length')
    deferred.add(vin)
    return { ...request, unlockingScriptLength: length }
  })
  const fee = inputTotal - candidate.outputs.reduce((sum, output) => sum + output.satoshis, 0)
  if (!Number.isSafeInteger(fee) || fee < 0 || !Number.isSafeInteger(maxFeeSatoshis) || fee > maxFeeSatoshis) {
    throw new Error('Candidate fee exceeds the approved budget')
  }
  if (deferred.size && typeof prepareWitnesses !== 'function') {
    throw new Error('Deferred Charter witnesses need an explicit provider')
  }

  const createArgs = {
    description: 'Stage the selected Charter Testnet candidate without publication',
    inputBEEF: Array.from(inputBEEF),
    inputs,
    outputs: candidate.outputs.map((output, vout) => ({
      lockingScript: output.lockingScript.toHex(), satoshis: output.satoshis,
      outputDescription: `Charter candidate output ${vout}`
    })),
    version: candidate.version,
    lockTime: candidate.lockTime,
    options: { ...unsignedOptions }
  }
  await requireTestnet(wallet)
  const result = await wallet.createAction(createArgs)
  const pending = result?.signableTransaction
  if (result?.txid || result?.tx || result?.sendWithResults?.length ||
      typeof pending?.reference !== 'string' || !pending.reference) {
    throw new Error('Desktop did not return a pending action reference. Check wallet history before retrying.')
  }

  let spends
  let confirmed = false
  try {
    const proposed = Transaction.fromAtomicBEEF(pending.tx)
    if (result.noSendChange !== undefined && !Array.isArray(result.noSendChange)) {
      throw new Error('Desktop returned malformed noSendChange metadata')
    }
    if (result.noSendChange?.length) {
      throw new Error('The fixed-output Charter example requires no wallet-generated change')
    }
    checkPlan(proposed, candidate, parents)
    if (proposed.inputs.some((input, vin) => witness(input) !== witness(candidate.inputs[vin]))) {
      throw new Error('Desktop changed a selected witness before approval')
    }
    confirmed = await confirmCandidate({
      candidateHex, fundingOutpoint: outpoint(funding), fundingSatoshis: fundingOutput.satoshis,
      feeSatoshis: fee, walletGeneratedChangeSatoshis: 0
    }) === true
    if (confirmed) {
      const scripts = deferred.size ? await prepareWitnesses(candidateHex, [...deferred]) : {}
      if (scripts === null) {
        confirmed = false
      } else {
        if (!scripts || Object.keys(scripts).length !== deferred.size) throw new Error('Unexpected deferred witness set')
        spends = {}
        for (const vin of deferred) {
          const script = scripts[vin]
          if (!hex(script) || script.length / 2 > deferredLengths[vin]) {
            throw new Error('Missing or oversized deferred Charter witness')
          }
          spends[vin] = { unlockingScript: script }
        }
      }
    }
  } catch (error) {
    await requirePendingTestnet(wallet, pending.reference)
    try {
      await wallet.abortAction({ reference: pending.reference })
    } catch (abortError) {
      throw new AggregateError([error, abortError], 'Action preparation failed and wallet reservation could not be aborted')
    }
    throw error
  }
  if (!confirmed) {
    await requirePendingTestnet(wallet, pending.reference)
    await wallet.abortAction({ reference: pending.reference })
    return { status: 'declined', publication: 'not_run' }
  }

  // Once signAction is called, an exception can have an uncertain wallet outcome.
  // Leave recovery to the operator and do not retry or abort automatically.
  const signArgs = { reference: pending.reference, spends, options: { ...signingOptions } }
  await requirePendingTestnet(wallet, pending.reference)
  const signed = await wallet.signAction(signArgs)
  if (signed.sendWithResults?.length) throw new Error('Desktop reported broadcast results for a held action')
  const final = Transaction.fromAtomicBEEF(signed.tx)
  checkPlan(final, candidate, parents)
  if (final.id('hex') !== signed.txid || !witness(final.inputs[fundingVin]) ||
      final.inputs.slice(0, fundingVin).some((input, vin) =>
        witness(input) !== (spends[vin]?.unlockingScript ?? witness(candidate.inputs[vin])))) {
    throw new Error('Desktop signed bytes do not preserve the exact authorized witnesses')
  }
  const finalHex = final.toHex()
  if (await verifySigned(finalHex) !== true) throw new Error('Independent Charter verification rejected the signed transaction')
  return {
    status: 'signed_nosend', txid: signed.txid, transactionHex: finalHex, publication: 'not_run',
    feeSatoshis: fee, walletGeneratedChangeSatoshis: 0
  }
}
