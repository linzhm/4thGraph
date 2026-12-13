#!/usr/bin/env node
/** Operator-configured HTTPS transport for the existing YNS mailbox process interface. */
import { AsyncLocalStorage } from 'node:async_hooks'
import { constants, closeSync, fstatSync, openSync, readFileSync, readSync } from 'node:fs'
import { request as httpsRequest } from 'node:https'
import { createRequire } from 'node:module'
import { dirname, isAbsolute, resolve } from 'node:path'

const BOX = 'yns-archive-notices'
const MAX_BODY = 8192
const MAX_CIPHER = MAX_BODY + 48 // Wallet AES-GCM IV and tag.
const MAX_LINE = 2 * MAX_BODY
const MAX_HTTP_BODY = 128 * 1024
const MAX_HANDSHAKE_RESPONSE = 16 * 1024
const MAX_LIST_RESPONSE = 8 * 1024 * 1024 // Standard MessageBox list page budget.
const MAX_OFFSET = 100_000
const PAGE_SIZE = 4
const PATHS = new Set(['/.well-known/auth', '/sendMessage', '/listMessages', '/acknowledgeMessage'])
const AUTH_HEADERS = new Set([
  'content-type', 'x-bsv-auth-version', 'x-bsv-auth-identity-key', 'x-bsv-auth-nonce',
  'x-bsv-auth-your-nonce', 'x-bsv-auth-signature', 'x-bsv-auth-request-id',
])
const SDK_VERSION = '4.2.2'
const TIMEOUT_MS = 5000
const utf8 = new TextDecoder('utf-8', { fatal: true })

function exactObject(value, keys) {
  return value !== null && typeof value === 'object' && !Array.isArray(value) &&
    Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key))
}

function loadSdk(directory) {
  const require = createRequire(directory ? resolve(directory, 'package.json') : import.meta.url)
  const entry = require.resolve('@bsv/sdk')
  const manifest = JSON.parse(readFileSync(resolve(dirname(entry), '../../package.json'), 'utf8'))
  if (manifest.name !== '@bsv/sdk' || manifest.version !== SDK_VERSION) throw new Error('unexpected BSV SDK version')
  return require(entry)
}

function readLocalFile(path, maxBytes, privateFile = false) {
  if (!isAbsolute(path)) throw new Error('expected an absolute mailbox file path')
  const descriptor = openSync(path, constants.O_RDONLY | constants.O_NONBLOCK | constants.O_NOFOLLOW)
  try {
    const file = fstatSync(descriptor)
    const permissions = file.mode & 0o777
    if (!file.isFile() || file.size < 1 || file.size > maxBytes ||
        (privateFile && permissions !== 0o600 && permissions !== 0o400)) {
      throw new Error('invalid mailbox file')
    }
    const buffer = Buffer.alloc(file.size + 1)
    let length = 0
    while (length < buffer.length) {
      const count = readSync(descriptor, buffer, length, buffer.length - length, null)
      if (count === 0) break
      length += count
    }
    if (length !== file.size) throw new Error('mailbox file changed during read')
    return buffer.subarray(0, length)
  } finally {
    closeSync(descriptor)
  }
}

function originOf(value) {
  const url = new URL(value)
  if (value.length > 255 || url.protocol !== 'https:' || url.origin !== value || url.port === '0') {
    throw new Error('expected a canonical HTTPS origin')
  }
  return url.origin
}

function keyValidator(PublicKey) {
  return value => {
    if (typeof value !== 'string' || !/^(02|03)[a-f\d]{64}$/.test(value) ||
        PublicKey.fromString(value).toString() !== value) throw new Error('invalid compressed identity')
    return value
  }
}

function decodeBody(value, maxBytes) {
  if (typeof value !== 'string' || value.length > 4 * Math.ceil(maxBytes / 3)) {
    throw new Error('oversized mailbox body')
  }
  const bytes = Buffer.from(value, 'base64')
  if (bytes.length < 1 || bytes.length > maxBytes || bytes.toString('base64') !== value) {
    throw new Error('invalid mailbox body')
  }
  return bytes
}

function mailboxId(value) {
  return typeof value === 'string' && /^[\x20-\x7e]{1,128}$/.test(value)
}

async function httpsBody(incoming, maxBytes) {
  if (Number(incoming.headers['content-length']) > maxBytes ||
      (incoming.headers['content-encoding'] ?? 'identity') !== 'identity') {
    incoming.destroy()
    throw new Error('invalid mailbox response framing')
  }
  let length = 0
  const chunks = []
  for await (const chunk of incoming) {
    length += chunk.length
    if (length > maxBytes) throw new Error('mailbox response exceeds its limit')
    chunks.push(chunk)
  }
  return Buffer.concat(chunks, length)
}

function mailboxClient(AuthFetch, wallet, origin, ca, expectedIdentityKey) {
  const requests = new AsyncLocalStorage()
  const transport = async (location, options) => {
    const url = new URL(location)
    const deadline = requests.getStore()
    if (!deadline || url.origin !== origin || !PATHS.has(url.pathname) ||
        url.href !== origin + url.pathname || options.method !== 'POST' || options.redirect !== 'error' ||
        typeof options.body !== 'string') {
      throw new Error('invalid mailbox transport request')
    }
    const signal = AbortSignal.any([deadline, options.signal])
    signal.throwIfAborted()
    const payload = Buffer.from(options.body)
    if (payload.length > MAX_HTTP_BODY) throw new Error('mailbox request exceeds its limit')
    const headers = new Headers(options.headers)
    if ([...headers.keys()].some(name => !AUTH_HEADERS.has(name))) throw new Error('unexpected mailbox request header')
    headers.set('content-length', String(payload.length))
    headers.set('accept-encoding', 'identity')
    const incoming = await new Promise((accept, reject) => {
      // The direct request has no proxy or redirect handler. The dedicated CA
      // and normal TLS hostname check apply to every connection.
      const outgoing = httpsRequest(url, {
        agent: false, ca, rejectUnauthorized: true, minVersion: 'TLSv1.2', signal,
        method: 'POST', headers: Object.fromEntries(headers), maxHeaderSize: 16 * 1024,
      }, accept)
      outgoing.once('error', reject)
      outgoing.end(payload)
    })
    const status = incoming.statusCode
    if (status < 200 || (status >= 300 && status < 400)) {
      incoming.destroy()
      throw new Error('mailbox transport rejected the status')
    }
    const path = url.pathname
    const maxBytes = path === '/listMessages' ? MAX_LIST_RESPONSE
      : path === '/.well-known/auth' ? MAX_HANDSHAKE_RESPONSE : MAX_HTTP_BODY
    const body = await httpsBody(incoming, maxBytes)
    return new Response(status === 204 || status === 205 ? null : body, { status, headers: incoming.headers })
  }
  const connect = () => new AuthFetch(wallet, undefined, undefined, undefined, {
    maxResponseBytes: MAX_LIST_RESPONSE, maxHandshakeResponseBytes: MAX_HANDSHAKE_RESPONSE,
    requestTimeoutMs: TIMEOUT_MS, responseTimeoutMs: TIMEOUT_MS,
  }, transport)
  let auth = connect()

  return async (path, document) => {
    const command = new AbortController()
    const timeout = setTimeout(() => command.abort(), TIMEOUT_MS)
    try {
      return await requests.run(command.signal, async () => {
        const response = await auth.fetch(origin + path, {
          method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(document),
          expectedIdentityKey, requireMutualAuth: true, allowPayments: false,
          retryCounter: 1, signal: command.signal,
        })
        return { status: response.status, document: await response.json() }
      })
    } catch {
      // Outbox retries retain the original delivery ID. Never retry an
      // uncertain application request here.
      auth = connect()
      throw new Error('MessageBox HTTPS request failed')
    } finally {
      clearTimeout(timeout)
      command.abort()
    }
  }
}

function successful(reply) {
  if (reply.status !== 200 || reply.document?.status !== 'success') throw new Error('MessageBox operation failed')
  return reply.document
}

async function openDelivery(wallet, publicKey, item) {
  try {
    if (!mailboxId(item.messageId) || typeof item.body !== 'string' || item.body.length > 2 * MAX_CIPHER) return null
    const sender = publicKey(item.sender)
    const wrapper = JSON.parse(item.body)
    if (!exactObject(wrapper, ['message']) || typeof wrapper.message !== 'string') return null
    const envelope = JSON.parse(wrapper.message)
    if (!exactObject(envelope, ['encryptedMessage'])) return null
    const ciphertext = decodeBody(envelope.encryptedMessage, MAX_CIPHER)
    const { plaintext } = await wallet.decrypt({
      protocolID: [1, 'messagebox'], keyID: '1', counterparty: sender, ciphertext: [...ciphertext],
    })
    if (plaintext.length < 1 || plaintext.length > MAX_BODY) return null
    return { sender, mailbox_id: item.messageId, body: Buffer.from(plaintext).toString('base64'),
      encrypted_bytes: ciphertext.length }
  } catch {
    return null
  }
}

async function commandReply(wallet, publicKey, call, command) {
  if (command?.op === 'list' && exactObject(command, ['op', 'cursor'])) {
    const cursor = command.cursor
    const offset = cursor === null ? 0 : Number(cursor)
    if (cursor !== null && (typeof cursor !== 'string' || !Number.isInteger(offset) || offset < 0 ||
        offset > MAX_OFFSET || cursor !== String(offset))) throw new Error('invalid mailbox cursor')
    const result = successful(await call('/listMessages', { messageBox: BOX, limit: PAGE_SIZE, offset }))
    if (!Array.isArray(result.messages) || result.messages.length > PAGE_SIZE || typeof result.hasMore !== 'boolean' ||
        result.nextOffset !== offset + result.messages.length ||
        (result.hasMore && (result.nextOffset <= offset || result.nextOffset > MAX_OFFSET))) {
      throw new Error('invalid mailbox page')
    }
    const messages = await Promise.all(result.messages.map(item => openDelivery(wallet, publicKey, item)))
    return { status: 'ok', messages: messages.filter(item => item !== null),
      cursor: result.hasMore ? String(result.nextOffset) : null }
  }
  if (command?.op === 'send' && exactObject(command, ['op', 'recipient', 'body'])) {
    const recipient = publicKey(command.recipient)
    const plaintext = decodeBody(command.body, MAX_BODY)
    const { hmac } = await wallet.createHmac({ protocolID: [1, 'yns messagebox delivery'], keyID: '1',
      counterparty: 'self', data: [...Buffer.from(recipient), ...plaintext] })
    const id = Buffer.from(hmac).toString('hex')
    const { ciphertext } = await wallet.encrypt({ protocolID: [1, 'messagebox'], keyID: '1',
      counterparty: recipient, plaintext: [...plaintext] })
    const body = JSON.stringify({ encryptedMessage: Buffer.from(ciphertext).toString('base64') })
    const reply = await call('/sendMessage', { message: { recipient, messageBox: BOX, messageId: id, body } })
    if (reply.status === 400 && reply.document?.code === 'ERR_DUPLICATE_MESSAGE') {
      return { status: 'ok', mailbox_id: id, encrypted_bytes: null }
    }
    const result = successful(reply)
    if (!Array.isArray(result.results) || result.results.length !== 1 ||
        result.results[0]?.recipient !== recipient || result.results[0]?.messageId !== id) {
      throw new Error('MessageBox did not confirm the requested delivery')
    }
    return { status: 'ok', mailbox_id: id, encrypted_bytes: ciphertext.length }
  }
  if (command?.op === 'ack' && exactObject(command, ['op', 'mailbox_id']) && mailboxId(command.mailbox_id)) {
    successful(await call('/acknowledgeMessage', { messageIds: [command.mailbox_id] }))
    return { status: 'ok' }
  }
  throw new Error('invalid mailbox command')
}

function writeReply(reply) {
  return new Promise((accept, reject) => {
    process.stdout.write(JSON.stringify(reply) + '\n', error => error ? reject(error) : accept())
  })
}

async function serve(wallet, validateKey, call) {
  let pending = Buffer.alloc(0)
  for await (const chunk of process.stdin) {
    let position = 0
    while (position < chunk.length) {
      const newline = chunk.indexOf(10, position)
      const end = newline < 0 ? chunk.length : newline
      if (pending.length + end - position >= MAX_LINE) throw new Error('mailbox command exceeds its limit')
      const part = chunk.subarray(position, end)
      const line = pending.length === 0 ? part : Buffer.concat([pending, part])
      if (newline < 0) {
        pending = line
        break
      }
      position = newline + 1
      pending = Buffer.alloc(0)
      let reply
      try {
        reply = await commandReply(wallet, validateKey, call, JSON.parse(utf8.decode(line)))
      } catch {
        reply = { status: 'error', reason: 'MessageBox command failed' }
      }
      await writeReply(reply)
    }
  }
  if (pending.length) throw new Error('incomplete mailbox command')
}

async function main(args) {
  if (args.length < 4 || args.length > 5 || (args[4] !== undefined && !isAbsolute(args[4]))) {
    throw new Error('usage: node messagebox-https.mjs HTTPS_ORIGIN SERVER_PUBKEY IDENTITY_FILE TLS_CA_FILE [OVERLAY_PACKAGE_DIR]')
  }
  const [address, expected, keyPath, caPath, packageDirectory] = args
  const origin = originOf(address)
  const { AuthFetch, PrivateKey, ProtoWallet, PublicKey } = loadSdk(packageDirectory)
  const validateKey = keyValidator(PublicKey)
  const expectedIdentity = validateKey(expected)
  const scalar = utf8.decode(readLocalFile(keyPath, 66, true))
  if (!/^[a-f\d]{64}\r?\n?$/i.test(scalar)) throw new Error('expected a private mailbox scalar')
  const hex = scalar.trim().toLowerCase()
  const privateKey = PrivateKey.fromHex(hex)
  if (privateKey.isZero() || privateKey.toHex() !== hex) throw new Error('invalid private mailbox scalar')
  const identity = privateKey.toPublicKey().toString()
  if (identity === expectedIdentity) throw new Error('mailbox server needs a distinct identity')
  const ca = readLocalFile(caPath, 64 * 1024)
  const wallet = new ProtoWallet(privateKey)
  const call = mailboxClient(AuthFetch, wallet, origin, ca, expectedIdentity)
  await writeReply({ status: 'ready', identity })
  await serve(wallet, validateKey, call)
}

main(process.argv.slice(2)).catch(() => {
  process.stderr.write('HTTPS MessageBox adapter stopped. Check the origin, identity, private key, CA and SDK configuration.\n')
  process.exitCode = 1
})
