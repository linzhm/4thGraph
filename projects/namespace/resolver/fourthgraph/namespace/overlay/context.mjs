import { gzipSync, gunzipSync } from 'node:zlib'

export const MAX_CONTEXT = 1024 * 1024
export const MAX_DELEGATION_CONTEXT = 2 * MAX_CONTEXT
export const ROUTE_ENCODING = 'yns-gzip-v1'
const marker = Buffer.from('YNSZ')
const utf8 = new TextDecoder('utf-8', { fatal: true })

export function encodeContext(value, compactRoute = false, maxBytes = MAX_CONTEXT) {
  const raw = Buffer.from(JSON.stringify(value))
  if (raw.length > maxBytes) throw new Error('YNS Overlay context exceeds its byte limit')
  if (!compactRoute) return raw
  const zipped = gzipSync(raw)
  return zipped.length + marker.length < raw.length ? Buffer.concat([marker, zipped]) : raw
}

export function decodeContext(bytes, compactRoute = false, maxBytes = MAX_CONTEXT) {
  if (!Array.isArray(bytes) || bytes.length === 0 || bytes.length > maxBytes ||
      !bytes.every(byte => Number.isInteger(byte) && 0 <= byte && byte <= 255)) {
    throw new Error('expected a bounded byte array for the YNS context')
  }
  let raw = Buffer.from(bytes)
  if (raw.subarray(0, marker.length).equals(marker)) {
    if (!compactRoute) throw new Error('unexpected compact YNS route')
    raw = gunzipSync(raw.subarray(marker.length), { maxOutputLength: maxBytes })
  }
  const context = JSON.parse(utf8.decode(raw))
  if (context === null || typeof context !== 'object' || Array.isArray(context)) {
    throw new Error('expected a YNS lookup context object')
  }
  return context
}
