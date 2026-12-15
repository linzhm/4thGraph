import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
const modules = process.env.BASM_TEST_MODULES
const { Beef } = await import(pathToFileURL(modules + '/@bsv/sdk/dist/esm/src/transaction/Beef.js'))
const archive = JSON.parse(readFileSync('../../tests/fixtures/confirmed-path-open.json'))
const original = Beef.fromBinary([...Buffer.from(archive.beef_hex, 'hex')])
const bytes = readFileSync(0)
const prefix = Beef.fromBinary([...bytes])
const sha = b => createHash('sha256').update(Buffer.from(b)).digest()
const hash = b => sha(sha(b)).reverse().toString('hex')
let prev = archive.checkpoint.block_hash
const roots = new Map()
for (const [i, hex] of archive.headers.entries()) {
  const header = Buffer.from(hex,'hex')
  assert.equal(header.length,80)
  assert.equal(Buffer.from(header.subarray(4,36)).reverse().toString('hex'),prev)
  prev = hash(header)
  roots.set(archive.checkpoint.height+1+i,Buffer.from(header.subarray(36,68)).reverse().toString('hex'))
}
assert.equal(prev,'302e463c293312939cc839de47f87f9fec8db8a2a6a846b9cfd5315a6fe7e20f')
const n = Number(process.argv[2] ?? 4)
assert.ok(n===3 || n===4)
assert.equal(prefix.txs.length,n)
assert.equal(prefix.bumps.length,n)
for (let i=0;i<n;i++) {
  const tx = prefix.txs[i]
  assert.deepEqual(tx.rawTx,original.txs[i].rawTx)
  assert.equal(tx.bumpIndex,i)
  const p = prefix.bumps[i]
  assert.equal(p.blockHeight,102+i)
  assert.deepEqual(p.toBinary(),original.bumps[i].toBinary())
  assert.equal(p.computeRoot(hash(tx.rawTx)),roots.get(102+i))
}
assert.equal(hash(prefix.txs[n-1].rawTx),n===3 ? archive.transactions.mo : archive.transactions.open)
const checked = []
assert.equal(await prefix.verify({isValidRootForHeight:async (root,h)=>{
  checked.push(h)
  return roots.get(h)===root
}},false),true)
assert.deepEqual(checked,[102,103,104,105].slice(0,n))
console.log(`SDK verified H${101+n} prefix`,bytes.length,'bytes SHA256',sha(bytes).toString('hex'))
