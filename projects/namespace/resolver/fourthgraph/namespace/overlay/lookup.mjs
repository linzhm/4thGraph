#!/usr/bin/env node
/** BRC-24 lookup against one operator-configured Overlay endpoint. */
import { createHash } from 'node:crypto'
import { closeSync, constants, fstatSync, openSync, readSync } from 'node:fs'
import { request as requestHttp } from 'node:http'
import { request as requestHttps } from 'node:https'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import { Readable } from 'node:stream'
import { decodeContext, MAX_CONTEXT, MAX_DELEGATION_CONTEXT, ROUTE_ENCODING } from './context.mjs'
import { DIRECT_PROFILE } from './direct-route.mjs'
import { COMPACT_LEASE_HEADER, COMPACT_LEASE_HEADER_VALUE, COMPACT_LEASE_SERVICE, isCompactLeasePacket,
  isCompactLeaseQuestion, MAX_LOOKUP_QUESTION } from './compact-lease.mjs'

const services = new Set(['ls_yns_signed_zone_v1', 'ls_yns_index', COMPACT_LEASE_SERVICE])
const maxResponseBytes = 4 * 1024 * 1024
const maxOutputs = 32
const maxCaBytes = 64 * 1024

function loadSdk() {
  const packageRoot = process.env.YNS_OVERLAY_PACKAGE_DIR
  const require = createRequire(packageRoot ? resolve(packageRoot, 'package.json') : import.meta.url)
  return require('@bsv/sdk')
}

function loopbackOrigin(value) {
  const match = /^http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})$/.exec(value ?? '')
  if (match === null || Number(match[1]) > 65535) {
    throw new Error('expected an explicitly configured http://127.0.0.1:PORT origin')
  }
  return new URL(value).origin
}

function approvedHttpsOrigin(value) {
  try {
    const url = new URL(value)
    if (value.length <= 255 && url.protocol === 'https:' && url.port !== '0' && url.origin === value) {
      return url.origin
    }
  } catch { /* Use the same diagnostic for every rejected origin. */ }
  throw new Error('expected an explicitly configured canonical HTTPS origin')
}

function readCa(path) {
  let fd
  try {
    fd = openSync(path, constants.O_RDONLY | constants.O_NONBLOCK)
    const stat = fstatSync(fd)
    if (!stat.isFile() || stat.size === 0 || stat.size > maxCaBytes) throw new Error()
    const bytes = Buffer.alloc(stat.size + 1)
    let length = 0
    while (length < bytes.length) {
      const count = readSync(fd, bytes, length, bytes.length - length, null)
      if (count === 0) break
      length += count
    }
    if (length !== stat.size) throw new Error()
    return bytes.subarray(0, length)
  } catch {
    throw new Error('expected a nonempty regular TLS CA file of at most 64 KiB')
  } finally {
    if (fd !== undefined) closeSync(fd)
  }
}

function lookupOptions(args) {
  const [address, ...flags] = args
  let gzip = false
  let caPath
  for (let index = 0; index < flags.length; index++) {
    const flag = flags[index]
    if (flag === '--gzip' && !gzip) gzip = true
    else if (flag === '--tls-ca' && caPath === undefined && flags[index + 1] && !flags[index + 1].startsWith('--')) {
      caPath = flags[++index]
    } else {
      throw new Error('usage: node lookup.mjs ORIGIN [--gzip] [--tls-ca FILE]')
    }
  }
  if (caPath === undefined) return { origin: loopbackOrigin(address), gzip }
  return { origin: approvedHttpsOrigin(address), gzip, ca: readCa(caPath) }
}

async function readQuestion() {
  const chunks = []
  let length = 0
  for await (const chunk of process.stdin) {
    length += chunk.length
    if (length > MAX_LOOKUP_QUESTION) throw new Error('lookup question exceeds the input limit')
    chunks.push(chunk)
  }
  const text = new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks))
  const question = JSON.parse(text)
  if (question === null || typeof question !== 'object' || Array.isArray(question) ||
      Object.keys(question).length !== 2 || !services.has(question.service) ||
      question.query === null || typeof question.query !== 'object' || Array.isArray(question.query)) {
    throw new Error('expected a YNS BRC-24 lookup question')
  }
  if (question.service === COMPACT_LEASE_SERVICE && !isCompactLeaseQuestion(question)) {
    throw new Error('invalid compact Lease lookup question')
  }
  return question
}

function parseOutput(Transaction, output, compactRoute, maxContextBytes) {
  // The BEEF supplies the lookup subject, not a proof of its authority. The
  // YNS verifier still checks context and actual chain state independently.
  const transaction = Transaction.fromBEEF(output.beef)
  const txid = transaction.id('hex')
  const { outputIndex } = output
  if (!Number.isInteger(outputIndex) || outputIndex < 0 || outputIndex >= transaction.outputs.length ||
      (output.txid !== undefined && output.txid !== txid)) {
    throw new Error('lookup output does not match its BEEF transaction')
  }
  return { txid, outputIndex, context: decodeContext(output.context, compactRoute, maxContextBytes) }
}

function requestLookup(url, options, gzip, requestBytes, ca, isCompact) {
  const headers = new Headers(options.headers)
  if (ca !== undefined && [...headers.keys()].some(name => name !== 'content-type' && name !== 'x-aggregation')) {
    throw new Error('SDK HTTPS lookup supplied an unexpected header')
  }
  headers.set('accept-encoding', gzip ? 'gzip' : 'identity')
  headers.set('content-length', requestBytes)
  if (isCompact) headers.set(COMPACT_LEASE_HEADER, COMPACT_LEASE_HEADER_VALUE)
  // Native fetch decodes gzip before exposing its body. Count on the HTTP
  // stream and hand the same decoded binary response to the SDK.
  const request = ca === undefined ? requestHttp : requestHttps
  const tls = ca === undefined ? {} : { ca, agent: false, rejectUnauthorized: true, minVersion: 'TLSv1.2' }
  return new Promise((resolve, reject) => {
    const outgoing = request(url, {
      ...tls, method: options.method, headers: Object.fromEntries(headers), signal: options.signal,
    }, resolve)
    outgoing.once('error', reject)
    outgoing.end(options.body)
  })
}

async function main() {
  const { origin, gzip, ca } = lookupOptions(process.argv.slice(2))
  const question = await readQuestion()
  const isCompact = question.service === COMPACT_LEASE_SERVICE
  const { HTTPSOverlayLookupFacilitator, Transaction } = loadSdk()
  let requestBytes = 0
  let responseBytes = 0
  let decodedResponseBytes = 0
  let contentEncoding = 'identity'
  const responseHash = ca === undefined ? null : createHash('sha256')
  const transport = async (url, options) => {
    if (String(url) !== `${origin}/lookup` || options.method !== 'POST' || options.redirect !== 'error' ||
        typeof options.body !== 'string') {
      throw new Error('SDK lookup requested an unexpected transport destination or form')
    }
    requestBytes = Buffer.byteLength(options.body)
    const incoming = await requestLookup(url, options, gzip, requestBytes, ca, isCompact)
    const status = incoming.statusCode
    const init = { status, statusText: incoming.statusMessage }
    if (status < 200 || status >= 300 || status === 204 || status === 205) {
      incoming.destroy()
      return new Response(null, init)
    }
    contentEncoding = incoming.headers['content-encoding']?.trim().toLowerCase() ?? 'identity'
    if (contentEncoding !== 'identity' && !(gzip && contentEncoding === 'gzip')) {
      incoming.destroy()
      throw new Error('unexpected HTTP lookup content encoding')
    }
    if (Number(incoming.headers['content-length']) > maxResponseBytes) {
      incoming.destroy()
      throw new Error('encoded HTTP lookup body exceeds the response limit')
    }
    const type = incoming.headers['content-type']
    if (isCompact && type?.split(';', 1)[0].trim().toLowerCase() !== 'application/json') {
      incoming.destroy()
      throw new Error('expected a JSON compact Lease response')
    }
    const wire = Readable.toWeb(incoming, {
      strategy: { highWaterMark: incoming.readableHighWaterMark, size: chunk => chunk.byteLength },
    }).pipeThrough(new TransformStream({
      transform(chunk, controller) {
        responseBytes += chunk.byteLength
        if (responseBytes > maxResponseBytes) {
          throw new Error('encoded HTTP lookup body exceeds the response limit')
        }
        responseHash?.update(chunk)
        controller.enqueue(chunk)
      },
    }))
    const body = contentEncoding === 'gzip' ? wire.pipeThrough(new DecompressionStream('gzip')) : wire
    return new Response(body, { ...init, headers: type === undefined ? {} : { 'content-type': type } })
  }
  const facilitator = new HTTPSOverlayLookupFacilitator(transport, ca === undefined)
  const isRoute = question.service === 'ls_yns_signed_zone_v1' && question.query.operation === 'route'
  const outputLimit = isRoute ? 1 : maxOutputs
  const started = performance.now()
  const answer = await facilitator.lookup(origin, question, 10_000, undefined, {
    maxResponseBytes,
    maxOutputs: outputLimit,
    consumeBytes: (length) => { decodedResponseBytes += length }
  })
  let result
  if (isCompact) {
    if (answer.type !== 'freeform' || Object.keys(answer).length !== 2 ||
        (answer.result !== null && !isCompactLeasePacket(answer.result, question.query))) {
      throw new Error('expected a bounded compact Lease proof or an unavailable answer')
    }
    result = { compactProof: answer.result }
  } else {
    if (answer.type !== 'output-list' || answer.outputs.length > outputLimit) {
      throw new Error('expected a bounded BRC-24 output-list answer')
    }
    const compactRoute = isRoute && question.query.route_encoding === ROUTE_ENCODING
    const directSubname = compactRoute && question.query.authority_profile === DIRECT_PROFILE &&
      typeof question.query.name === 'string' && question.query.name.includes('.')
    const maxContextBytes = directSubname ? MAX_DELEGATION_CONTEXT : MAX_CONTEXT
    result = { outputs: answer.outputs.map(output => parseOutput(Transaction, output, compactRoute, maxContextBytes)) }
  }
  Object.assign(result, { requestBytes, responseBytes, decodedResponseBytes, contentEncoding })
  if (responseHash !== null) {
    result.responseBodySha256 = responseHash.digest('hex')
    result.elapsedMs = Math.round((performance.now() - started) * 1000) / 1000
  }
  process.stdout.write(JSON.stringify(result) + '\n')
}

main().catch((error) => {
  process.stderr.write(`${error.message}\n`)
  process.exitCode = 1
})
