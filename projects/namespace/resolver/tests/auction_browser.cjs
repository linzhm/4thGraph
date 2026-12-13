// Pass the local Namespace URL, the role demo root, or no URL for the project file.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright')

async function run() {
  const base = process.argv[2]
  if (base) assert.match(base, /^http:\/\/127\.0\.0\.1:\d+\/(apps\/namespace\/)?$/)
  const app = base?.endsWith('/apps/namespace/')
  const receipt = JSON.parse(fs.readFileSync('docs/measurements/direct-fixed-zone-replay-2026-12-08.json')).settlement
  const browser = await chromium.launch()
  fs.mkdirSync('target', {recursive:true})
  try {
    for (const width of [1440,390]) {
      const page = await browser.newPage({viewport:{width,height:900}})
      page.setDefaultTimeout(3500)
      const errors = []
      page.on('pageerror', e => errors.push(e.message))
      const entry = base || pathToFileURL('fourthgraph/namespace/auction.html').href
      const allowed = new Set([entry])
      if (base && !app) {
        allowed.add(base+'api/state')
        allowed.add(base+'auction.html')
      }
      await page.route('**/*', route => {
        const url = route.request().url()
        if (route.request().method() === 'GET' && allowed.has(url)) return route.continue()
        errors.push(url)
        return route.abort()
      })
      await page.goto(entry)
      if (base && !app) await page.getByText('拍卖回放',{exact:true}).click()
      const read = selector => page.locator(selector).innerText()
      const capture = async step => {
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
        await page.screenshot({path:'target/auction-'+width+'-'+step+'.png',fullPage:true})
      }
      const data = JSON.parse(await page.locator('#receipt').textContent())
      for (const field of ['lease','record','receipts']) assert.deepEqual(data[field],receipt[field])
      await page.fill('#name','other.yes')
      await page.press('#name','Enter')
      assert(await page.isHidden('#result'))
      await page.click('#manage')
      assert(await page.isHidden('#managed'))
      await page.fill('#name','mo.yes')
      await page.click('#search button')
      assert(await page.isVisible('#managed'))
      await page.click('#auction')
      assert.match(await read('#prices'),/67,200[\s\S]*71,400/)
      for (const value of ['71399','71401']) {
        await page.fill('#quote',value)
        assert(await page.isDisabled('#bid'))
      }
      await page.fill('#quote','71400')
      assert.match(await read('#preview'),/180,000[\s\S]*251,400/)
      await capture('open')
      await page.click('#bid')
      assert.match(await read('#prices'),/75,863/)
      assert.match(await read('#body'),/乙成为领先者/)
      await page.click('#a')
      assert.match(await read('#body'),/67,200[\s\S]*3,804[\s\S]*71,004/)
      await capture('bid')
      await page.click('#b')
      await page.click('#finish')
      assert.match(await read('#body'),/乙取得名称使用权/)
      assert.match(await read('#gate'),/www.mo[\s\S]*192\.0\.2\.45/)
      await capture('lease')
      await page.click('#manage')
      assert(await page.isHidden('#replay'))
      assert.equal(await read('#owner'),receipt.lease.owner_hash)
      assert.equal(await read('#root'),receipt.lease.zone_root)
      const {txid,vout} = receipt.lease.lease_outpoint
      assert.equal(await read('#outpoint'),txid+':'+vout)
      assert((await read('#zone')).includes(receipt.record.value))
      assert((await read('#term')).includes('H'+receipt.lease.expiry_height))
      await capture('manage')
      await page.click('#settlement')
      assert(await page.isHidden('#managed'))
      assert.match(await read('#phase'),/SETTLE/)
      await page.click('summary')
      assert.match(await read('#proof'),new RegExp(receipt.lease.lease_outpoint.txid))
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      assert.deepEqual(errors,[])
      await page.close()
      console.log('PASS',width)
    }
  } finally {
    await browser.close()
  }
}
run().catch(error => {console.error(error); process.exitCode=1})
