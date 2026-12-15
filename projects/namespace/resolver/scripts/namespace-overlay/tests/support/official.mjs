import assert from 'node:assert/strict'
import {pathToFileURL} from 'node:url'
const [, , modules, port] = process.argv
const root = pathToFileURL(modules + '/@bsv/overlay/dist/esm/src/')
const {BASMRemote} = await import(new URL('BASMRemote.js',root))
const {computeBasmRoot, computeTac} = await import(new URL('BASM.js',root))
const topic = 'tm_large'
const origin = 'https://offline.invalid'
assert.match(port,/^\d+$/)
const paths = ['/requestTopicAnchorTip','/requestTopicAnchorRange','/requestAdmittedList']
const remote = new BASMRemote(origin,topic,async (url, options) => {
  const path = paths.shift()
  assert.equal(url, origin + path)
  assert.equal(options.method, 'POST')
  assert.equal(new Headers(options.headers).get('X-BSV-Topic'),topic)
  return fetch('http://127.0.0.1:' + port + path, {...options,redirect:'error'})
})
const tip = await remote.requestTopicAnchorTip()
assert.equal(tip.blockHeight,106)
const {anchors} = await remote.requestTopicAnchorRange(106,106)
assert.equal(anchors.length,1)
const [a] = anchors
const list = await remote.requestAdmittedList(106,a.blockHash)
assert.equal(list.blockHash,a.blockHash)
assert.equal(a.admittedCount,1)
assert.equal(list.admitted.length,1)
assert.equal(list.admitted[0].blockIndex,1)
const basm = computeBasmRoot(list.admitted)
const tac = computeTac('00'.repeat(32),a.blockHash,basm)
assert.equal(basm,a.basmRoot)
assert.equal(tac,a.tac)
assert.equal(tac,tip.tac)
assert.equal(paths.length,0)
console.log('Official BASMRemote H106', {basm,tac})
