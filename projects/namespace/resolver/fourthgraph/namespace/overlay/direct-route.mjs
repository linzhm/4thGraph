// Package one locally selected direct auction proof for Overlay transport.
// The resolver independently verifies the selected view, authority and record.
import { createHash } from 'node:crypto'
import { encodeContext, MAX_CONTEXT, MAX_DELEGATION_CONTEXT } from './context.mjs'

export const DIRECT_PROFILE = 'direct-fixed/1'

const LOOKUP_SCHEMA = 'yns.direct-fixed-lookup/1'
const DELEGATION_SCHEMAS = new Set(['yns.direct-delegated-lookup/1', 'yns.direct-delegated-lookup/2'])
const LABEL = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/
const KIND = /^[A-Z0-9]{1,24}$/
const HASH = /^[0-9a-f]{64}$/
const HEADER = /^[0-9a-f]{160}$/

const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value)
const hasFields = (value, fields) => isObject(value) && Object.keys(value).length === fields.length &&
  fields.every(field => Object.hasOwn(value, field))
const matches = (expression, value) => typeof value === 'string' && value.match(expression)?.[0] === value
const u32 = value => Number.isInteger(value) && value >= 0 && value <= 0xffffffff
const point = value => hasFields(value, ['txid', 'vout']) && matches(HASH, value.txid) && u32(value.vout)
const sha256 = bytes => createHash('sha256').update(bytes).digest()

function viewHeaders(view) {
  if (!hasFields(view, ['checkpoint', 'headers', 'transaction_counts', 'target', 'height']) ||
      !hasFields(view.checkpoint, ['block_hash', 'height']) || !u32(view.checkpoint.height) ||
      !matches(HASH, view.checkpoint.block_hash) || !matches(HASH, view.target) || !u32(view.height) ||
      !Array.isArray(view.headers) || view.headers.length !== view.height - view.checkpoint.height ||
      !isObject(view.transaction_counts) || Object.keys(view.transaction_counts).length !== view.headers.length) {
    throw new Error('invalid direct Overlay view')
  }
  let previous = view.checkpoint.block_hash
  const headers = new Map()
  for (const [index, header] of view.headers.entries()) {
    if (!matches(HEADER, header)) throw new Error('invalid direct Overlay header')
    const raw = Buffer.from(header, 'hex')
    const blockHash = sha256(sha256(raw)).reverse().toString('hex')
    const count = view.transaction_counts[blockHash]
    if (raw.subarray(4, 36).reverse().toString('hex') !== previous || !u32(count) || count === 0) {
      throw new Error('direct Overlay view headers or counts do not match')
    }
    const blockHeight = view.checkpoint.height + index + 1
    headers.set(blockHeight, { blockHeight, blockHash, merkleRoot: raw.subarray(36, 68).reverse().toString('hex') })
    previous = blockHash
  }
  if (headers.size === 0 || previous !== view.target) throw new Error('invalid direct Overlay view tip')
  return headers
}

function routeSubject(payload, labels) {
  if (!isObject(payload) || payload.profile !== DIRECT_PROFILE) {
    throw new Error('invalid direct Overlay proof envelope')
  }
  if (hasFields(payload, ['profile', 'delegation'])) {
    const { delegation } = payload
    if (labels.length < 2 || !isObject(delegation) || !DELEGATION_SCHEMAS.has(delegation.schema) ||
        !hasFields(delegation.child, ['path_txids', 'lease_outpoint'])) {
      throw new Error('invalid direct Overlay delegation envelope')
    }
    return { target: delegation.target, outpoint: delegation.child.lease_outpoint, maxBytes: MAX_DELEGATION_CONTEXT }
  }
  if (labels.length > 2 || !hasFields(payload, ['profile', 'route', 'policy', 'cut']) ||
      !isObject(payload.policy) || (labels.length === 1 ? payload.cut !== null : !isObject(payload.cut))) {
    throw new Error('invalid direct Overlay proof envelope')
  }
  const { route } = payload
  if (!hasFields(route, ['schema', 'target', 'path_txids', 'lease_outpoint', 'beef_b64', 'blocks', 'proof']) ||
      route.schema !== LOOKUP_SCHEMA) {
    throw new Error('invalid direct Overlay route')
  }
  return { target: route.target, outpoint: route.lease_outpoint, maxBytes: MAX_CONTEXT }
}

export function loadDirectRoute(manifest) {
  const fields = ['profile', 'domain', 'view', 'root_outpoint', 'chain', 'rules', 'name', 'kind', 'payload']
  const hasSignedRecord = isObject(manifest) && Object.hasOwn(manifest, 'signed_record')
  const managedZone = isObject(manifest) && Object.hasOwn(manifest, 'zone_store')
  if (hasSignedRecord) fields.push('signed_record')
  if (managedZone) fields.push('zone_store')
  if (!hasFields(manifest, fields) || manifest.profile !== DIRECT_PROFILE || (hasSignedRecord && managedZone)) {
    throw new Error('invalid direct Overlay manifest')
  }
  const { domain, view, root_outpoint: root, chain, rules, name, kind, payload } = manifest
  const labels = typeof name === 'string' ? name.split('.') : []
  if (!matches(LABEL, domain) || labels.length < 1 || labels.length > 3 || labels.at(-1) !== domain ||
      !labels.every(label => matches(LABEL, label)) || !matches(KIND, kind) ||
      !matches(HASH, chain) || !matches(HASH, rules) || !point(root)) {
    throw new Error('invalid direct Overlay identity or record')
  }
  const headers = viewHeaders(view)
  const { target, outpoint, maxBytes } = routeSubject(payload, labels)
  if (target !== view.target || !point(outpoint)) {
    throw new Error('direct Overlay proof does not match the selected view')
  }
  const compact = encodeContext(payload, true, maxBytes)
  if (compact.length > MAX_CONTEXT) {
    throw new Error('direct Overlay context exceeds the BRC-24 wire limit')
  }
  const raw = maxBytes === MAX_CONTEXT ? encodeContext(payload) : null
  const signedDomain = hasSignedRecord || managedZone ? labels.slice(-2).join('.') : null
  let signedRecord = null
  if (managedZone) {
    const storeFields = ['fourthgraph', 'manifest', 'manifest_sha256', 'store', 'time_low', 'time_high']
    if (isObject(manifest.zone_store) && Object.hasOwn(manifest.zone_store, 'max_archive_bytes')) {
      storeFields.push('max_archive_bytes')
    }
    if (raw !== null || !hasFields(manifest.zone_store, storeFields)) {
      throw new Error('invalid managed Zone store for the delegated route')
    }
  }
  if (hasSignedRecord) {
    const { signed_record: packet } = manifest
    if (raw !== null || !hasFields(packet, ['authorization', 'snapshot', 'proof'])) {
      throw new Error('invalid signed record packet for the delegated route')
    }
    signedRecord = encodeContext({ packet })
  }
  return {
    selected: { domain, target, height: view.height, outpoint,
      identity: [DIRECT_PROFILE, chain, root.txid, root.vout, rules, domain, name, kind] },
    headers,
    direct: { name, kind, raw, compact, signedDomain, signedRecord, managedZone },
  }
}
