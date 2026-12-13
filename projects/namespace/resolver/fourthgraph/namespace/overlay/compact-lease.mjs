export const COMPACT_LEASE_SERVICE = 'ls_yns_compact_lease_v1'
export const COMPACT_LEASE_HEADER = 'x-yns-lookup'
export const COMPACT_LEASE_HEADER_VALUE = 'compact-lease-v1'
export const MAX_COMPACT_LEASE_PACKET = 3 * 1024 * 1024
export const MAX_LOOKUP_QUESTION = 64 * 1024

const PACKET_SCHEMA = 'yns.direct-compact-lease/1'
const SUCCESSOR_SCHEMA = 'yns.direct-compact-lease/2'
const QUERY_FIELDS = ['name', 'kind', 'target', 'height', 'root_outpoint', 'chain', 'rules']
const PACKET_FIELDS = ['schema', 'target', 'height', 'receipt', 'journal', 'anchors', 'opening', 'coverage']
const SUCCESSOR_FIELDS = [...PACKET_FIELDS, 'lease_outpoint', 'funding']
const HASH = /^[0-9a-f]{64}$/
const BASE64 = /^[A-Za-z0-9+/]*={0,2}$/

const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value)
const hasFields = (value, fields) => isObject(value) &&
  Object.keys(value).length === fields.length && fields.every(field => Object.hasOwn(value, field))
const matches = (expression, value) => typeof value === 'string' && value.match(expression)?.[0] === value
const u32 = value => Number.isInteger(value) && value >= 0 && value <= 0xffffffff

function isExactBase64(value, size) {
  if (typeof value !== 'string' || value.length !== 4 * Math.ceil(size / 3) || !matches(BASE64, value)) return false
  const raw = Buffer.from(value, 'base64')
  return raw.length === size && raw.toString('base64') === value
}

export function isCompactLeaseQuestion(question) {
  if (!hasFields(question, ['service', 'query']) || question.service !== COMPACT_LEASE_SERVICE) return false
  const query = question.query
  return hasFields(query, QUERY_FIELDS) && query.name === 'www.mo' && query.kind === 'A' &&
    matches(HASH, query.target) && u32(query.height) && matches(HASH, query.chain) && matches(HASH, query.rules) &&
    hasFields(query.root_outpoint, ['txid', 'vout']) && matches(HASH, query.root_outpoint.txid) &&
    u32(query.root_outpoint.vout)
}

export function isCompactLeasePacket(packet, selection) {
  if (packet?.schema === SUCCESSOR_SCHEMA) {
    if (!hasFields(packet, SUCCESSOR_FIELDS) ||
        !hasFields(packet.lease_outpoint, ['txid', 'vout']) ||
        !matches(HASH, packet.lease_outpoint.txid) || packet.lease_outpoint.vout !== 0 ||
        (packet.funding !== null && (!packet.funding || !matches(BASE64, packet.funding)))) return false
  } else if (!hasFields(packet, PACKET_FIELDS) || packet.schema !== PACKET_SCHEMA) {
    return false
  }
  return matches(HASH, packet.target) && u32(packet.height) &&
    (selection === undefined || (packet.target === selection.target && packet.height === selection.height)) &&
    isExactBase64(packet.receipt, 256) && isExactBase64(packet.journal, 584) &&
    isObject(packet.anchors) && isObject(packet.opening) && Array.isArray(packet.coverage) &&
    Buffer.byteLength(JSON.stringify(packet)) <= MAX_COMPACT_LEASE_PACKET
}

export function compactLeaseOutpoint(packet) {
  const journal = Buffer.from(packet.journal, 'base64')
  if (journal.subarray(0, 8).toString('ascii') !== 'YNSDIR08') return null
  if (packet.schema === SUCCESSOR_SCHEMA) return packet.lease_outpoint
  // V8 commits the raw-wire SETTLE txid at bytes 244 through 275.
  return { txid: journal.subarray(244, 276).reverse().toString('hex'), vout: 0 }
}
