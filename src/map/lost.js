// ---- MP2: a part of the map that didn't load is said, and asked for again ----
// A base or property-line tile whose file can't be read is an error for MapLibre, which then keeps the coarser picture under it; it never asks again by itself. A land or
// property-line tile is drawn without the county that failed (part). LOST holds them all (k/z/x/y), wiTile's answers through lostTile; LOSTG: each source's newest number, as an
// older tile's answer says nothing (the land tiles get a new one alone, ovRetile). The first new try comes by itself; only when something in sight is still missing after it
// the words are there (#lostbtn: a tap tries at once). Only the lost tiles are asked for again (refreshTiles: the good ones stay), and only after a test read, as what is on the
// map goes when a tile is asked for again. A tile drawn in part (bad: the counties it lacks) is tested by itself, and asked for only when it lacks fewer than before and none
// that was there (lostBetter). Of those with nothing drawn a few are tested (LOSTR: others each time, so one bad file doesn't hold up the rest), and one that could be read is
// enough. The map's request gets the tested answer (LOSTA), so nothing is downloaded twice. None that is still on its way is asked for (LOSTF: it may be slow and moving); after
// LOST_HUNG the words are there, and a tap, the signal's return or the page's ends the old request first. A tap, the signal or the page coming back ends tests that
// are still going (LOSTX) and starts over. A test read is given up only when nothing has come in for
// LOST_QUIET (20 s; 2 min after a tap), or once the map has moved away from all the tiles being tested. No tries without a signal or in the background, and LOST_MAX in a row.
const LOST=new Map(),LOSTF=new Map(),LOSTA=new Map(),LOST_HUNG={ms:6e4},LOST_QUIET={ms:2e4,tap:12e4},LOSTG={base:-1,ov:-1,own:-1},LOST_MS=[3e3,1e4,2e4,4e4,6e4],LOST_MAX=10,SLOW={ms:1e4};let LOSTT=0,LOSTN=0,LOSTR=0,LOSTB=false,LOSTX=()=>{},LOSTW='',LOSTQ=[],LOSTS=false,SLOWOFF=()=>{};
const lostId=q=>[q.k,q.z,q.x,q.y].join('/');
const lostBetter=(q,r)=>!q.bad||(r.bad||[]).length<q.bad.length&&(r.bad||[]).every(f=>q.bad.includes(f));
async function lostTile(p,mac){const m=/^wi:\/\/(base|ov|own)\/(\d+)\/(\d+)\/(\d+)\?g=(\d+)/.exec(p.url),q=m&&{k:m[1],z:+m[2],x:+m[3],y:+m[4],g:+m[5]};if(!q)return wiTile(p,mac);
  // ac: ended by the map (mac) or by a new try (lostTry).
  const id=lostId(q),ac=new AbortController(),at={t:Date.now(),ac},ms=mac&&mac.signal,cut=()=>ac.abort(ms.reason),end=()=>{if(LOSTF.get(id)===at)LOSTF.delete(id);if(ms)ms.removeEventListener('abort',cut)},
    put=r=>{if(q.g<LOSTG[q.k])return;const o=LOST.get(id);if(!r||r.part){LOST.set(id,{...q,bad:r?r.bad||[]:null});if(LOSTN){LOSTS=true;lostDraw()}lostDue()}else if(LOST.delete(id))lostDraw();if(o&&r&&q.k==='ov'&&lostBetter(o,r))landHeal(q)};
  if(ms){if(ms.aborted)cut();else ms.addEventListener('abort',cut)}
  if(q.g>LOSTG[q.k]){LOSTG[q.k]=q.g;for(const [i,o] of LOST)if(o.k===q.k)LOST.delete(i)}
  const h=LOSTA.get(id);LOSTA.delete(id);
  if(h&&h.g===q.g&&!ac.signal.aborted){end();for(const [f,ok] of h.note)ovMark(q.g,f,[q.z,q.x,q.y].join('/'),ok);put(h.r);return h.r}
  LOSTF.set(id,at);const lo=lowOf(MAN),done=lo&&q.z<=lo.max?()=>{}:turn(q.k,ac.signal);
  try{const r=await wiTile(p,ac).finally(done);end();put(r);return r}
  catch(e){end();if(!(ms&&ms.aborted))put(null);throw e}}
// The lost tiles the map is showing now.
function lostSeen(){if(!LOST.size||!map||!map.style)return [];
  const b=map.getBounds(),v=[b.getWest(),b.getSouth(),b.getEast(),b.getNorth()],z=Math.floor(map.getZoom());
  return [...LOST.values()].filter(q=>{const s=map.getSource(q.k);return !!s&&q.z===Math.min(z,s.maxzoom)&&meets(tileBox(q.z,q.x,q.y),v)})}
function lostDraw(){const b=$('lostbtn'),n=lostSeen().length;if(!n){LOSTS=false;LOSTN=0;clearTimeout(LOSTT);LOSTT=0}
  const t=!n||!LOSTS?'':onLine()?'Part of the map didn’t load. Tap to try again.':'Part of the map isn’t here: no signal. It loads when the signal is back.';if(b.textContent!==t)b.textContent=t;b.hidden=!t}
function lostDue(){if(!LOSTT&&!LOSTB&&LOSTN<LOST_MAX)LOSTT=setTimeout(()=>lostTry(),LOST_MS[Math.min(LOSTN,LOST_MS.length-1)])}
async function lostTry(now){// now: '' by itself, 'back' the signal's or the page's return, 'tap'
  clearTimeout(LOSTT);LOSTT=0;if(LOSTB){if(now){LOSTW=now;LOSTX()}return}if(now)LOSTN=0;const all=lostSeen();if(!all.length||LOSTN>=LOST_MAX){lostDraw();return}
  if(document.hidden||!onLine()){LOSTS=true;lostDraw();return}
  const s=all.filter(q=>{const f=LOSTF.get(lostId(q));if(!f)return true;if(Date.now()-f.t<LOST_HUNG.ms)return false;if(now)f.ac.abort(new Error('hung'));else LOSTS=true;return !!now});if(!s.length){lostDraw();if(lostSeen().length)lostDue();return}
  LOSTB=true;LOSTN++;LOSTA.clear();const again=l=>{for(const k of new Set(l.map(q=>q.k)))if(map&&map.style&&map.getSource(k))map.refreshTiles(k,l.filter(q=>q.k===k&&q.g===LOSTG[k]&&LOST.has(lostId(q))&&!LOSTF.has(lostId(q))).map(({z,x,y})=>({z,x,y})))},
    test=(q,ac)=>{const note=[];return Promise.race([wiTile({url:`wi://${lostId(q)}?g=${q.g}`,note},ac),new Promise((_,no)=>ac.signal.addEventListener('abort',()=>no(new Error('ended'))))]).then(r=>{if(!lostBetter(q,r))throw new Error('part');if(q.g===LOSTG[q.k]&&LOST.has(lostId(q)))LOSTA.set(lostId(q),{g:q.g,r,note})})},
    part=s.filter(q=>q.bad),none=s.filter(q=>!q.bad),n=Math.min(4,none.length),t=Array.from({length:n},(_,i)=>none[(LOSTR+i)%none.length]),bad=new Set(),a1=new AbortController(),a2=new AbortController(),fail=()=>{LOSTS=true;lostDraw()};LOSTR+=n;LOSTQ=[...part,...t].map(lostId);LOSTX=()=>{a1.abort();a2.abort()};
  const ms=now==='tap'?LOST_QUIET.tap:LOST_QUIET.ms;
  await Promise.all([quiet(Promise.all(part.map(q=>test(q,a1).then(()=>again([q]),fail))),a1.signal,ms).catch(fail),
    n&&quiet(Promise.any(t.map(q=>test(q,a2).catch(e=>{bad.add(q);throw e}))),a2.signal,ms).then(()=>{const l=none.filter(q=>!bad.has(q));a2.abort();again(l)},fail)]);
  LOSTX();LOSTB=false;if(LOSTW){const w=LOSTW;LOSTW='';return lostTry(w)}lostDraw();if(lostSeen().length)lostDue()}
// A map that takes long: said until its base map and its land are in. A source the map doesn't have yet isn't asked about (MapLibre logs that as an error).
const mapIn=()=>{try{return !map||['base','ov'].every(k=>!map.getSource(k)||map.isSourceLoaded(k))}catch(e){return true}},slowSay=t=>{const n=$('slownote');if(n.textContent!==t)n.textContent=t};
function slowDue(){SLOWOFF();if(mapIn())slowSay('');SLOWOFF=limit(()=>{if(!mapIn()&&$('lostbtn').hidden)slowSay('The map is still loading. Your signal may be weak.')},SLOW.ms)}
function lostHooks(){LOST.clear();LOSTF.clear();LOSTA.clear();LOSTG.base=LOSTG.ov=LOSTG.own=-1;LOSTN=0;LOSTS=false;lostDraw();slowDue();
  map.on('moveend',()=>{lostDraw();const l=lostSeen();if(LOSTB&&!l.some(q=>LOSTQ.includes(lostId(q))))LOSTX();if(l.length)lostDue();slowDue()});map.on('idle',()=>{if(mapIn()){SLOWOFF();slowSay('')}})}
$('lostbtn').addEventListener('click',()=>lostTry('tap'));
addEventListener('online',()=>lostTry('back'));document.addEventListener('visibilitychange',()=>{if(!document.hidden)lostTry('back')});
// ---- the end of what didn't load ----
