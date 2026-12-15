// Project-owned, read-only adapters for @bsv/overlay Engine registries.
// Only the host selects authenticated heads. The evidence source supplies no authority.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const cwd = fileURLToPath(new URL('../../../', import.meta.url))
export const topic = 'tm_namespace'
export const service = 'ls_namespace'

export function namespaceModule ({ chain, root: pinnedRoot, domain, name, kind, selectedView,
  readEvidence, observe = () => {} }) {
  const root = Object.freeze({ ...pinnedRoot })
  const leases = new Map()
  const records = new Map()
  const manager = {
    async identifyAdmissibleOutputs () { throw new Error('read-only fixture') },
    async getDocumentation () { return 'Namespace read-only fixture' },
    async getMetaData () { return { name: topic, shortDescription: 'No admission' } }
  }
  function verifiedRecord (query) {
    const view = selectedView()
    if (!view) return null
    const [parent, child] = view
    if (query?.name !== name || query.kind !== kind || query.target !== parent.target ||
        query.height !== parent.height || query.domain !== domain ||
        parent.root.txid !== root.txid || parent.root.vout !== root.vout ||
        parent.chain !== chain || parent.height >= parent.expiry_height ||
        child.height >= child.expiry_height) return null
    const lease = JSON.stringify([child.outpoint, parent, child])
    const key = zone => JSON.stringify([zone, name, kind])
    let record = leases.has(lease) && records.get(key(leases.get(lease)))
    if (!record) {
      const raw = readEvidence(name, kind, child.zone_root)
      if (typeof raw !== 'string') return null
      const proof = JSON.parse(raw)
      const input = JSON.stringify({ command: 'verify_leased_zone', parent, child, name, kind, proof })
      let answer
      try {
        answer = JSON.parse(execFileSync('./target/debug/namespace-reference', [],
          { cwd, input, stdio: ['pipe', 'pipe', 'pipe'] }))
      } catch (error) {
        if (!error.stderr?.toString().includes('invalid leased Zone record proof')) throw error
        return null
      }
      if (answer.status !== 'record') return null
      assert.deepEqual(answer.authority, child)
      leases.set(lease, child.zone_root)
      record = Object.freeze({ value: answer.value, raw, txid: child.outpoint.txid, vout: child.outpoint.vout })
      records.set(key(child.zone_root), record)
    }
    return record
  }

  const lookup = {
    admissionMode: 'locking-script', spendNotificationMode: 'none',
    outputAdmittedByTopic () {}, outputEvicted () {},
    async getDocumentation () { return 'Locally selected leased Zone evidence' },
    async getMetaData () { return { name: service, shortDescription: 'Namespace fixture' } },
    async lookup ({ query }) {
      const record = verifiedRecord(query)
      observe(record?.value)
      if (!record) return []
      return [{ txid: record.txid, outputIndex: record.vout,
        context: Array.from(Buffer.from(record.raw)) }]
    }
  }
  return { manager, lookup, verifiedRecord }
}
