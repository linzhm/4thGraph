const {chromium} = require('playwright');
const {createHash} = require('node:crypto');
const {spawn, execFileSync} = require('node:child_process');
const {createInterface} = require('node:readline');
const assert = require('node:assert/strict');

async function smoke() {
  const server = spawn('./run.sh', [], {cwd: __dirname, stdio:['ignore','pipe','inherit']});
  let browser;
  try {
    const lines = createInterface({input: server.stdout});
    const {value} = await lines[Symbol.asyncIterator]().next();
    const {origin, hostname} = new URL(value);
    assert.equal(hostname, '127.0.0.1');
    browser = await chromium.launch({headless:true});
    const page = await browser.newPage();
    page.setDefaultTimeout(8000);
    await page.route('**/*', route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    await page.goto(origin + '/');
    await page.locator('a.tile[href="/apps/namespace/"]').click();
    const response = page.waitForResponse(origin + '/apps/namespace/resolve');
    await page.getByRole('button', {name:'查询'}).click();
    const answer = await (await response).json();
    assert.equal(answer.name, 'api.pay.mo');
    assert.equal(answer.kind, 'A');
    assert.equal(answer.value, '192.0.2.56');
    assert.equal(answer.expected_peer, null);
    assert.equal(answer.connection, 'unavailable');
    await page.locator('output').filter({hasText:'192.0.2.56 · H100'}).waitFor();
    assert.equal(answer.resolution, 'verified');
    assert.equal(answer.peer_authentication, 'unverified');
    await page.getByText('已解析 · 对端未认证，尚未连接').waitFor();
    const {sha256, request_utf8} = answer.address_evidence;
    assert.equal(createHash('sha256').update(request_utf8).digest('hex'), sha256);
    await page.locator('summary').click();
    assert.equal(await page.locator('code').innerText(), sha256);

    // Validate the consumer's local inputs before replaying the referenced bytes.
    const [parent, child] = require('./heads.json');
    const request = JSON.parse(request_utf8);
    assert.equal(request.command, 'verify_leased_zone');
    assert.equal(request.name, 'api.pay.mo');
    assert.equal(request.kind, 'A');
    assert.deepEqual(request.parent, parent);
    assert.deepEqual(request.child, child);
    const verified = JSON.parse(execFileSync('cargo',
      ['run', '--locked', '--offline', '--quiet', '--bin', 'namespace-reference'],
      {cwd: __dirname + '/../..', input: request_utf8}));
    assert.equal(verified.status, 'record');
    assert.deepEqual(verified.authority, child);
    assert.equal(verified.value, answer.value);
    assert.equal(answer.zone_root, child.zone_root);
    assert.equal(answer.height, child.height);
    console.log(answer.name, verified.value, answer.peer_authentication, sha256);
  } finally {
    server.kill();
    await browser?.close();
  }
}
smoke().catch(error => { console.error(error); process.exitCode = 1; });
