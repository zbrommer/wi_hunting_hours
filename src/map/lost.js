// ---- MP2: a part of the map that didn't load is said, and asked for again ----
// A base or property-line tile whose file can't be read is an error for MapLibre, which then keeps the coarser picture under it; it never asks again by itself. A land tile is
// drawn without the county that failed. LOST holds both (k/z/x/y of the current tiles, GEN), wiTile's answers through lostTile. The first new try comes by itself; only when
// something in sight is still missing after it the words are there (#lostbtn: a tap tries at once). Only the lost tiles are asked for again (refreshTiles: the good ones stay),
// a base or line tile after one of them could be read, so the coarser picture isn't dropped for nothing. No tries without a signal or in the background, and LOST_MAX in a row.
const LOST=new Map(),LOST_MS=[3e3,1e4,2e4,4e4,6e4],LOST_MAX=10,SLOW={ms:1e4};let LOSTT=0,LOSTN=0,LOSTB=false,LOSTS=false,SLOWOFF=()=>{};
async function lostTile(p,ac){const m=/^wi:\/\/(base|ov|own)\/(\d+)\/(\d+)\/(\d+)\?g=(\d+)/.exec(p.url),q=m&&{k:m[1],z:+m[2],x:+m[3],y:+m[4],g:+m[5]},id=m&&m.slice(1,5).join('/'),
    put=bad=>{if(!q||q.g!==GEN)return;if(bad){LOST.set(id,q);if(LOSTN){LOSTS=true;lostDraw()}lostDue()}else if(LOST.delete(id))lostDraw()};
  try{const r=await wiTile(p,ac);put(!!q&&q.k==='ov'&&[...OVBAD.values()].some(s=>s.has(id.slice(3))));return r}
  catch(e){if(!(ac&&ac.signal&&ac.signal.aborted))put(true);throw e}}
// The lost tiles the map is showing now.
function lostSeen(){for(const [i,q] of LOST)if(q.g!==GEN)LOST.delete(i);if(!LOST.size||!map||!map.style)return [];
  const b=map.getBounds(),v=[b.getWest(),b.getSouth(),b.getEast(),b.getNorth()],z=Math.floor(map.getZoom());
  return [...LOST.values()].filter(q=>{const s=map.getSource(q.k);return !!s&&q.z===Math.min(z,s.maxzoom)&&meets(tileBox(q.z,q.x,q.y),v)})}
function lostDraw(){const b=$('lostbtn'),n=lostSeen().length;if(!n){LOSTS=false;LOSTN=0}
  const t=!n||!LOSTS?'':onLine()?'Part of the map didn’t load. Tap to try again.':'Part of the map isn’t here: no signal. It loads when the signal is back.';if(b.textContent!==t)b.textContent=t;b.hidden=!t}
function lostDue(){if(!LOSTT&&!LOSTB&&LOSTN<LOST_MAX)LOSTT=setTimeout(()=>lostTry(),LOST_MS[Math.min(LOSTN,LOST_MS.length-1)])}
async function lostTry(now){clearTimeout(LOSTT);LOSTT=0;if(LOSTB)return;if(now)LOSTN=0;const s=lostSeen();if(!s.length||LOSTN>=LOST_MAX){lostDraw();return}
  if(document.hidden||!onLine()){LOSTS=true;lostDraw();return}
  LOSTB=true;LOSTN++;const g=GEN,ac=new AbortController();
  try{const t=s.find(q=>q.k!=='ov');if(t)await within(wiTile({url:`wi://${t.k}/${t.z}/${t.x}/${t.y}?g=${g}`},ac),2e4);
    if(g===GEN&&map)for(const k of new Set(s.map(q=>q.k)))map.refreshTiles(k,s.filter(q=>q.k===k).map(({z,x,y})=>({z,x,y})))}
  catch(e){ac.abort();LOSTS=true}
  LOSTB=false;lostDraw();if(lostSeen().length)lostDue()}
// A map that takes long: said until its base map is in.
const baseIn=()=>{try{return !map||map.isSourceLoaded('base')}catch(e){return true}},slowSay=t=>{const n=$('slownote');if(n.textContent!==t)n.textContent=t};
function slowDue(){SLOWOFF();if(baseIn())slowSay('');SLOWOFF=limit(()=>{if(!baseIn()&&$('lostbtn').hidden)slowSay('The map is still loading. Your signal may be weak.')},SLOW.ms)}
function lostHooks(){LOST.clear();LOSTN=0;LOSTS=false;lostDraw();slowDue();
  map.on('moveend',()=>{lostDraw();if(lostSeen().length)lostDue();slowDue()});map.on('idle',()=>{if(baseIn()){SLOWOFF();slowSay('')}})}
$('lostbtn').addEventListener('click',()=>lostTry(true));
addEventListener('online',()=>lostTry(true));document.addEventListener('visibilitychange',()=>{if(!document.hidden)lostTry(true)});
// ---- the end of what didn't load ----
