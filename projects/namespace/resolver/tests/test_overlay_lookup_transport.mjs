import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { once } from 'node:events'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { createServer as createHttpsServer } from 'node:https'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { gzipSync } from 'node:zlib'

const lookup = new URL('../fourthgraph/namespace/overlay/lookup.mjs', import.meta.url)
const packageRoot = process.env.YNS_OVERLAY_PACKAGE_DIR
const { Beef } = createRequire(packageRoot ? resolve(packageRoot, 'package.json') : lookup)('@bsv/sdk')
const empty = Buffer.concat([Buffer.of(0), Buffer.from(new Beef().toBinary())])
const question = JSON.stringify({ service: 'ls_yns_index', query: { operation: 'inventory' } })
const maxBytes = 4 * 1024 * 1024

async function invoke(address, flags, env = process.env) {
  const args = [fileURLToPath(lookup), address, ...flags]
  const child = spawn(process.execPath, args, { timeout: 15_000, env })
  const output = { stdout: '', stderr: '' }
  for (const stream of ['stdout', 'stderr']) {
    child[stream].setEncoding('utf8').on('data', text => { output[stream] += text })
  }
  child.stdin.end(question)
  const [code] = await once(child, 'close')
  return { code, ...output }
}

async function query(send, gzip = true) {
  const server = createServer((request, response) => {
    request.resume()
    send(response, request.headers['accept-encoding'])
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  try {
    return await invoke(`http://127.0.0.1:${server.address().port}`, gzip ? ['--gzip'] : [])
  } finally {
    server.closeAllConnections()
    await new Promise(resolve => server.close(resolve))
  }
}

function binary(response, encoding) {
  response.setHeader('Content-Type', 'application/octet-stream')
  if (encoding !== undefined) response.setHeader('Content-Encoding', encoding)
}

test('HTTP identity fallback and gzip both preserve the SDK answer and count bytes', async () => {
  for (const coding of ['identity', 'gzip']) {
    const wire = coding === 'gzip' ? gzipSync(empty) : empty
    const result = await query((response, acceptEncoding) => {
      assert.equal(acceptEncoding, 'gzip')
      binary(response, coding === 'gzip' ? coding : undefined)
      response.end(wire)
    })
    assert.equal(result.code, 0, result.stderr)
    assert.deepEqual(JSON.parse(result.stdout), {
      outputs: [], requestBytes: Buffer.byteLength(question),
      responseBytes: wire.length, decodedResponseBytes: empty.length, contentEncoding: coding,
    })
  }
})

test('HTTP lookup fails closed on an unsolicited encoding or truncated gzip', async () => {
  const encoded = gzipSync(empty)
  const unsolicited = await query((response, acceptEncoding) => {
    assert.equal(acceptEncoding, 'identity')
    binary(response, 'gzip')
    response.end(encoded)
  }, false)
  assert.notEqual(unsolicited.code, 0)
  assert.match(unsolicited.stderr, /unexpected HTTP lookup content encoding/)
  assert.equal(unsolicited.stdout, '')

  const truncated = await query(response => {
    binary(response, 'gzip')
    response.end(encoded.subarray(0, -1))
  })
  assert.notEqual(truncated.code, 0)
  assert.equal(truncated.stdout, '')
})

test('HTTP lookup stays at the approved request destination', async () => {
  let requests = 0
  const result = await query(response => {
    requests++
    response.writeHead(307, { Location: '/another-route' })
    response.end()
  })
  assert.equal(requests, 1)
  assert.notEqual(result.code, 0)
  assert.match(result.stderr, /307/)
  assert.equal(result.stdout, '')
})

test('HTTP lookup caps chunked wire bytes and separately caps decoded bytes', async () => {
  const excessive = Buffer.alloc(maxBytes + 1)
  const wire = await query(response => {
    binary(response)
    response.write(excessive.subarray(0, maxBytes))
    response.end(excessive.subarray(maxBytes))
  })
  assert.notEqual(wire.code, 0)
  assert.match(wire.stderr, /encoded HTTP lookup body exceeds the response limit/)
  assert.equal(wire.stdout, '')

  const decoded = await query(response => {
    binary(response, 'gzip')
    response.end(gzipSync(excessive))
  })
  assert.notEqual(decoded.code, 0)
  assert.match(decoded.stderr, /maxResponseBytes/)
  assert.equal(decoded.stdout, '')
})

test('HTTPS lookup authenticates the configured CA and hostname before sending the query', async () => {
  const directory = mkdtempSync(join(tmpdir(), 'yns-lookup-tls-'))
  const file = name => join(directory, name)
  const openssl = (...args) => execFileSync('openssl', args, { cwd: directory, stdio: ['ignore', 'pipe', 'pipe'] })
  try {
    writeFileSync(file('ca.conf'), '[req]\ndistinguished_name=dn\n[dn]\n[extensions]\n' +
      'basicConstraints=critical,CA:true\nkeyUsage=critical,keyCertSign\n')
    writeFileSync(file('server.ext'), 'basicConstraints=critical,CA:false\nextendedKeyUsage=serverAuth\n' +
      'subjectAltName=DNS:localhost\n')
    for (const name of ['ca', 'unrelated']) {
      openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', `/CN=${name}`,
        '-config', 'ca.conf', '-extensions', 'extensions', '-keyout', `${name}.key`, '-out', `${name}.pem`)
    }
    openssl('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=localhost', '-config', 'ca.conf',
      '-keyout', 'server.key', '-out', 'server.csr')
    openssl('x509', '-req', '-in', 'server.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial',
      '-extfile', 'server.ext', '-days', '1', '-out', 'server.pem')

    const wire = gzipSync(empty)
    const requests = []
    let redirect = false
    const server = createHttpsServer({ key: readFileSync(file('server.key')), cert: readFileSync(file('server.pem')) },
      (request, response) => {
        requests.push({ path: request.url, method: request.method, headers: request.headers })
        request.resume()
        if (redirect) response.writeHead(307, { Location: '/another-route' }).end()
        else {
          binary(response, 'gzip')
          response.end(wire)
        }
      })
    server.listen(0, '127.0.0.1')
    await once(server, 'listening')
    try {
      const port = server.address().port
      const supplied = ['--gzip', '--tls-ca', file('ca.pem')]
      const address = `https://localhost:${port}`
      const result = await invoke(address, supplied)
      assert.equal(result.code, 0, result.stderr)
      const { elapsedMs, ...answer } = JSON.parse(result.stdout)
      assert.ok(Number.isFinite(elapsedMs) && elapsedMs > 0)
      assert.deepEqual(answer, {
        outputs: [], requestBytes: Buffer.byteLength(question),
        responseBytes: wire.length, decodedResponseBytes: empty.length, contentEncoding: 'gzip',
        responseBodySha256: createHash('sha256').update(wire).digest('hex'),
      })
      assert.deepEqual(requests.map(({ path, method }) => ({ path, method })), [{ path: '/lookup', method: 'POST' }])
      assert.equal(requests[0].headers.authorization, undefined)
      assert.equal(requests[0].headers.cookie, undefined)

      const failures = [
        [address, ['--tls-ca', file('unrelated.pem')], {
          ...process.env, NODE_EXTRA_CA_CERTS: file('ca.pem'), NODE_TLS_REJECT_UNAUTHORIZED: '0',
        }],
        [`https://127.0.0.1:${port}`, supplied],
        [address, []],
        [`http://localhost:${port}`, supplied],
        [`${address}/lookup`, supplied],
        [address, ['--tls-ca', directory]],
      ]
      for (const [origin, args, env] of failures) {
        const result = await invoke(origin, args, env)
        assert.notEqual(result.code, 0, origin)
        assert.equal(result.stdout, '')
      }
      assert.equal(requests.length, 1)

      redirect = true
      const location = await invoke(address, supplied)
      assert.notEqual(location.code, 0)
      assert.match(location.stderr, /307/)
      assert.equal(location.stdout, '')
      assert.deepEqual(requests.map(({ path }) => path), ['/lookup', '/lookup'])
    } finally {
      server.closeAllConnections()
      await new Promise(resolve => server.close(resolve))
    }
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
})
