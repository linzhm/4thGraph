// Local regtest adapter for the official BSV Overlay Services engine.
import { AsyncLocalStorage } from 'node:async_hooks'
import { execFileSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { closeSync, fstatSync, fsyncSync, openSync, readFileSync, readSync, realpathSync, renameSync,
  rmSync, unwatchFile, watchFile, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, isAbsolute, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { isDeepStrictEqual } from 'node:util'
import { gzip } from 'node:zlib'
import { encodeContext, MAX_CONTEXT, ROUTE_ENCODING } from './context.mjs'
import { DIRECT_PROFILE, loadDirectRoute } from './direct-route.mjs'
import { COMPACT_LEASE_HEADER, COMPACT_LEASE_HEADER_VALUE, compactLeaseOutpoint, isCompactLeasePacket, isCompactLeaseQuestion,
  MAX_COMPACT_LEASE_PACKET, MAX_LOOKUP_QUESTION } from './compact-lease.mjs'

// This reference host takes its headers from the independent regtest fixture.
globalThis.fetch = async () => { throw new Error('outbound HTTP is disabled on this local Overlay host') }

const require = createRequire(process.env.YNS_OVERLAY_PACKAGE_DIR
  ? resolve(process.env.YNS_OVERLAY_PACKAGE_DIR, 'package.json')
  : import.meta.url)
const { default: OverlayExpress } = require('@bsv/overlay-express')
const { PrivateKey, Transaction } = require('@bsv/sdk')
const { json: jsonBody } = createRequire(require.resolve('@bsv/overlay-express'))('body-parser')

const TOPIC = 'tm_yns_lease_v1'
const LOOKUP = 'ls_yns_signed_zone_v1'
const INDEX_LOOKUP = 'ls_yns_index'
const SIGNED_OPERATIONS = new Set(['inventory', 'archive', 'record'])
const MAX_CONFIG = 4 * 1024 * 1024
const HASH = /^[0-9a-f]{64}$/
const MIN_GZIP_BYTES = 1024
const MAX_GZIP_INPUT = 4 * 1024 * 1024
const backend = fileURLToPath(new URL('../bsv_signed_overlay_backend.py', import.meta.url))
const ordinaryVerifier = fileURLToPath(new URL('../bsv_ordinary_overlay_route.py', import.meta.url))

const [python, configArgument, databaseArgument, listenPort] = process.argv.slice(2)
if (!python || !configArgument || !databaseArgument || !/^\d+$/.test(listenPort ?? '') || Number(listenPort) > 65535) {
  throw new Error('Usage: host.mjs PYTHON LOCAL_CONFIG OVERLAY_DB PORT')
}
const config = resolve(configArgument)
const recoveryStage = process.env.YNS_OVERLAY_RECOVERY_STAGE
const recoveryApproval = process.env.YNS_OVERLAY_RECOVERY_VIEW
const compactEvidence = process.env.YNS_OVERLAY_COMPACT_EVIDENCE
const liveApproval = process.env.YNS_OVERLAY_LIVE_APPROVAL === '1'
const APPROVAL_SCHEMA = 'yns.overlay-node-approval/1'
const APPROVAL_GENERATION = /^[0-9a-f]{32}$/
const MAX_APPROVAL_LEASE_MS = 120_000
if (Boolean(recoveryStage) !== Boolean(recoveryApproval)) {
  throw new Error('local Overlay recovery requires both a stage and approved view file')
}
if (liveApproval && !recoveryStage) throw new Error('live node approval requires Overlay recovery paths')
if (recoveryStage && new Set([config, resolve(recoveryStage), resolve(recoveryApproval)]).size !== 3) {
  throw new Error('local Overlay recovery files must use distinct paths')
}
const requestView = new AsyncLocalStorage()
const sha256 = bytes => createHash('sha256').update(bytes).digest()
const digest = bytes => sha256(bytes).toString('hex')

function call({ configPath, configuration, storePath }, operation, request = {}) {
  const args = ['-B', backend, configPath, operation, '--framed-config']
  if (storePath !== undefined) args.push('--expected-store', storePath)
  const output = execFileSync(python, args, {
    input: Buffer.concat([configuration, Buffer.from(JSON.stringify(request))]),
    maxBuffer: 2 * MAX_CONTEXT, timeout: 25000, encoding: 'utf8', stdio: ['pipe', 'pipe', 'pipe'],
  })
  return JSON.parse(output)
}

function configFrame(configPath, data) {
  if (data.length === 0 || data.length > MAX_CONFIG) throw new Error('invalid local Overlay configuration size')
  const size = Buffer.alloc(4)
  size.writeUInt32BE(data.length)
  return { configPath, configuration: Buffer.concat([size, data]) }
}

function viewFromConfig(configPath, data) {
  const frame = configFrame(configPath, data)
  const document = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(data))
  if (Object.hasOwn(document, 'profile')) {
    const candidate = loadDirectRoute(document)
    if (candidate.direct.raw !== null) {
      const { name, kind, root_outpoint, chain, rules } = document
      candidate.compactIdentity = { name, kind, root_outpoint, chain, rules }
    }
    if (!candidate.direct.managedZone) {
      if (!recoveryStage) return candidate
      if (candidate.direct.raw === null) throw new Error('delegated recovery requires a managed Zone store')
      const outpoint = JSON.parse(execFileSync(python, ['-B', ordinaryVerifier], {
        input: data, maxBuffer: 4096, timeout: 25000, stdio: ['pipe', 'pipe', 'pipe'],
      }))
      if (!isDeepStrictEqual(outpoint, candidate.selected.outpoint)) {
        throw new Error('ordinary authority does not match the selected direct route')
      }
      return { ...frame, ...candidate, view: document.view, digest: digest(data),
        admissionBeef: document.payload.route.beef_b64 }
    }
    const verified = call(frame, 'authority')
    const { selected } = candidate
    if (verified.domain !== candidate.direct.signedDomain || verified.target !== selected.target ||
        verified.height !== selected.height || !isDeepStrictEqual(verified.outpoint, selected.outpoint) ||
        !isDeepStrictEqual(verified.view, document.view) || !Array.isArray(verified.identity) || !verified.identity.length ||
        typeof verified.store_path !== 'string' || !isAbsolute(verified.store_path)) {
      throw new Error('managed Zone authority does not match the selected direct route')
    }
    selected.identity.push(verified.identity)
    const pinned = { ...document, zone_store: { ...document.zone_store, store: verified.store_path } }
    return { ...configFrame(configPath, Buffer.from(JSON.stringify(pinned))), ...candidate,
      storePath: verified.store_path, storeSettings: document.zone_store, view: document.view, digest: digest(data),
      admissionBeef: document.payload.delegation.beef_b64 }
  }
  const selected = call(frame, 'authority')
  const view = selected.view
  const headers = new Map(view.headers.map((header, index) => {
    const raw = Buffer.from(header, 'hex')
    const blockHeight = view.checkpoint.height + index + 1
    return [blockHeight, { blockHeight, blockHash: sha256(sha256(raw)).reverse().toString('hex'),
                          merkleRoot: raw.subarray(36, 68).reverse().toString('hex') }]
  }))
  return { ...frame, selected, headers }
}

function loadView() {
  const configPath = realpathSync(config)
  return viewFromConfig(configPath, readFileSync(configPath))
}

let active = loadView()
const identity = JSON.stringify(active.selected.identity)
if (recoveryStage && !active.admissionBeef) throw new Error('recovery requires a verified direct route')
let installing = false
let retryStage = false
let changingAnchor = false
let serving = false
let approvedCache
let compactEvidenceCache
let expiredGeneration
const selectedView = () => requestView.getStore()?.view ?? active
const chainTracker = {
  currentHeight: async () => selectedView().selected.height,
  isValidRootForHeight: async (root, height) => selectedView().headers.get(height)?.merkleRoot === root,
}

const topic = {
  async identifyAdmissibleOutputs(beef, previousCoins) {
    const { txid, vout } = selectedView().selected.outpoint
    const transaction = Transaction.fromBEEF(beef)
    if (transaction.id('hex') !== txid || transaction.outputs[vout] == null) {
      // The engine records an empty successful admission as applied.
      throw new Error('transaction does not create the Lease selected by this view')
    }
    return { outputsToAdmit: [vout], coinsToRetain: previousCoins }
  },
  async getDocumentation() { return 'Admits the configured Lease output in the local regtest view.' },
  async getMetaData() { return { name: TOPIC, shortDescription: 'YNS regtest Lease' } },
}

function fileIdentity({ dev, ino, size, mtimeNs, ctimeNs }) {
  return `${dev}:${ino}:${size}:${mtimeNs}:${ctimeNs}`
}

function readLocalFile(path, limit, cached) {
  const fd = openSync(path, 'r')
  try {
    const info = fstatSync(fd, { bigint: true })
    if (!info.isFile() || info.size === 0n || info.size > BigInt(limit)) {
      throw new Error('invalid local recovery file size')
    }
    const identity = fileIdentity(info)
    if (cached?.identity === identity) return cached
    const size = Number(info.size)
    const bytes = Buffer.alloc(size + 1)
    let length = 0
    while (length < bytes.length) {
      const count = readSync(fd, bytes, length, bytes.length - length, null)
      if (count === 0) break
      length += count
    }
    if (length !== size || fileIdentity(fstatSync(fd, { bigint: true })) !== identity) {
      throw new Error('local recovery file changed while reading')
    }
    return { identity, bytes: bytes.subarray(0, length) }
  } finally {
    closeSync(fd)
  }
}

function localApproval(expected) {
  try {
    const file = readLocalFile(recoveryApproval, MAX_CONFIG + (liveApproval ? 512 : 0), approvedCache)
    if (file !== approvedCache) {
      const document = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(file.bytes))
      approvedCache = { identity: file.identity, document }
    }
    const document = approvedCache.document
    if (!liveApproval) return isDeepStrictEqual(document, expected) ? '' : null
    const now = Date.now()
    if (document == null || Object.keys(document).length !== 4 || document.schema !== APPROVAL_SCHEMA ||
        typeof document.generation !== 'string' || !APPROVAL_GENERATION.test(document.generation) ||
        !Number.isSafeInteger(document.not_after_ms)) return null
    // A clock correction must not re-enable an observed-expired generation.
    if (document.not_after_ms <= now) expiredGeneration = document.generation
    if (expiredGeneration === document.generation || document.not_after_ms - now > MAX_APPROVAL_LEASE_MS ||
        !isDeepStrictEqual(document.view, expected)) return null
    return document.generation
  } catch {
    approvedCache = undefined
    return null
  }
}

function publicApproval(view) {
  return serving && view === active && !changingAnchor ? localApproval(view.view) : null
}

function anchored(transaction, view) {
  const { txid, vout } = view.selected.outpoint
  const proof = transaction.merklePath
  return transaction.id('hex') === txid && transaction.outputs[vout] != null && proof != null &&
    view.headers.get(proof.blockHeight)?.merkleRoot === proof.computeRoot(txid)
}

async function storedOutput(view) {
  const { txid, vout } = view.selected.outpoint
  return host.engine.storage.findOutput(txid, vout, TOPIC, undefined, true)
}

function storedAdmission(view) {
  return host.engine.storage.doesAppliedTransactionExist({ txid: view.selected.outpoint.txid, topic: TOPIC })
}

async function durableAnchor(view) {
  try {
    const [output, applied] = await Promise.all([storedOutput(view), storedAdmission(view)])
    return applied && output?.beef != null && anchored(Transaction.fromBEEF(output.beef), view)
  } catch {
    return false
  }
}

function outputContext(selected, context) {
  const { txid, vout } = selected.outpoint
  return [{ txid, outputIndex: vout, context: Array.from(context) }]
}

function lookupService(name, handle) {
  return {
    admissionMode: 'locking-script',
    spendNotificationMode: 'none',
    outputAdmittedByTopic() {},
    outputEvicted() {},
    async lookup({ query }) {
      const view = selectedView()
      const { selected } = view
      const signedDomain = SIGNED_OPERATIONS.has(query?.operation) ? view.direct?.signedDomain : undefined
      if (query?.domain !== (signedDomain ?? selected.domain) || query.target !== selected.target ||
          query.height !== selected.height) {
        return []
      }
      const context = requestView.getStore()
      const approval = recoveryStage ? publicApproval(view) : null
      if (recoveryStage && (approval === null || !(await durableAnchor(view)) || publicApproval(view) !== approval)) {
        return []
      }
      const outputs = handle(query, view)
      if (recoveryStage && context && outputs.length) context.approval = approval
      return outputs
    },
    async getDocumentation() { return 'Returns an admitted Lease output with scoped YNS evidence in its BRC-24 context.' },
    async getMetaData() { return { name, shortDescription: 'YNS evidence lookup' } },
  }
}

function fenceLookupResponse(_request, response, next) {
  const context = requestView.getStore()
  // The SDK hydrates output BEEF asynchronously after evaluating the lookup
  // formula. Recheck at send time, including the gzip completion callback.
  const send = response.send.bind(response)
  response.send = body => context?.approval !== undefined && publicApproval(context.view) !== context.approval
    ? response.status(503).end() : send(body)
  next()
}

function selectedCompactPacket(target, height) {
  if (!compactEvidence) return null
  try {
    const file = readLocalFile(compactEvidence, MAX_COMPACT_LEASE_PACKET, compactEvidenceCache)
    if (file !== compactEvidenceCache) {
      const packet = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(file.bytes))
      compactEvidenceCache = { ...file, packet: isCompactLeasePacket(packet) ? packet : null }
    }
    const { packet } = compactEvidenceCache
    return packet?.target === target && packet.height === height ? packet : null
  } catch {
    compactEvidenceCache = undefined
    return null
  }
}

async function compactLeaseLookup(question, context) {
  const view = context.view
  const { target, height, ...identity } = question.query
  if (!isDeepStrictEqual(identity, view.compactIdentity)) return null
  // A static archive can carry older or newer evidence for this identity.
  // A managed provider only serves the active, durably admitted route.
  if (!recoveryStage) return selectedCompactPacket(target, height)
  if (target !== view.selected.target || height !== view.selected.height) return null
  const approval = publicApproval(view)
  if (approval === null) return null
  const packet = selectedCompactPacket(target, height)
  if (packet === null || !isDeepStrictEqual(compactLeaseOutpoint(packet), view.selected.outpoint) ||
      !(await durableAnchor(view)) || publicApproval(view) !== approval) return null
  context.approval = approval
  return packet
}

const compactRequestBody = jsonBody({ limit: MAX_LOOKUP_QUESTION, inflate: false })

function handleCompactLookup(request, response, next) {
  if (request.get(COMPACT_LEASE_HEADER) !== COMPACT_LEASE_HEADER_VALUE) return next()
  const context = requestView.getStore()
  response.set('Cache-Control', 'no-store')
  response.set('X-Content-Type-Options', 'nosniff')
  return compactRequestBody(request, response, error => {
    if (error || !isCompactLeaseQuestion(request.body)) {
      return response.status(error?.status === 413 ? 413 : 400).end()
    }
    return compactLeaseLookup(request.body, context)
      .then(result => response.json({ type: 'freeform', result }))
      .catch(() => response.status(503).end())
  })
}

function negotiateLookupEncoding(request, response, next) {
  if (request.get('X-Aggregation') !== 'yes') return next()
  response.vary('Accept-Encoding')
  if (!request.get('Accept-Encoding')) return next()
  const coding = request.acceptsEncodings('gzip', 'identity')
  if (coding === 'identity') return next()
  const allowIdentity = request.acceptsEncodings('identity') === 'identity'
  const send = response.send.bind(response)
  // The pinned OverlayExpress route supplies the serialized BRC-24 Buffer.
  response.send = body => {
    if (response.statusCode !== 200 || response.get('Content-Type') !== 'application/octet-stream' || !Buffer.isBuffer(body)) {
      return send(body)
    }
    if (!coding || body.length > MAX_GZIP_INPUT) {
      return allowIdentity ? send(body) : response.status(406).end()
    }
    if (allowIdentity && body.length < MIN_GZIP_BYTES) return send(body)
    gzip(body, (error, encoded) => {
      if (response.destroyed || response.writableEnded) return
      if (error !== null) {
        if (allowIdentity) send(body)
        else response.status(500).end()
        return
      }
      if (allowIdentity && encoded.length >= body.length) {
        send(body)
        return
      }
      response.set('Content-Encoding', 'gzip')
      send(encoded)
    })
    return response
  }
  next()
}

const operations = new Set(['route', 'dns_record', ...SIGNED_OPERATIONS])
const logger = { log: console.error, info: console.error, warn: console.error, error: console.error, debug() {} }
const host = new OverlayExpress('yns-regtest', PrivateKey.fromRandom().toHex(), 'localhost')
host.app.use((_request, _response, next) => requestView.run({ view: active }, next))
if (recoveryStage) {
  host.app.post('/lookup', fenceLookupResponse)
  host.app.post('/submit', (_request, response, next) => {
    if (publicApproval(selectedView()) === null) return response.status(503).end()
    next()
  })
}
// Engine.lookup serves output lists and hydrates every output with BEEF.
// The opt-in freeform response is handled before the SDK's /lookup route.
host.app.post('/lookup', handleCompactLookup)
host.app.post('/lookup', negotiateLookupEncoding)
host.configureLogger(logger)
host.configurePort(Number(listenPort))
host.configureNetwork('test')
host.configureChainTracker(chainTracker)
host.configureTopicAnchorHeaderResolver(async height => selectedView().headers.get(height))
host.configureEnableGASPSync(false)
host.configureEnableBASMSync(false)
host.configureEngineParams({
  shipTrackers: [], slapTrackers: [], maxLookupResults: 1, unprovenMaintenanceIntervalMs: 0,
  // The regtest host must never publish SHIP/SLAP advertisements or transactions.
  advertiser: {},
})
await host.configureKnex({ client: 'better-sqlite3', connection: { filename: resolve(databaseArgument) }, useNullAsDefault: true })
host.configureTopicManager(TOPIC, topic)
host.configureLookupService(LOOKUP, lookupService(LOOKUP, ({ operation, target, height, domain,
  route_encoding: routeEncoding, authority_profile: profile, ...request }, view) => {
  if (!operations.has(operation)) return []
  if (routeEncoding !== undefined && (operation !== 'route' || routeEncoding !== ROUTE_ENCODING)) return []
  if (view.direct) {
    if (profile !== DIRECT_PROFILE) return []
    const { name, kind, compact, raw, managedZone, signedRecord } = view.direct
    if ((operation === 'route' || operation === 'record') && (request.name !== name || request.kind !== kind)) return []
    if (operation === 'route') {
      if (Object.keys(request).length !== 2) return []
      const context = routeEncoding === ROUTE_ENCODING ? compact : raw
      return context === null ? [] : outputContext(view.selected, context)
    }
    if (!managedZone) {
      return operation === 'record' && Object.keys(request).length === 2 && signedRecord !== null
        ? outputContext(view.selected, signedRecord) : []
    }
    if (!SIGNED_OPERATIONS.has(operation)) return []
  } else if (profile !== undefined) {
    return []
  }
  const response = call(view, operation, { target, height, ...request })
  if (response.status === 'evidence_unavailable') return []
  return outputContext(view.selected, encodeContext(response, routeEncoding === ROUTE_ENCODING))
}))
const advertisedReplica = process.env.YNS_OVERLAY_REPLICA_ORIGIN
if (advertisedReplica && !active.direct) {
  host.configureLookupService(INDEX_LOOKUP, lookupService(INDEX_LOOKUP, (_query, { selected }) =>
    outputContext(selected, encodeContext({ origin: advertisedReplica }))))
}
await host.configureEngine(false)
host.engine.advertiser = undefined

// OverlayExpress 2.9.1 takes a port only. Keep its standard routes local to the fixture.
const listen = host.app.listen.bind(host.app)
host.app.listen = (port, onListening) => listen(port, '127.0.0.1', onListening)

function reportView(status) {
  const { target, height, outpoint } = active.selected
  console.log(JSON.stringify({ status, target, height, outpoint }))
}

function assertCurrentView(baseline, candidate, approval) {
  if (active !== baseline || localApproval(candidate.view) !== approval || realpathSync(config) !== baseline.configPath ||
      digest(readLocalFile(baseline.configPath, MAX_CONFIG).bytes) !== baseline.digest) {
    throw new Error('staged view or committed Overlay configuration changed during recovery')
  }
}

function commitConfig(baseline, candidate, bytes, approval) {
  const path = baseline.configPath
  const directory = dirname(path)
  const temporary = resolve(directory, `.yns-view-${randomUUID()}.tmp`)
  let renamed = false
  try {
    const fd = openSync(temporary, 'wx', 0o600)
    try {
      writeFileSync(fd, bytes)
      fsyncSync(fd)
    } finally {
      closeSync(fd)
    }
    const dir = openSync(directory, 'r')
    try {
      assertCurrentView(baseline, candidate, approval)
      renameSync(temporary, path)
      renamed = true
      fsyncSync(dir)
    } finally {
      closeSync(dir)
    }
  } catch (error) {
    if (!renamed) throw error
    // After rename there is no safe old pointer to keep serving. Restart
    // against the actual committed file and recheck its approved anchor.
    console.error(`cannot sync renamed Overlay configuration: ${error.message}`)
    process.exit(1)
  } finally {
    if (!renamed) rmSync(temporary, { force: true })
  }
}

function archiveReady(view) {
  return !view.direct.managedZone || call(view, 'inventory').status === 'ready'
}

async function admitView(baseline, view, approval) {
  const { txid } = view.selected.outpoint
  const transaction = Transaction.fromBEEF(Buffer.from(view.admissionBeef, 'base64'), txid)
  if (!anchored(transaction, view)) throw new Error('verified route lacks the exact Lease admission proof')
  await requestView.run({ view }, async () => {
    const [output, applied] = await Promise.all([storedOutput(view), storedAdmission(view)])
    assertCurrentView(baseline, view, approval)
    changingAnchor = true
    try {
      if (output != null && applied) {
        // Engine.submit de-duplicates by txid/topic. Reconfirm the existing
        // output so BRC-24 hydration can use the approved branch's proof.
        await host.engine.handleNewMerkleProof(txid, transaction.merklePath, transaction.merklePath.blockHeight)
      } else {
        // An interrupted SDK submit can leave an output without an applied row.
        // Replay its admission rather than treating the partial output as ready.
        await host.engine.submit({ beef: transaction.toBEEF(), topics: [TOPIC] }, undefined, 'historical-tx')
      }
    } finally {
      changingAnchor = false
    }
  })
  if (!(await durableAnchor(view))) throw new Error('staged Lease was not durably admitted')
}

async function installStage() {
  let staged
  try {
    staged = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(
      readLocalFile(recoveryStage, MAX_CONFIG + 1024).bytes))
  } catch (error) {
    if (error.code === 'ENOENT') return
    throw error
  }
  if (staged == null || !Object.hasOwn(staged, 'config') || Object.keys(staged).length !== (liveApproval ? 3 : 2) ||
      (liveApproval && (typeof staged.approval_generation !== 'string' ||
        !APPROVAL_GENERATION.test(staged.approval_generation))) ||
      typeof staged.baseline_sha256 !== 'string' || !HASH.test(staged.baseline_sha256)) {
    throw new Error('invalid local Overlay recovery stage')
  }
  const baseline = active
  const bytes = Buffer.from(JSON.stringify(staged.config))
  if (digest(bytes) === baseline.digest) return // Already committed, including after a restart.
  const approval = liveApproval ? staged.approval_generation : ''
  if (staged.baseline_sha256 !== baseline.digest || localApproval(staged.config?.view) !== approval) {
    throw new Error('staged Overlay recovery differs from its baseline or local approval')
  }
  const candidate = viewFromConfig(baseline.configPath, bytes)
  if (!candidate.admissionBeef || candidate.direct.managedZone !== baseline.direct.managedZone ||
      JSON.stringify(candidate.selected.identity) !== identity || !isDeepStrictEqual(candidate.storeSettings, baseline.storeSettings)) {
    throw new Error('candidate changes the local Overlay identity or archive configuration')
  }
  if (!archiveReady(candidate)) throw new Error('staged Overlay recovery requires a verified signed archive')
  await admitView(baseline, candidate, approval)
  if (!archiveReady(candidate)) throw new Error('staged signed archive became unavailable')
  commitConfig(baseline, candidate, bytes, approval)
  active = candidate
  reportView('view_activated')
}

async function restoreCommittedAnchor() {
  const baseline = active
  const approval = localApproval(baseline.view)
  if (approval === null || await durableAnchor(baseline) || localApproval(baseline.view) !== approval) return
  const bytes = readLocalFile(baseline.configPath, MAX_CONFIG).bytes
  if (digest(bytes) !== baseline.digest) return
  // Retain the prior approved route if an interrupted reconfirmation replaced
  // its stored BEEF. For a signed route, also require its verified archive.
  if (!archiveReady(baseline)) return
  await admitView(baseline, baseline, approval)
}

async function recover() {
  retryStage = true
  if (installing) return
  installing = true
  try {
    while (retryStage) {
      retryStage = false
      try {
        await installStage()
      } catch (error) {
        console.error(error.message)
        reportView('view_rejected')
      }
      try {
        await restoreCommittedAnchor()
      } catch (error) {
        console.error(error.message)
      }
    }
  } finally {
    installing = false
  }
}

function reloadLocalView() {
  try {
    const candidate = loadView()
    if (JSON.stringify(candidate.selected.identity) !== identity) {
      throw new Error('candidate changes the local Overlay identity or archive store')
    }
    active = candidate
    reportView('view_activated')
  } catch (error) {
    console.error(error.message)
    reportView('view_rejected')
  }
}

const triggerRecovery = () => { void recover() }

// The SDK creates its storage tables during start(). Keep managed routes
// closed until startup has rechecked the committed anchor against those tables.
await host.start()
if (!host.server.listening) await once(host.server, 'listening')
process.on('SIGHUP', recoveryStage ? triggerRecovery : reloadLocalView)
if (recoveryStage) {
  for (const path of [recoveryStage, recoveryApproval]) watchFile(path, { interval: 250, persistent: false }, triggerRecovery)
  await recover()
}
serving = true
const address = host.server?.address()
console.log(JSON.stringify({ status: 'ready', port: address?.port ?? Number(listenPort) }))
process.once('SIGTERM', () => {
  if (recoveryStage) {
    for (const path of [recoveryStage, recoveryApproval]) unwatchFile(path, triggerRecovery)
  }
  void host.close()
})
