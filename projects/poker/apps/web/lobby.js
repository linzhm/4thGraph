import {main,t,shell,row,fees,request,error,refresh,seats,felt,sat,short} from './common.js'
let collapse=false, catalog, selected, filter=0, failed=false, busy=false
function detail(table) {
  const r=table.rules
  return `<section><h2>${t('牌桌详情','Table details')} · #${short(table.table)}</h2>
    ${felt(table.seats,'',true)}
    ${row(t('规则','Game'),t('德州扑克','Texas Hold’em'))}
    ${row(t('空位','Open seats'),table.seats-table.registered)}
    ${row(t('每席买入','Buy-in per seat'),sat(r.buy_in_per_seat))}
    <details><summary>${t('费用与版本','Fees & version')}</summary>${fees()}${row('Poker','v'+String(catalog.version).replace(/[^0-9.]/g,'')+' · '+short(catalog.build))}</details>
    ${table.matched?`<button class="primary" id="join">${t('加入牌桌','Join table')} →</button>`:
    `<p>${t('等待完成组局。','Waiting for a confirmed match.')}</p>${table.owned?`<button id="close">${t('关闭此桌','Close table')}</button>`:''}`}
    </section>`
}
function render() {
  document.title=t('牌桌大厅','Poker Lobby')
  const tables = (catalog?.tables||[]).filter(x=>!filter||x.seats===filter)
  const current=collapse?null:tables.find(x=>x.table===selected)||tables[0]
  main.innerHTML=`<div class="title"><h1>${document.title}</h1><small>● ${t('本地演示','Local demo')}</small></div>
    ${failed?error():''}<div class="columns"><article>
    <nav>${[0,2,6].map(n=>`<button data-filter="${n}" aria-pressed="${filter===n}">${n?seats(n):t('全部','All')}</button>`).join('')}</nav>
    ${tables.map((x,i)=>`<div class="listing ${x===current?'selected':''}">
      <button class="table" data-table="${i}" aria-expanded="${x===current}"><em>${['♠','♥','♣','♦'][i]}</em>
      <span>${seats(x.seats)} · ${x.registered}/${x.seats}<br><small>${sat(x.rules.small_blind).replace(' sat','')} / ${sat(x.rules.big_blind)}</small></span>
      <label>${x.matched?t('已报名','Registered'):t('等候中','Waiting')}</label> ${x===current?'−':'+'}</button>
      ${x===current?detail(x):''}</div>`).join('')||`<p>${busy?t('读取中…','Loading…'):t('暂无牌桌','No tables here')}</p>`}
    ${catalog?.can_publish?`<details><summary>＋ ${t('创建本地牌桌','Create local table')}</summary>
      <div class="buttons">${[2,6].map(n=>`<button data-publish="${n}">${seats(n)}</button>`).join('')}</div></details>`:''}
    <button id="reload">${refresh()}</button> <a href="../poker/">Poker →</a>
    </article></div>`
  main.querySelectorAll('button').forEach(b=>b.disabled=busy)
  main.querySelectorAll('[data-filter]').forEach(b=>b.onclick=()=>{filter=+b.dataset.filter;collapse=false;render()})
  main.querySelectorAll('[data-table]').forEach(b=>b.onclick=()=>{selected=tables[b.dataset.table].table;collapse=current?.table===selected;render()})
  main.querySelectorAll('[data-publish]').forEach(b=>b.onclick=()=>load('publish',{seats:+b.dataset.publish}))
  main.querySelector('#reload').onclick=()=>load()
  if(main.querySelector('#join')) main.querySelector('#join').onclick=()=>load('join')
  if(main.querySelector('#close')) main.querySelector('#close').onclick=()=>load('close',{table:current.table})
}
async function load(op,data) {
  busy=true; failed=false; render()
  try {
    if(op) {
      const result=await request(op,data)
      if(op==='join') { location.assign('../poker/'); return }
      if(op==='publish') {collapse=false;filter=data.seats; selected=result.table}
    }
    catalog=await request('catalog')
  } catch {failed=true; catalog=null}
  busy=false; render()
}
shell(render)
load()
