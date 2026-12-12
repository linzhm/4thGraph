import {main,t,shell,row,fees,request,error,refresh,seats,felt,sat,short} from './common.js'
let entry, result='', busy=false, phase='', count=6, bb=5
// Display-only stakes. The live path uses the checked Poker receipt.
const smallBlind=1000, bigBlind=2000, examplePot=6*bigBlind
const missing = () => t('未接入','Unavailable')
function funds(amount) {
  return row(t('钱包划拨','Wallet transfer'),missing())+row(t('买入金额','Buy-in'),sat(amount))+
    fees()+row(t('交易引用','Transaction ID'),missing())
}
function status() {
  if(result==='failed') return error()
  if(result==='changed') return `<p role="alert">${t('桌号、座位或金额已变，请回大厅核对。','Table, seat or stakes changed. Check the lobby.')}</p>`
  if(result==='missing') return `<p role="alert">${t('本机已找不到原桌资料，请回大厅核对。','The original entry is no longer available. Check the lobby.')}</p>`
  if(busy) return '<p role="status">'+t('正在核对入座状态…','Checking seat status…')+'</p>'
  if(entry?.status!=='awaiting_authenticated_peers')
    return '<p>'+t('暂无入局资料，请先在大厅加入。','No entry yet. Join from the lobby first.')+'</p>'
  return `<h2>${t('入座进度','Seat status')}</h2>
    <ol><li>✓　${t('已报名','Registered')}</li>
    <li>◌　${t('等待对手','Waiting for opponent')}</li>
    <li>○　${t('未入座','Not seated')}</li></ol>`
}
function details() {
  if(busy || !entry || (result && result!=='pending')) return ''
  return `
    ${result==='pending'?`<p role="status">${t('本机桌号和座位一致，无需重新报名。暂时无法更新对手的连接信息。','Same table and seat. No need to sign up again. Contact updates unavailable.')}</p>`:''}
    <details><summary>${t('资金与买入','Funds & buy-in')}</summary>${funds(entry.buy_in_per_seat)}</details>`
}
function preview() {
  const titles={
    funds:t('划拨与买入','Transfer & buy-in'),turn:t('轮到你行动','Your turn'),
    lost:t('P2 掉线 · 等待重连','P2 offline · Waiting to reconnect'),
    return:t('P2 已重新连接','P2 reconnected'),end:t('本手结束 · 结算回执','Hand complete · Receipt')
  }
  const action=(to,name)=>`<button data-next="${to}">${name}</button>`
  return `<h2>${titles[phase]}</h2>
    ${phase==='funds'?`<div class="buttons">${[5,10,20].map(n=>`<button data-bb="${n}" aria-pressed="${bb===n}">${n} BB</button>`).join('')}</div>
      ${funds(bb*bigBlind)}<button class="primary" data-next="turn">${t('查看行动','See actions')} →</button>`:
      phase==='end'?`${row(t('牌型','Hand'),t('一对 K','Pair of kings'))}${row(t('示例底池','Example pot'),sat(examplePot))}
      ${row(t('结算交易','Settlement transaction'),missing())}${fees()}
      <button class="primary" data-next="funds">${t('再看一次','Replay guide')}</button>`:
      phase==='lost'?action('return',t('重连示例','Reconnect example')):
      `<p>${t('跟注 ','Call ')+sat(bigBlind)}</p>
      ${action('lost',t('掉线示例','Disconnect example'))}
      <div class="actions buttons">${action('end',t('弃牌','Fold'))}${action('end',t('跟注','Call'))}${action('end',t('下注','Bet'))}${action('end',t('全下','All-in'))}</div>`}
    `
}
function checkLabel() {
  if(busy) return t('正在核对…','Checking…')
  return entry?t('复核入座状态','Recheck seat status'):refresh()
}
function render() {
  document.title=t('牌桌','Poker')
  const n=phase?count:entry?.seat_count
  main.innerHTML=`<div class="title"><a href="../poker-lobby/">‹ ${t('大厅','Lobby')}</a>
    <h1>${n?seats(n):document.title}</h1>
    <span></span></div>
    ${phase?`<nav><button id="exit">× ${t('退出教学','Exit guide')}</button>${[2,6].map(v=>`<button data-count="${v}" aria-pressed="${v===count}">${seats(v)}</button>`).join('')}</nav>`:''}
    <div class="game columns"><article>
    ${phase?'<small>'+sat(smallBlind).replace(' sat','')+' / '+sat(bigBlind)+'</small>':entry?.table?'#'+short(entry.table)+' · '+sat(entry.small_blind).replace(' sat','')+' / '+sat(entry.big_blind):''}
    ${n?felt(n,phase,false,examplePot):''}</article>
    <section>${phase?preview():status()+`<button class="primary" id="check" ${busy?'disabled':''}>↻　${checkLabel()}</button>${details()}
    <button id="preview">${t('玩法教学','How to play')} →</button>`}</section></div>`
  main.querySelectorAll('button').forEach(b=>b.onclick=()=>{
    if(b.id==='check'||b.id==='exit'){phase=''; check(b.id==='check');return}
    if(b.id==='preview') phase='funds'
    if(b.dataset.count) count=+b.dataset.count
    if(b.dataset.bb) bb=+b.dataset.bb
    if(b.dataset.next) phase=b.dataset.next
    render()
  })
}
// Pin only the public receipt in this page. The host rechecks the private
// candidate in Poker. A browser coming online says nothing about peer identity.
const fields=['table','self_seat','seat_count','small_blind','big_blind','buy_in_per_seat']
async function check(manual=false) {
  if(busy||phase) return
  busy=true; result=''; render()
  try {
    const current=await request('entry-status')
    if(current.status==='entry_absent') {
      if(entry) result='missing'
    } else if(current.status!=='awaiting_authenticated_peers' ||
              current.seated!==false || current.funding_authorized!==false) {
      result='failed'
    } else if(entry && fields.some(key=>entry[key]!==current[key])) {
      result='changed'
    } else {
      if(manual && entry) result='pending'
      entry=current
    }
  } catch {result='failed'}
  busy=false;render()
  if(manual && !phase) main.querySelector('#check').focus({preventScroll:true})
}
shell(render)
window.addEventListener('online',()=>check())
document.addEventListener('visibilitychange',()=>{if(!document.hidden) check()})
check()
