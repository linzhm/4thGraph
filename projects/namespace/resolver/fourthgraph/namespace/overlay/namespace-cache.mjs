// Offline BRC-24 engine test. No HTTP server, admission, signer or discovery.
import { namespaceModule, topic, service } from './namespace-module.mjs'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const require = createRequire(process.env.YNS_OVERLAY_PACKAGE_DIR
  ? resolve(process.env.YNS_OVERLAY_PACKAGE_DIR, 'package.json') : import.meta.url)
const { Engine, KnexStorage, KnexStorageMigrations } = require('@bsv/overlay')
const { HTTPSOverlayLookupFacilitator } = require('@bsv/sdk')
const cwd = fileURLToPath(new URL('../../../', import.meta.url))
const [views, packets] = JSON.parse(execFileSync('python3', ['-B', '-c', `
import json
from replay_zone_recovery import leased_fixture
heads, old, current = leased_fixture()
print(json.dumps([heads, [json.dumps(old), current.decode()]]))
`], { cwd: resolve(cwd, 'tools') }))
const name = 'api.pay.mo'
const kind = 'A'

const root = { txid: '0a'.repeat(32), vout: 0 }
const chain = '01'.repeat(32)
let selected = 0
let source = 0
let reads = 0
let bytes = 0
let candidate
function makeModule () {
  return namespaceModule({
    chain, root, domain: 'mo', name, kind,
    selectedView: () => views[selected],
    readEvidence: () => {
      reads++
      const raw = packets[source]
      bytes += Buffer.byteLength(raw)
      return raw
    },
    observe: value => { candidate = value }
  })
}
const { manager, lookup } = makeModule()
const db = require('knex')({ client: 'better-sqlite3', connection: { filename: ':memory:' },
  useNullAsDefault: true })
try {
  for (const migration of KnexStorageMigrations.default) await migration.up(db)
  const tracker = {
    async currentHeight () { return views[selected][0].height },
    async isValidRootForHeight () { return false } // No authenticated block headers
  }
  const engine = new Engine({ [topic]: manager }, { [service]: lookup }, new KnexStorage(db),
    tracker, 'https://localhost', [], [], undefined, undefined, { [topic]: false })
  async function check (stage, expected, count, view = selected) {
    const { target, height } = views[view][0]
    reads = bytes = 0
    const start = performance.now()
    const result = await engine.lookup({ service, query: { domain: 'mo', name, kind, target, height } })
    const ms = performance.now() - start
    assert.equal(candidate, expected)
    assert.equal(reads, count)
    // Static outpoints have no corresponding BEEF. Never inject a fake output.
    assert.deepEqual(result, { type: 'output-list', outputs: [] })
    console.log(stage, { candidate, reads, bytes, ms, outputs: result.outputs.length })
  }
  await check('cold', '192.0.2.10', 1)
  await check('hot', '192.0.2.10', 0)
  selected = 1
  await check('old question', undefined, 0, 0)
  await check('old evidence', undefined, 1)
  source = 1
  await check('refresh', '192.0.2.56', 1)
  await check('hot new', '192.0.2.56', 0)
  selected = -1
  await check('missing selected view', undefined, 0, 1)
  selected = 1
  source = 0
  const independent = makeModule()
  const [parent] = views[1]
  const query = { domain: 'mo', name, kind, target: parent.target, height: parent.height }
  assert.deepEqual(await independent.lookup.lookup({ query }), [])
  await assert.rejects(independent.manager.identifyAdmissibleOutputs(), /read-only/)
  console.log('independent cache and disabled admission verified')
} finally {
  await db.destroy()
}

// SDK-only evidence test. Engine.lookup requires a formula array. Never turn
// an empty output-list into a freeform Lease answer or claim UTXO hydration.
const localViews = structuredClone(views)
function clientVerify (answer, index) {
  assert.equal(answer.type, 'freeform')
  if (answer.result === null) return null
  const [parent, child] = localViews[index]
  const { proof, value } = answer.result
  const input = JSON.stringify({ command: 'verify_leased_zone', parent, child, name, kind, proof })
  const verified = JSON.parse(execFileSync('./target/debug/namespace-reference', [],
    { cwd, input, stdio: ['pipe', 'pipe', 'pipe'] }))
  assert.equal(verified.status, 'record')
  assert.deepEqual(verified.authority, child)
  assert.equal(verified.value, value)
  return verified.value
}

// Use the SDK fetch injection point for offline request/response bytes only.
const client = new HTTPSOverlayLookupFacilitator(async (url, options) => {
  assert.equal(url, 'https://namespace.invalid/lookup')
  assert.equal(options.method, 'POST')
  const question = JSON.parse(options.body)
  assert.equal(question.service, service)
  assert.equal(question.query.operation, 'record')
  const record = verifiedRecord(question.query)
  return Response.json({ type: 'freeform', result: record && {
    proof: JSON.parse(record.raw), value: record.value
  } })
})
async function evidenceCheck (stage, expected, count, index = selected) {
  reads = bytes = 0
  const { target, height } = localViews[index][0]
  const answer = await client.lookup('https://namespace.invalid', {
    service, query: { operation: 'record', domain: 'mo', name, kind, target, height }
  })
  const value = clientVerify(answer, index)
  assert.equal(value, expected)
  assert.equal(reads, count)
  console.log('SDK', stage, { value, reads, bytes })
  return answer
}

const { verifiedRecord } = makeModule()
selected = source = 0
const prior = await evidenceCheck('cold', '192.0.2.10', 1)
await evidenceCheck('hot', '192.0.2.10', 0)
selected = 1
await evidenceCheck('old question', null, 0, 0)
await evidenceCheck('old evidence', null, 1)
assert.throws(() => clientVerify(prior, selected), /invalid leased Zone record proof/)
source = 1
const current = await evidenceCheck('refresh', '192.0.2.56', 1)
await evidenceCheck('hot new', '192.0.2.56', 0)
const changed = structuredClone(current)
changed.result.value = prior.result.value
assert.throws(() => clientVerify(changed, selected), assert.AssertionError)
console.log('SDK client rejected replay and altered value')
