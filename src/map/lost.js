// ---- MP2: a part of the map that didn't load is said, and asked for again ----
// A base or property-line tile whose file can't be read is an error for MapLibre, which then keeps the coarser picture under it; it never asks again by itself. A land or
// property-line tile is drawn without the county that failed (part). LOST holds them all (k/z/x/y), wiTile's answers through lostTile; LOSTG: each source's newest number, as an
// older tile's answer says nothing (the land tiles get a new one alone, ovRetile). The first new try comes by itself; only when something in sight is still missing after it
// the words are there (#lostbtn: a tap tries at once). Only the lost tiles are asked for again (refreshTiles: the good ones stay), and none that is still on its way (LOSTF). A
// base or line tile only after a few of them were read as a test (LOSTR: others each time, so one bad file doesn't hold up the rest) and one could be: the coarser picture isn't
// dropped for nothing. No tries without a signal or in the background, and LOST_MAX in a row.
const LOST=new Map(),LOSTF=new Map(),LOSTG={base:-1,ov:-1,own:-1},LOST_MS=[3e3,1e4,2e4,4e4,6e4],LOST_MAX=10,SLOW={ms:1e4};let LOSTT=0,LOSTN=0,LOSTR=0,LOSTB=false,LOSTS=false,SLOWOFF=()=>{};
const lostId=q=>[q.k,q.z,q.x,q.y].join('/');
async function lostTile(p,ac){const m=/^wi:\/\/(base|ov|own)\/(\d+)\/(\d+)\/(\d+)\?g=(\d+)/.exec(p.url),q=m&&{k:m[1],z:+m[2],x:+m[3],y:+m[4],g:+m[5]},id=q&&lostId(q),at={t:Date.now()},
    put=bad=>{if(!q||q.g<LOSTG[q.k])return;if(bad){LOST.set(id,q);if(LOSTN){LOSTS=true;lostDraw()}lostDue()}else if(LOST.delete(id))lostDraw()};
  if(q){if(q.g>LOSTG[q.k]){LOSTG[q.k]=q.g;for(const [i,o] of LOST)if(o.k===q.k)LOST.delete(i)}LOSTF.set(id,at)}
  const end=()=>{if(q&&LOSTF.get(id)===at)LOSTF.delete(id)};
  try{const r=await wiTile(p,ac);end();put(!!(r&&r.part));return r}
  catch(e){end();if(!(ac&&ac.signal&&ac.signal.aborted))put(true);throw e}}
// The lost tiles the map is showing now.
function lostSeen(){if(!LOST.size||!map||!map.style)return [];
  const b=map.getBounds(),v=[b.getWest(),b.getSouth(),b.getEast(),b.getNorth()],z=Math.floor(map.getZoom());
  return [...LOST.values()].filter(q=>{const s=map.getSource(q.k);return !!s&&q.z===Math.min(z,s.maxzoom)&&meets(tileBox(q.z,q.x,q.y),v)})}
function lostDraw(){const b=$('lostbtn'),n=lostSeen().length;if(!n){LOSTS=false;LOSTN=0;clearTimeout(LOSTT);LOSTT=0}
  const t=!n||!LOSTS?'':onLine()?'Part of the map didn’t load. Tap to try again.':'Part of the map isn’t here: no signal. It loads when the signal is back.';if(b.textContent!==t)b.textContent=t;b.hidden=!t}
function lostDue(){if(!LOSTT&&!LOSTB&&LOSTN<LOST_MAX)LOSTT=setTimeout(()=>lostTry(),LOST_MS[Math.min(LOSTN,LOST_MS.length-1)])}
async function lostTry(now){clearTimeout(LOSTT);LOSTT=0;if(LOSTB)return;if(now)LOSTN=0;const all=lostSeen();if(!all.length||LOSTN>=LOST_MAX){lostDraw();return}
  if(document.hidden||!onLine()){LOSTS=true;lostDraw();return}
  const s=all.filter(q=>{const f=LOSTF.get(lostId(q));return !f||Date.now()-f.t>6e4});if(!s.length){lostDue();return}
  LOSTB=true;LOSTN++;const ac=new AbortController(),bad=new Set(),again=l=>{for(const k of new Set(l.map(q=>q.k)))if(map&&map.style&&map.getSource(k))map.refreshTiles(k,l.filter(q=>q.k===k&&q.g===LOSTG[k]).map(({z,x,y})=>({z,x,y})))};
  try{again(s.filter(q=>q.k==='ov'));const l=s.filter(q=>q.k!=='ov'),n=Math.min(4,l.length),t=Array.from({length:n},(_,i)=>l[(LOSTR+i)%l.length]);LOSTR+=n;
    if(n){await within(Promise.any(t.map(q=>wiTile({url:`wi://${lostId(q)}?g=${q.g}`},ac).then(r=>{if(r&&r.part)throw new Error('part')}).catch(e=>{bad.add(q);throw e}))),2e4);again(l.filter(q=>!bad.has(q)))}}
  catch(e){LOSTS=true}
  ac.abort();LOSTB=false;lostDraw();if(lostSeen().length)lostDue()}
// A map that takes long: said until its base map is in.
const baseIn=()=>{try{return !map||map.isSourceLoaded('base')}catch(e){return true}},slowSay=t=>{const n=$('slownote');if(n.textContent!==t)n.textContent=t};
function slowDue(){SLOWOFF();if(baseIn())slowSay('');SLOWOFF=limit(()=>{if(!baseIn()&&$('lostbtn').hidden)slowSay('The map is still loading. Your signal may be weak.')},SLOW.ms)}
function lostHooks(){LOST.clear();LOSTF.clear();LOSTG.base=LOSTG.ov=LOSTG.own=-1;LOSTN=0;LOSTS=false;lostDraw();slowDue();
  map.on('moveend',()=>{lostDraw();if(lostSeen().length)lostDue();slowDue()});map.on('idle',()=>{if(baseIn()){SLOWOFF();slowSay('')}})}
$('lostbtn').addEventListener('click',()=>lostTry(true));
addEventListener('online',()=>lostTry(true));document.addEventListener('visibilitychange',()=>{if(!document.hidden)lostTry(true)});
// ---- the end of what didn't load ----
