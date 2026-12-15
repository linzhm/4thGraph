// Real hosttest HTTP requests only. Select heads independently of the reply.
import { readFileSync, writeFileSync } from 'node:fs'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
const [origin, stage] = process.argv.slice(2)
if (stage !== 'original') assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
const require = createRequire(resolve(process.env.YNS_OVERLAY_PACKAGE_DIR, 'package.json'))
const { HTTPSOverlayLookupFacilitator } = require('@bsv/sdk')
const cwd = resolve(process.env.NS_RESOLVER, 'tools')
const heads = JSON.parse(readFileSync(process.env.NS_HEADS))
const index = ['cold', 'hot', 'old-question'].includes(stage) ? 0 : 1
const [parent, child] = heads[index]
assert.deepEqual(parent.root, { txid: '0a'.repeat(32), vout: 0 })
assert.equal(parent.chain, '01'.repeat(32))
const name = 'api.pay.mo'
const kind = 'A'
const operation = stage === 'lease' ? 'lease' : 'record'
function verify ([parent, child], proof) {
  const input = JSON.stringify({ command: 'verify_leased_zone', parent, child, name, kind, proof })
  return JSON.parse(execFileSync(resolve(cwd, '../target/debug/namespace-reference'), [],
    { input, stdio: ['pipe', 'pipe', 'pipe'] }))
}
if (stage === 'original') {
  const pinned = JSON.parse(readFileSync(resolve(cwd, '../scripts/namespace-app/heads.json')))
  assert.deepEqual(pinned, heads[1])
  const verified = verify(pinned, JSON.parse(readFileSync(process.env.NS_PACKET)))
  assert.equal(verified.status, 'record')
  assert.deepEqual(verified.authority, pinned[1])
  assert.equal(verified.value, '192.0.2.56')
  console.log('offline original verified', verified.value)
  process.exit(0)
}
const transport = process.env.NS_CAPTURE && (async (url, options) => {
  assert.equal(url, origin + '/lookup')
  assert.ok(['cold', 'hot', 'old-question', 'stale', 'refresh', 'warm', 'lease'].includes(stage))
  const response = await fetch(url, options)
  assert.equal(response.status, 200)
  writeFileSync(resolve(process.env.NS_CAPTURE, stage + '.json'),
    Buffer.from(await response.clone().arrayBuffer()), { flag: 'wx' })
  return response
})
const client = new HTTPSOverlayLookupFacilitator(transport, true)
const answer = await client.lookup(origin, { service: 'ls_namespace',
  query: { name, kind, operation, target: parent.target, height: parent.height } })
if (operation === 'lease') {
  assert.deepEqual({ ...answer }, { type: 'output-list', outputs: [] })
  console.log('output-list empty')
} else {
  assert.equal(answer.type, 'freeform')
  if (['old-question', 'stale'].includes(stage)) {
    assert.equal(answer.result, null)
    console.log('no current evidence')
  } else {
    const proof = answer.result.proof
    const verified = verify(heads[index], proof)
    if (index) assert.deepEqual(proof, JSON.parse(readFileSync(process.env.NS_PACKET)))
    assert.equal(verified.status, 'record')
    assert.deepEqual(verified.authority, child)
    assert.equal(verified.value, answer.result.value)
    assert.equal(verified.value, index ? '192.0.2.56' : '192.0.2.10')
    if (!index) assert.throws(() => verify(heads[1], proof), /invalid leased Zone record proof/)
    console.log('freeform verified', verified.value)
  }
}
