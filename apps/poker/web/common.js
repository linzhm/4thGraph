let chinese = navigator.language.startsWith('zh')
try {
  const saved = localStorage.getItem('poker.language')
  if (saved) chinese = saved === 'zh'
} catch {}
export const t = (zh,en) => chinese ? zh : en
export const main = document.querySelector('main')
export const sat = n => Number.isSafeInteger(n) ? n.toLocaleString('en-US') + ' sat' : t('未接入','Unavailable')
export const row = (label,value) => `<div class="row"><span>${label}</span><strong>${value}</strong></div>`
export const fees = () => row(t('大厅服务费','Lobby service fee'),sat()) +
  row(t('预估矿工费','Estimated miner fee'),sat()) + row(t('大厅底池抽水','Lobby pot rake'),'0%')
const mark = '<svg viewBox="0 0 36 36" aria-hidden="true"><path fill="currentColor" d="M18 1C13 9 2 13 2 21a8 8 0 0 0 14 5q0 5-6 8h16q-6-3-6-8a8 8 0 0 0 14-5C34 13 23 9 18 1"/><path fill="#081219" d="m18 12 4 6-4 6-4-6z"/></svg>'
export function shell(render) {
  document.documentElement.lang = t('zh-CN','en')
  document.querySelector('header').innerHTML = `<b>${mark} MOSAIC Poker</b>
    <button id="lang" aria-label="${t('切换语言','Switch language')}"><span lang="zh">中文</span> / <span lang="en">English</span></button>`
  document.querySelector('#lang').onclick = () => {
    chinese = !chinese
    try { localStorage.setItem('poker.language',t('zh','en')) } catch {}
    shell(render)
    render()
  }
}
export async function request(op,data={}) {
  const response = await fetch('./'+op,{method:'POST',headers:{
    'Content-Type':'application/json','X-App-Request':'1'},body:JSON.stringify(data)})
  if (!response.ok) throw Error()
  return response.json()
}
export const error = () => `<div role="alert">${t('请求失败。请确认本地应用仍在运行。','Request failed. Check that the local app is running.')}</div>`
export const refresh = () => t('重新检查','Check again')
export const seats = n => t(n+' 人桌',n+' seats')
export const short = id => String(id).replace(/[^a-z0-9-]/gi,'').slice(-8)
export function felt(n,phase='',mini=false,pot=0) {
  const hand = ['turn','lost','return','end'].includes(phase)
  const cards = values => values.map(v=>`<i class="${/[♥♦]/.test(v)?'red':''}">${v}</i>`).join('')
  return `<div class="felt ${mini?'mini':''} n${n}" role="group" aria-label="${seats(n)}">
  <svg class="rail" width="100%" height="100%" aria-hidden="true">
    <defs>
      <linearGradient id="edge" x2="0" y2="1"><stop stop-color="#415061"/><stop offset=".32" stop-color="#121e29"/><stop offset=".74" stop-color="#263544"/><stop offset="1" stop-color="#101821"/></linearGradient>
      <radialGradient id="cloth"><stop stop-color="#0c624d"/><stop offset=".83" stop-color="#064333"/><stop offset="1" stop-color="#01251e"/></radialGradient>
      <filter id="grain"><feTurbulence baseFrequency=".75" numOctaves="3"/></filter>
    </defs>
    <rect x="1%" y="1%" width="98%" height="98%" rx="47%" ry="47%" fill="url(#edge)" stroke="#54606d"/>
    <rect x="4%" y="5%" width="92%" height="90%" rx="44%" ry="44%" fill="url(#cloth)" stroke="#08131a" stroke-width="5"/>
    <rect x="5%" y="6%" width="90%" height="88%" rx="43%" ry="43%" fill="none" stroke="#318866"/>
    <rect x="8%" y="9%" width="84%" height="82%" rx="40%" ry="40%" fill="none" stroke="#53a38a" opacity=".38"/>
    <rect width="100%" height="100%" filter="url(#grain)" opacity=".05"/>
  </svg>
  <div class="center">${mark}${mini?'':`<div class="cards">${cards(hand?['K♠','Q♥','J♦','8♣','4♠']:Array(5).fill(''))}</div>
    ${t('底池','Pot')} · ${hand?sat(pot):'—'}`}</div>
  ${Array.from({length:n},(_,i)=>`<div class="seat s${i} ${i===1&&phase==='lost'?'lost':''}">
    <svg viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="11" r="6"/><path d="M5 28a11 10 0 0 1 22 0Z"/></svg>
    ${mini?'':`<span>${!i?t('我','You'):i===1&&phase==='lost'?t('掉线','Offline'):phase?'P'+(i+1):t('待认证','Pending')}</span>`}</div>`).join('')}
  ${hand?'<div class="hole cards">'+cards(['A♠','K♥'])+'</div>':''}</div>`
}
