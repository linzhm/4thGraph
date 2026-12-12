import {main,t,shell,row,fees,request,error,refresh,seats,felt,sat,short} from './common.js'
let entry, failed=false, busy=false, phase='', count=6, bb=100
// Display-only stakes. The live path uses the checked Poker receipt.
const smallBlind=50000, bigBlind=100000, examplePot=6*bigBlind
const missing = () => t('未接入','Unavailable')
function funds(amount) {
  return row(t('钱包划拨','Wallet transfer'),missing())+row(t('买入金额','Buy-in'),sat(amount))+
    fees()+row(t('交易引用','Transaction ID'),missing())
}
function status() {
  if(failed) return error()
  if(busy) return '<p>'+t('正在读取本地状态…','Checking local status…')+'</p>'
  if(entry?.status!=='awaiting_authenticated_peers')
    return '<p>'+t('暂无入局资料，请先在大厅加入。','No entry yet. Join from the lobby first.')+'</p>'
  return `<h2>${t('入座进度','Seat status')}</h2>
    <ol><li>✓　${t('已报名','Registered')}</li>
    <li>◌　${t('未连接 · 等待对手身份认证','Offline · Awaiting peer authentication')}</li>
    <li>○　${t('未入座','Not seated')}</li></ol>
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
    ${phase==='funds'?`<div class="buttons">${[50,100,150].map(n=>`<button data-bb="${n}" aria-pressed="${bb===n}">${n} BB</button>`).join('')}</div>
      ${funds(bb*bigBlind)}<button class="primary" data-next="turn">${t('预览行动','Preview actions')} →</button>`:
      phase==='end'?`${row(t('牌型','Hand'),t('一对 K','Pair of kings'))}${row(t('示例底池','Example pot'),sat(examplePot))}
      ${row(t('结算交易','Settlement transaction'),missing())}${fees()}
      <button class="primary" data-next="funds">${t('再次预览','Replay preview')}</button>`:
      phase==='lost'?action('return',t('预览重连','Preview reconnect')):
      `<p>${t('跟注 ','Call ')+sat(bigBlind)+t(' · 无真实下注',' · No real bets')}</p>
      ${action('lost',t('预览掉线','Preview disconnect'))}
      <div class="actions buttons">${action('end',t('弃牌','Fold'))}${action('end',t('跟注','Call'))}${action('end',t('下注','Bet'))}${action('end',t('全下','All-in'))}</div>`}
    `
}
function render() {
  document.title=t('牌桌','Poker')
  const n=phase?count:entry?.seat_count
  main.innerHTML=`<div class="title"><a href="../poker-lobby/">‹ ${t('大厅','Lobby')}</a>
    <h1>${n?seats(n):document.title}</h1>
    <small>${phase?t('开发预览 · 测试 sat','UI preview · Test sat'):t('本地演示','Local demo')}</small></div>
    ${phase?`<nav><button id="exit">× ${t('退出预览','Exit preview')}</button>${[2,6].map(v=>`<button data-count="${v}" aria-pressed="${v===count}">${seats(v)}</button>`).join('')}</nav>`:''}
    <div class="game columns"><article>
    ${phase?'<small>'+sat(smallBlind).replace(' sat','')+' / '+sat(bigBlind)+'</small>':entry?.table?'#'+short(entry.table)+' · '+sat(entry.small_blind).replace(' sat','')+' / '+sat(entry.big_blind):''}
    ${n?felt(n,phase,false,examplePot):''}</article>
    <section>${phase?preview():status()+`<button class="primary" id="check" ${busy?'disabled':''}>↻　${refresh()}</button>
    <button id="preview">${t('开发预览','UI preview')} →</button>`}</section></div>`
  main.querySelectorAll('button').forEach(b=>b.onclick=()=>{
    if(b.id==='check'||b.id==='exit'){phase=''; check();return}
    if(b.id==='preview') phase='funds'
    if(b.dataset.count) count=+b.dataset.count
    if(b.dataset.bb) bb=+b.dataset.bb
    if(b.dataset.next) phase=b.dataset.next
    render()
  })
}
async function check() {
  if(busy||phase) return
  busy=true; failed=false; render()
  try {entry=await request('entry-status')}
  catch {entry=null;failed=true}
  busy=false;render()
}
shell(render)
window.addEventListener('online',check)
document.addEventListener('visibilitychange',()=>{if(!document.hidden) check()})
check()
