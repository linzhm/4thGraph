import assert from 'node:assert/strict'
import { test } from 'node:test'
import { gzipSync } from 'node:zlib'
import { decodeContext, encodeContext, MAX_CONTEXT, MAX_DELEGATION_CONTEXT } from '../fourthgraph/namespace/overlay/context.mjs'

test('negotiated compression preserves the complete route context', () => {
  const route = { route: { series: 'abc'.repeat(500), owner: '测试' }, index_proof: { siblings: [] } }
  const raw = encodeContext(route)
  const compact = encodeContext(route, true)
  assert.ok(compact.length < raw.length)
  assert.deepEqual(decodeContext([...raw], true), route)
  assert.deepEqual(decodeContext([...compact], true), route)
  assert.throws(() => decodeContext([...compact]), /unexpected compact/)
  assert.deepEqual(encodeContext({}, true), encodeContext({}))
})

test('both context encodings have the same decoded size limit', () => {
  const tooLarge = { route: 'a'.repeat(MAX_CONTEXT) }
  const encoded = Buffer.from(JSON.stringify(tooLarge))
  const compressed = Buffer.concat([Buffer.from('YNSZ'), gzipSync(encoded)])
  assert.throws(() => encodeContext(tooLarge, true), /byte limit/)
  assert.throws(() => decodeContext([...encoded]), /bounded byte array/)
  assert.throws(() => decodeContext([...compressed], true), { code: 'ERR_BUFFER_TOO_LARGE' })
})

test('context must contain a complete JSON object with valid bytes', () => {
  assert.throws(() => decodeContext([256]), /bounded byte array/)
  assert.throws(() => decodeContext([...Buffer.from('[]')]), /context object/)
  const compressed = encodeContext({ key: 'a'.repeat(50) }, true)
  assert.throws(() => decodeContext([...compressed.subarray(0, -1)], true))
})

test('a delegated route can negotiate a larger decoded context within the wire limit', () => {
  const context = { delegation: 'a'.repeat(MAX_CONTEXT) }
  const compact = encodeContext(context, true, MAX_DELEGATION_CONTEXT)
  assert.ok(compact.length < MAX_CONTEXT)
  assert.throws(() => decodeContext([...compact], true), { code: 'ERR_BUFFER_TOO_LARGE' })
  assert.deepEqual(decodeContext([...compact], true, MAX_DELEGATION_CONTEXT), context)
  assert.throws(() => encodeContext({ delegation: 'a'.repeat(MAX_DELEGATION_CONTEXT) }, true,
                                  MAX_DELEGATION_CONTEXT), /byte limit/)
})
