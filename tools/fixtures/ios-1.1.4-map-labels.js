const PZ=10,TAXZ=15,OWNZ=13;
const apiOn=c=>!!c&&c.api===1;
const tileBox=(z,x,y)=>{const n=2**z,lon=v=>v/n*360-180,lat=v=>Math.atan(Math.sinh(Math.PI*(1-2*v/n)))*180/Math.PI;return [lon(x),lat(y+1),lon(x+1),lat(y)]};
const meets=(a,b)=>a[0]<=b[2]&&b[0]<=a[2]&&a[1]<=b[3]&&b[1]<=a[3];
let TRB=null;
const inRing=(x,y,P)=>{let c=false;for(let i=0,j=P.length-1;i<P.length;j=i++){const [xi,yi]=P[i],[xj,yj]=P[j];if((yi>y)!==(yj>y)&&x<(xj-xi)*(y-yi)/(yj-yi)+xi)c=!c}return c};
function tribalAt(lat,lng){if(!TRB)TRB=TRIBAL.map(([n,k,rings])=>{const R=rings.map(a=>{let x=a[0],y=a[1];const p=[[x/1e5,y/1e5]];
    for(let i=2;i<a.length;i+=2){x+=a[i];y+=a[i+1];p.push([x/1e5,y/1e5])}return p}),P=R.flat(),
    O=R.filter((Q,i)=>[0,1,2].filter(t=>{const q=Q[Math.floor(t*(Q.length-1)/3)];return R.some((S,j)=>j!==i&&inRing(q[0],q[1],S))}).length<2);
    return [n,k,R,[Math.min(...P.map(q=>q[0])),Math.max(...P.map(q=>q[0])),Math.min(...P.map(q=>q[1])),Math.max(...P.map(q=>q[1]))],O]});
  let hit=null,rk=0;
  for(const [n,k,R,b,O] of TRB){if(lng<b[0]||lng>b[1]||lat<b[2]||lat>b[3])continue;let c=false;
    for(const P of R)if(inRing(lng,lat,P))c=!c;
    const r=c?(k==='r'?4:3):O.some(P=>inRing(lng,lat,P))?(k==='r'?2:1):0;if(r>rk){rk=r;hit=c?{n,k}:{n,k,h:true}}}
  return hit}
const NAMES=new Map(),NAMEP=new Map();let COUNTY='',ASOF={};
// NA7bc: names files are off for good (owner names only from the names API; no manifest lists a names file any more).
// NAMES stays empty; its file code is dead until NA7d deletes it.
const NAMES_FILES=false;
const fipsOf=pid=>{const m=/^(\d{3})/.exec(String(pid||''));return m?m[1]:''};
// An ID whose three-digit start isn't a Wisconsin county FIPS code (TL2, QA M1: Menominee's "999" forest parcel) is 'nocode':
// not a tax parcel number, so no owner, no removal link, never looked up; inside tribal land it's tribal land.
const WI_FIPS=new Set([...Array(71)].map((_,i)=>String(2*i+1).padStart(3,'0')).concat('078'));
const noFips=pid=>{const id=String(pid||'').trim();return /^\d{3}/.test(id)&&!WI_FIPS.has(id.slice(0,3))};
// ---- Owner names from the names lookup (/api/names/v1/, cards NA5 / NA5b; the only names path since NA7bc) ----
// Switch: on only when the manifest has names_api {v: 1, run} or, for QA (NA6), this tab was opened with ?names=api
// (kept for the tab in sessionStorage wiNamesApi; ?names=file clears that flag, the manifest still decides). A county is looked up
// only while its manifest entry has api: 1 (apiOn: the field the kill switch, the S3 scrub and every restore clear), so
// names off = no lookups at all.
// Lookups: a tapped parcel (p/{z13 x}/{z13 y}/{STATEID}, the ID percent-encoded; placeholder IDs like 053DEEDED ROW / 053WATER,
// FIPS + letters, are never sent: SecOps S42) and owner labels (l/{z}/{x}/{y}, z14-16, the names of the top label points
// of a tile in view). Answers live in memory only (NAPI.t, pid -> {n, at}), for at most NAPI_TTL (1 h), all dropped when
// the page comes back after more than NAPI_HIDDEN (10 min) hidden. Any answer with off: true (names off, control missing,
// or the live run more than 8 days old) drops every answer, clears the labels and deletes every saved map area (napiOff).
// A parcel the server answers null for (no name, redacted, removed, decoy) reads "Private" like every other; a failed
// lookup reads the same NAPI_DOWN text for every parcel (never "Private"). Names reach the page only through ownerOf (esc)
// and the label layer's text, one parcel at a time; there is no owner-name search.
// Saved map areas (NA5b, design section 5): an n x n block of z13 tiles on the fixed grid (n 4, then 3 / 2 if too many
// properties) with every owner name in it, in IndexedDB store sections. Used only within SECTION_DAYS (14) of its last
// successful refresh, and while online only once refreshed to the current run (the manifest's names_api.run, else a
// refresh this open). Deleted at open when expired, when the API path or a county's names are off, on a refused token
// (410) or an over-cap refresh (413), with its county's saved map, and on any off answer.
const NAPI_TTL=36e5,NAPI_HIDDEN=6e5,NAPI_RECHECK=18e5,NAPI_WAIT=8e3,SECTION_DAYS=14,LBL_TILES=16,LBL_MAX=2;
const NAPI_DOWN={busy:'Owner name unavailable right now',net:'Owner names need a connection',mine:'Tap the parcel on the map to look up its owner name'};
const NAPI_FLAG=(()=>{try{const q=new URLSearchParams(location.search).get('names');if(q==='api')sessionStorage.setItem('wiNamesApi','1');
  else if(q==='file')sessionStorage.removeItem('wiNamesApi');return sessionStorage.getItem('wiNamesApi')==='1'}catch(e){return false}})();
const NAPI={gps:null,mine:false,on:false,off:false,bad:false,fresh:false,checkedAt:0,run:'',fips:new Set(),box:[],t:new Map(),l:new Map(),ok:new Set(),down:'',downAt:0,busyAt:0,lw:false,lq:[],lf:0,tp:0,db:null,bt:0,ui:()=>{},lp:false,lpAt:0,note:()=>{}};
const SECS=[];
// A saved area's row names the town nearest its middle (shared.js nearest() takes degrees west, positive; QA NA6 B2).
const secTown=(la,lo)=>PLACES[nearest(la,-lo)][0];
const napiRoot=()=>new URL('../../api/names/v1/',DATA).href;
// The Lambda's parcel ID shape (contract.go reParcel); placeholders (FIPS + letters only, or no county code: TL2) are never looked up.
const napiAsk=pid=>typeof pid==='string'&&!noFips(pid)&&NAPI.fips.has(fipsOf(pid))&&pid.length<=43&&/^\d{3}[0-9A-Za-z .\-\/]{1,40}$/.test(pid)&&!/^\d{3}\s*[A-Z][A-Z .&\/'\u2019-]*$/i.test(pid);
const okNames=v=>Array.isArray(v)&&v.length>=1&&v.length<=2&&v.every(x=>typeof x==='string'&&x.length>0&&x.length<=200)?v.slice():null;
// z13 tile math, the Lambda's inTile (west / north edges in, east / south out).
const tLon=(x,z)=>x/2**z*360-180,tLat=(y,z)=>Math.atan(Math.sinh(Math.PI*(1-2*y/2**z)))*180/Math.PI;
function tileXY(lon,lat,z){const n=2**z,x=Math.min(n-1,Math.max(0,Math.floor((lon+180)/360*n))),
    y=Math.min(n-1,Math.max(0,Math.floor((1-Math.asinh(Math.tan(lat*Math.PI/180))/Math.PI)/2*n)));
  for(const dx of [0,-1,1])for(const dy of [0,-1,1])if(lon>=tLon(x+dx,z)&&lon<tLon(x+dx+1,z)&&lat<=tLat(y+dy,z)&&lat>tLat(y+dy+1,z))return [x+dx,y+dy];
  return [x,y]}
// Called by start() with this open's manifest, before anything is drawn.
async function napiSetup(m,db){const cs=(m&&m.counties)||[];
  NAPI.on=NAPI_FLAG||!!(m&&m.names_api&&m.names_api.v===1);NAPI.off=NAPI.off&&!(m&&m.fresh);NAPI.fresh=!!(m&&m.fresh);NAPI.checkedAt=NAPI.fresh?Date.now():0;NAPI.db=db||null;
  NAPI.run=NAPI.on&&m&&m.names_api&&typeof m.names_api.run==='string'?m.names_api.run:'';
  NAPI.fips=new Set(NAPI.on?cs.filter(apiOn).map(c=>c.fips):[]);NAPI.box=cs.filter(c=>NAPI.fips.has(c.fips)&&c.bbox).map(c=>c.bbox);
  NAPI.t.clear();NAPI.l.clear();NAPI.ok.clear();NAPI.down='';NAPI.busyAt=0;lblPaused(false,1);await secSweep()}
// A 429 / 5xx pauses label lookups for a minute (napiBusy; NAPI.lw makes napiAge ask the view again after it); a tap
// (quiet) decides that itself, after its one retry.
const napiBusy=()=>{NAPI.busyAt=Date.now();NAPI.lw=true};
// A label tile refused with 429 (e.g. this network's daily label limit): one quiet line (#lblnote, NAPI.note) instead of
// labels silently missing (QA 2026-12-05, NA-lbl). A label answer clears it only a full minute after the last 429 (mixed
// 200 / 429 under throttling would flap and re-announce); names going off / the API path ending clears it at once (force).
const LBL_PAUSED='Owner labels paused: tap a property to see its owner.';
const lblPaused=(on,force)=>{const now=Date.now();if(on)NAPI.lpAt=now;else if(!force&&now-NAPI.lpAt<6e4)return;
  if(NAPI.lp!==on){NAPI.lp=on;NAPI.note(on)}};
// The phone says it has no connection (navigator.onLine false).
const napiOffline=()=>typeof navigator!=='undefined'&&navigator.onLine===false;
// Cross-origin lookups (the iOS app: page at capacitor://localhost, API on the site): there a fetch that rejects while
// online is usually the API refusing it without CORS headers (WAF, throttle), which also fails the tap's preflight. On the
// website (same origin, no preflight, the Android TWA too) a rejected fetch is a real lost connection.
const napiXo=()=>{try{return new URL(DATA).origin!==location.origin}catch(e){return true}};
// tap (S88b): the X-Wi-Tap header value of a tap on the bare path p. NAPI.down is the taps' own failure state (labels and
// saved areas never touch it, so a later label failure can't rewrite a tap's message): '' answered, 'busy' (any status but
// 200 / 410 / 413, logged as a code: tap-<status>), 'net' (offline). A request that rejects cross-origin while online and
// not timed out answers {status:0} (a tap: "Owner name unavailable right now", retried once; a label: a throttle); on the
// website, offline or a timeout it answers null ("need a connection"). A rejected tap logs tap-fetch-failed.
async function napiGet(path,quiet,tap){const ac=typeof AbortController==='function'?new AbortController():null,tm=ac?setTimeout(()=>ac.abort(),NAPI_WAIT):0;
  try{const r=await fetch(napiRoot()+path,{cache:'no-store',credentials:'omit',...(tap?{headers:{'X-Wi-Tap':tap}}:{}),...(ac?{signal:ac.signal}:{})});let b=null;try{b=await r.json()}catch(e){}
    if(b&&b.off===true){await napiOff();return {status:r.status,off:true}}
    if(tap){NAPI.downAt=Date.now();if([200,410,413].includes(r.status))NAPI.down='';else{NAPI.down='busy';napiLog('tap-'+r.status)}}
    if((r.status===429||r.status>=500)&&!quiet)napiBusy();
    return {status:r.status,body:b}}
  catch(e){const xo=napiXo()&&!napiOffline()&&!(ac&&ac.signal.aborted);
    if(tap){napiLog('tap-fetch-failed');NAPI.down=xo?'busy':'net';NAPI.downAt=Date.now()}return xo?{status:0}:null}
  finally{if(tm)clearTimeout(tm)}}
// Names off (an off answer): nothing held in memory, no labels, no saved map areas.
// If the saved areas can't be deleted (no database this open, or the clear fails twice), localStorage wiSecDead marks them
// dead: secSweep never loads any saved area while it's set and deletes them all at the next chance.
// One area whose delete failed (Remove, a sweep) goes on the same marker as a list of area ids ('1' = every area).
const napiLog=c=>{try{console.warn('wi-names: '+c)}catch(e){}};
const deadGet=()=>{try{const v=localStorage.getItem('wiSecDead');if(!v)return [];if(v==='1')return true;const a=JSON.parse(v);return Array.isArray(a)?a.filter(x=>typeof x==='string'):true}catch(e){return []}};
const deadSet=v=>{try{if(v===true)localStorage.setItem('wiSecDead','1');else if(!v||!v.length)localStorage.removeItem('wiSecDead');else localStorage.setItem('wiSecDead',JSON.stringify(v))}catch(e){}};
const secDead=v=>{if(v===undefined)return deadGet()===true;deadSet(v?true:[]);return v};
const secDeadAdd=sec=>{const d=deadGet();if(typeof sec==='string'&&d!==true&&!d.includes(sec))deadSet(d.concat(sec))};
const secDeadDel=sec=>{const d=deadGet();if(d!==true&&d.includes(sec))deadSet(d.filter(x=>x!==sec))};
async function secClear(db){for(let i=0;i<2&&db;i++)try{await stx(db,'readwrite',s=>s.clear());return true}catch(e){}return false}
async function napiOff(){NAPI.off=true;NAPI.t.clear();NAPI.l.clear();SECS.length=0;lblPaused(false,1);
  secDead(!await secClear(NAPI.db));
  LBLN++;refreshLabels();NAPI.ui()}
function napiBump(){if(!NAPI.bt)NAPI.bt=setTimeout(()=>{NAPI.bt=0;LBLN++;refreshLabels()},150)}
// Memory TTL: answers older than NAPI_TTL and map areas past SECTION_DAYS are dropped (run every minute and on idle).
function napiAge(){const now=Date.now();let ch=false;
  for(const [k,e] of NAPI.t)if(now-e.at>=NAPI_TTL){NAPI.t.delete(k);ch=true}
  for(const [k,e] of NAPI.l)if(now-e>=NAPI_TTL)NAPI.l.delete(k);
  for(const s of SECS.slice())if(now-s.refreshed>=SECTION_DAYS*864e5){secDrop(s);ch=true}
  if(ch){LBLN++;refreshLabels();napiLabels()}else if(NAPI.lw&&Date.now()-NAPI.busyAt>=6e4)napiLabels()}
// The page records when it went hidden; back in front after more than NAPI_HIDDEN it drops the answers, then re-checks names.
function napiWatch(doc,recheck){let hidAt=0;doc.addEventListener('visibilitychange',()=>{if(doc.hidden)hidAt=Date.now();
  else{if(hidAt){napiResume(Date.now()-hidAt);hidAt=0}recheck()}})}
function napiResume(ms){if(ms>NAPI_HIDDEN){NAPI.t.clear();NAPI.l.clear();LBLN++;refreshLabels();napiLabels()}napiAge()}
function napiName(pid){if(!NAPI.on||NAPI.off||!napiAsk(pid))return null;const e=NAPI.t.get(pid);if(e&&Date.now()-e.at<NAPI_TTL)return e.n;
  for(const s of SECS)if(secUsable(s)&&Object.prototype.hasOwnProperty.call(s.names,pid))return okNames(s.names[pid]);return null}
// Known = an answer for this parcel (name or null), or a parcel that is never looked up (its county's names are off, a
// placeholder ID, names off for this open): those read "Private".
const napiKnown=pid=>!NAPI.on||NAPI.off||!napiAsk(pid)||!!napiName(pid)||(NAPI.t.has(pid)&&Date.now()-NAPI.t.get(pid).at<NAPI_TTL);
// "Use my location" never sends the parcel under the user (privacy.html: location stays on the device): tap it instead.
const napiDown=()=>NAPI.mine?NAPI_DOWN.mine:NAPI.down==='net'||!NAPI.fresh?NAPI_DOWN.net:NAPI_DOWN.busy;
// A tap: before the panel is drawn. A usable saved area holding the parcel's tile answers without a request.
// A public tax-roll class (state, county, fed, county forest) names its owner without a lookup (QA NA6 L2).
// The Lambda's reserved concurrency is small (QA NA6 B1): a tap goes out at once, never queued behind label tiles, and no
// new label request starts while it's pending (NAPI.tp); a 429 is retried once after 300-800 ms (unless another tap came
// since: cur()), then reads "unavailable" and pauses labels.
async function napiTap(pid,lat,lng,mine,cls,cur){if(!NAPI.on||NAPI.off||!napiAsk(pid)||publicOwner(cls))return;const e=NAPI.t.get(pid);if(e&&Date.now()-e.at<NAPI_TTL)return;
  const [x,y]=tileXY(lng,lat,13),s=SECS.find(q=>secUsable(q)&&secHas(q,x,y));
  if(s){NAPI.t.set(pid,{n:Object.prototype.hasOwnProperty.call(s.names,pid)?okNames(s.names[pid]):null,at:Date.now(),s:1});return}
  if(mine)return;
  // S88b: the tile and parcel go in the X-Wi-Tap header on the bare path p, never in the URL (the tap-header
  // contract in data/, S88a). A failed fetch (status 0) is retried once and read like a 429.
  const tap=x+'/'+y+'/'+encodeURIComponent(pid);let a;NAPI.tp++;
  try{a=await napiGet('p',1,tap);
    if(a&&(a.status===429||a.status===0)&&!NAPI.off&&(!cur||cur())){await new Promise(k=>setTimeout(k,300+Math.random()*500));if(!NAPI.off&&(!cur||cur()))a=await napiGet('p',1,tap)}
    if(a&&(a.status===429||a.status===0||a.status>=500))napiBusy()}
  finally{NAPI.tp--;lblPump()}
  if(!NAPI.off&&a&&a.status===200&&a.body&&'n' in a.body&&(a.body.n===null||okNames(a.body.n))){NAPI.t.set(pid,{n:a.body.n===null?null:okNames(a.body.n),at:Date.now()});napiBump()}}
// Owner labels: one request per label tile in view (z14 below map zoom 15, then z15 / z16; at most LBL_TILES, nearest the
// center first), only from OWNZ (where the label layer draws), only over counties with names and not inside a usable saved
// area; an answer is used for NAPI_TTL, a failure retried after a minute, no label asked for a minute after a refusal (429 /
// 5xx, NAPI.busyAt; taps still go). Requests go through a queue: at most LBL_MAX in flight, none started while a tap is
// pending, and each view's call replaces what's still queued (QA NA6 B1).
// A pause sets NAPI.lw, so napiAge (every minute) asks the view again once it's over, even if the map never moves.
function lblDrop(){for(const j of NAPI.lq)if(NAPI.l.get(j.k)===j.at)NAPI.l.delete(j.k);NAPI.lq=[]}
function napiLabels(){lblDrop();if(!map||!NAPI.on||NAPI.off||!NAPI.box.length)return;const z=map.getZoom();if(z<OWNZ)return;
  if(Date.now()-NAPI.busyAt<6e4){NAPI.lw=true;return}NAPI.lw=false;
  const lz=Math.min(16,Math.max(14,Math.floor(z))),b=map.getBounds(),[x0,y0]=tileXY(b.getWest(),b.getNorth(),lz),[x1,y1]=tileXY(b.getEast(),b.getSouth(),lz),
    cx=(x0+x1)/2,cy=(y0+y1)/2,want=[],now=Date.now();
  for(let x=x0;x<=x1;x++)for(let y=y0;y<=y1;y++)want.push([x,y]);
  want.sort((a,c)=>Math.hypot(a[0]-cx,a[1]-cy)-Math.hypot(c[0]-cx,c[1]-cy));
  for(const [x,y] of want.slice(0,LBL_TILES)){const k=lz+'/'+x+'/'+y,e=NAPI.l.get(k);if(e&&now-e<NAPI_TTL)continue;
    const bb=tileBox(lz,x,y);if(!NAPI.box.some(c=>meets(c,bb)))continue;
    if(SECS.some(s=>secUsable(s)&&secHas(s,x>>(lz-13),y>>(lz-13))))continue;
    NAPI.l.set(k,now);NAPI.lq.push({k,at:now,z:lz,x,y})}
  lblPump()}
function lblPump(){if(NAPI.off||Date.now()-NAPI.busyAt<6e4){if(NAPI.lq.length)NAPI.lw=true;lblDrop();return}
  while(!NAPI.tp&&NAPI.lf<LBL_MAX&&NAPI.lq.length){const {k,at,z:lz,x,y}=NAPI.lq.shift();if(NAPI.l.get(k)!==at)continue;
    // "Use my location" (NAPI.gps, this page only): the label tile holding the user's own position is never asked (checked
    // when the request is sent, so a tile queued before the fix is dropped too).
    if(NAPI.gps){const g=tileXY(NAPI.gps[0],NAPI.gps[1],lz);if(g[0]===x&&g[1]===y){NAPI.l.delete(k);continue}}
    NAPI.lf++;
    napiGet('l/'+k).then(a=>{const n=!NAPI.off&&a&&a.status===200&&a.body?a.body.n:null;
      // A label fetch rejected cross-origin while online (status 0, the app) is a throttle like a 429 (S88b round 2).
      if(NAPI.on&&!NAPI.off&&a&&(a.status===429||a.status===0)){lblPaused(true);if(a.status===0)napiBusy()}else if(n&&typeof n==='object'&&!Array.isArray(n))lblPaused(false);
      if(!n||typeof n!=='object'||Array.isArray(n)){if(NAPI.l.get(k)===at)NAPI.l.set(k,at-NAPI_TTL+6e4);return}
      const t=Date.now();for(const p in n){const v=okNames(n[p]);if(v&&napiAsk(p))NAPI.t.set(p,{n:v,at:t})}napiBump()}).finally(()=>{NAPI.lf--;lblPump()})}}
// ---- Saved map areas (NA5b) ----
const secParse=r=>{const m=r&&typeof r.sec==='string'&&/^s\/(\d{1,5})\/(\d{1,5})\/([234])$/.exec(r.sec);
  return m&&typeof r.run==='string'&&typeof r.tok==='string'&&Number.isFinite(r.refreshed)&&r.names&&typeof r.names==='object'&&!Array.isArray(r.names)?
    {sec:r.sec,run:r.run,built:r.built,refreshed:r.refreshed,names:r.names,tok:r.tok,x:+m[1],y:+m[2],n:+m[3]}:null};
const secHas=(s,x,y)=>x>=s.x&&x<s.x+s.n&&y>=s.y&&y<s.y+s.n;
const secForget=()=>{for(const [k,e] of NAPI.t)if(e.s)NAPI.t.delete(k)};
const secCurrent=s=>NAPI.run!==''?s.run===NAPI.run:Date.now()-s.refreshed<216e5;
// Saved areas work offline (the check couldn't reach the server) for up to 14 days since their last refresh. Online they're
// used within NAPI_RECHECK (30 min) of the last good names check and once refreshed to the current run; after a check the
// server answered badly (5xx, malformed: NAPI.bad) they aren't used until a good one. Any check or answer saying off wipes them.
const secUsable=s=>!NAPI.bad&&Date.now()-s.refreshed<SECTION_DAYS*864e5&&(!NAPI.fresh||(Date.now()-NAPI.checkedAt<NAPI_RECHECK&&(NAPI.ok.has(s.sec)||secCurrent(s))));
// A section bundle from the server -> the stored record (only names of counties with names on, in the contract's shape).
function secRecord(b,sec,now){if(!b||b.v!==1||b.sec!==sec||typeof b.run!=='string'||!/^\d{1,20}(-\d{1,3})?$/.test(b.run)||typeof b.tok!=='string'||b.tok.length>300
    ||!Number.isFinite(Date.parse(b.built))||!b.names||typeof b.names!=='object'||Array.isArray(b.names))return null;
  const names={};for(const p in b.names){const v=okNames(b.names[p]);if(v&&napiAsk(p))names[p]=v}
  return {sec,run:b.run,built:b.built,refreshed:now,names,tok:b.tok}}
async function secPut(rec){const s=secParse(rec);if(!s||!NAPI.db)return false;
  try{await stx(NAPI.db,'readwrite',q=>q.put(rec))}catch(e){return false}
  // Names went off (or the area's county did) while it was being written: delete it again (else mark it dead).
  if(NAPI.off||!NAPI.on||Object.keys(s.names).some(p=>!napiAsk(p))){
    try{await stx(NAPI.db,'readwrite',q=>q.delete(s.sec))}catch(e){napiLog('section-delete');secDeadAdd(s.sec)}return false}
  secDeadDel(s.sec);
  const i=SECS.findIndex(q=>q.sec===s.sec);if(i>=0)SECS.splice(i,1,s);else SECS.push(s);secForget();LBLN++;refreshLabels();NAPI.ui();return true}
// Removed from memory at once; if IndexedDB refuses the delete it's marked dead (never loaded again) and false is returned.
async function secDrop(s){const i=SECS.indexOf(s);if(i>=0)SECS.splice(i,1);NAPI.ok.delete(s.sec);secForget();let ok=true;
  if(NAPI.db)try{await stx(NAPI.db,'readwrite',q=>q.delete(s.sec))}catch(e){ok=false;napiLog('section-delete');secDeadAdd(s.sec)}
  LBLN++;refreshLabels();NAPI.ui();return ok}
// At open: delete every saved area that's expired, malformed, holds a county whose names are off, or all of them when the
// API path is off; keep the rest in SECS.
// Dead areas (wiSecDead) are never loaded; storage that can't be read or a delete that fails marks them dead.
async function secSweep(){const db=NAPI.db,now=Date.now();SECS.length=0;if(secDead()){if(await secClear(db))secDead(false);return}if(!db)return;let all=[];
  try{all=await stx(db,'readonly',q=>q.getAll())||[]}catch(e){napiLog('sections-unreadable');secDead(true);return}
  const dead=deadGet(),still=[];
  for(const r of all){const s=secParse(r);
    if(!s||NAPI.off||!NAPI.on||!NAPI.fips.size||(dead!==true&&dead.includes(r.sec))||now-s.refreshed>=SECTION_DAYS*864e5||Object.keys(s.names).some(p=>!napiAsk(p))){
      try{await stx(db,'readwrite',q=>q.delete(r&&r.sec))}catch(e){napiLog('section-delete');if(r&&typeof r.sec==='string')still.push(r.sec)}continue}
    SECS.push(s)}
  deadSet(still)}
// Refresh with its token (design 5.3): ok -> confirmed for this open; a refused token or an over-cap area -> deleted.
async function secRefresh(s){const a=await napiGet(s.sec+'?tok='+encodeURIComponent(s.tok));if(NAPI.off)return 'off';
  if(a&&(a.status===410||a.status===413)){await secDrop(s);return 'gone'}
  const rec=a&&a.status===200?secRecord(a.body,s.sec,Date.now()):null;if(!rec)return 'fail';
  // Confirmed only once the new copy is written; if it can't be (storage full), the old copy is dropped (or marked dead), so
  // it's never served after a refresh brought newer data.
  if(!await secPut(rec)){await secDrop(s);return NAPI.off?'off':'fail'}
  NAPI.ok.add(s.sec);return 'ok'}
// Online at open: refresh the areas not already on the current run (each one counts against a weekly refresh budget).
let SECRF=null;
function secRefreshAll(){return SECRF||(SECRF=(async()=>{if(!NAPI.on||NAPI.off||!NAPI.fresh)return;
  for(const s of SECS.slice())if(!secCurrent(s)&&!NAPI.off)await secRefresh(s)})().finally(()=>{SECRF=null}))}
// Save a new area holding (lat, lng): ok | have | big (over the cap: try a smaller n) | busy | net | off.
async function secSave(n,lat,lng){if(!NAPI.on||NAPI.off)return 'off';if(!NAPI.db||secDead())return 'nodb';const [x,y]=tileXY(lng,lat,13),sec=`s/${x-x%n}/${y-y%n}/${n}`;
  if(SECS.some(s=>s.sec===sec))return 'have';
  const a=await napiGet(sec);if(NAPI.off)return 'off';if(!a)return 'net';if(a.status===413)return 'big';if(a.status!==200)return 'busy';
  const rec=secRecord(a.body,sec,Date.now());if(!rec)return 'busy';if(!await secPut(rec))return NAPI.off?'off':'nodb';NAPI.ok.add(sec);return 'ok'}
// Removing a county's saved map removes the saved areas that hold its parcels or meet its box.
async function secDropCounty(c){for(const s of SECS.slice()){const bb=[tLon(s.x,13),tLat(s.y+s.n,13),tLon(s.x+s.n,13),tLat(s.y,13)];
  const ks=Object.keys(s.names);if(ks.some(p=>fipsOf(p)===c.fips)||(!ks.length&&c.bbox&&meets(c.bbox,bb)))await secDrop(s)}}
// An open tab re-reads the manifest (no-store) when it comes back to the front and every NAPI_RECHECK while visible
// (recheckNames). st: ok (m = the fresh manifest), net (the fetch itself failed or timed out: this tab counts as offline and
// saved areas follow the 14-day rule) or bad (the server answered, but not with a usable manifest: names from saved areas
// stop until a good check; never the stored copy). Names files: a county whose names file is gone or changed drops its names at once
// (loadNames, which also deletes the saved copy and clears labels). Names API: a county or the whole path switched off
// drops every answer and deletes the saved areas it covers; a new run needs a fresh refresh.
// On the names API path no names file stays in IndexedDB (start(), after napiSetup).
async function namesFilesDrop(){if(DB)try{for(const k of await tx(DB,'readonly',s=>s.getAllKeys()))if(/^names-/.test(k))await tx(DB,'readwrite',s=>s.delete(k))}catch(e){napiLog('names-file-delete')}}
async function recheckNames(){if(!MAN)return;const ac=typeof AbortController==='function'?new AbortController():null,tm=ac?setTimeout(()=>ac.abort(),NAPI_WAIT):0;
  let m=null,st='net';
  // net: the request or reading its body failed (network, timeout, abort); bad: the server's answer isn't a usable manifest.
  let r=null,text='';try{r=await fetch(DATA+'manifest.json',{cache:'no-store',...(ac?{signal:ac.signal}:{})});text=r.ok?await r.text():''}catch(e){r=null}
  finally{if(tm)clearTimeout(tm)}
  if(r){st='bad';try{const x=text?JSON.parse(text):null;
    if(x&&typeof x==='object'&&Array.isArray(x.counties)&&x.files&&typeof x.files==='object'){x.fresh=true;m=x;st='ok';
      if(DB)await tx(DB,'readwrite',q=>q.put({file:'manifest.json',version:'',blob:new Blob([text]),fetched:Date.now()})).catch(()=>{})}}catch(e){}}
  await namesApply(m,st)}
async function namesApply(m,st){st=m&&m.fresh?'ok':st||'net';
  if(st==='net'){NAPI.fresh=false;return}
  if(st==='bad'){NAPI.bad=true;NAPI.fresh=true;secForget();LBLN++;refreshLabels();NAPI.ui();return}
  NAPI.bad=false;const old=MAN;if(!old)return;
  for(const c of old.counties||[]){const n=(m.counties||[]).find(x=>x.fips===c.fips),nn=n&&n.names&&m.files&&m.files[n.names]?n.names:null;
    if(c.names===nn)continue;const had=NAMES.has(c.fips);c.names=nn;if(nn)old.files[nn]=m.files[nn];NAMEP.delete(c.fips);
    if(!nn||had)await loadNames(NAPI.db,m,c)}
  // NA7bc: a county that lost its names API marker loses its ownership lines and public labels in this tab at once
  // (apiOn on MAN gates them); one newly marked waits for the next open.
  let unmark=false;for(const c of old.counties||[]){const n=(m.counties||[]).find(x=>x.fips===c.fips);
    if(apiOn(c)&&!apiOn(n)){delete c.api;OWNF.delete(c.fips);unmark=true}}
  if(unmark){OWN=OWNF.size?'own':'';retile()}
  const was=NAPI.on,on=NAPI_FLAG||!!(m.names_api&&m.names_api.v===1),fips=new Set(on?(m.counties||[]).filter(apiOn).map(c=>c.fips):[]),
    run=on&&m.names_api&&typeof m.names_api.run==='string'?m.names_api.run:'',lost=NAPI.on&&(!on||[...NAPI.fips].some(f=>!fips.has(f)));
  if(!on||lost||!fips.size)lblPaused(false,1);
  old.names_api=m.names_api;NAPI.fresh=true;NAPI.checkedAt=Date.now();if(on&&fips.size)NAPI.off=false;
  if(run!==NAPI.run)NAPI.ok.clear();NAPI.run=run;
  // Turned on or a county added: labels asked again (and no names file kept on the API path); lost: wiped as before.
  const gained=on&&(!was||[...fips].some(f=>!NAPI.fips.has(f)));
  NAPI.on=on;NAPI.fips=fips;NAPI.box=(m.counties||[]).filter(c=>fips.has(c.fips)&&c.bbox).map(c=>c.bbox);
  if(lost){NAPI.t.clear();NAPI.l.clear();await secSweep()}
  if(gained){NAPI.l.clear();if(!was)await namesFilesDrop();napiLabels()}
  LBLN++;refreshLabels();NAPI.ui();if(NAPI.on&&!NAPI.off)secRefreshAll().catch(()=>{})}
async function loadNames(db,m,c){NAMES.delete(c.fips);LBLN++;refreshLabels();try{await namesFile(db,m,c)}finally{LBLN++;refreshLabels()}}
async function namesFile(db,m,c){
  // Names off for this county (the manifest's names is null: NAMES_LIVE false, the kill switch, or not in NAMES_COUNTIES):
  // delete every saved file the manifest no longer lists (its names file among them) right away.
  if(!c.names||!m.files[c.names]){if(db)try{for(const k of await tx(db,'readonly',s=>s.getAllKeys()))
    if(k!=='manifest.json'&&!m.files[k])await tx(db,'readwrite',s=>s.delete(k))}catch(e){}return}
  // Names are shown only from a file whose sha256 was checked against the manifest (getFile skips it without crypto.subtle).
  if(!NAMES_FILES||!(window.crypto&&crypto.subtle))return;
  // Kept in IndexedDB only while the county is saved (keepNames); a streamed county's names live in memory for this open.
  const kdb=db&&keepNames(c)?db:null;
  try{const info=m.files[c.names],blob=await getFile(kdb,c.names,info,()=>{});
    if(!m.fresh){const have=kdb&&await tx(kdb,'readonly',s=>s.get(c.names)).catch(()=>null);if(!have||Date.now()-have.fetched>NAME_DAYS*864e5)return}
    else if(kdb)await tx(kdb,'readwrite',s=>s.put({file:c.names,version:info.sha256,blob,fetched:Date.now()})).catch(()=>{});
    const o=JSON.parse(await blob.text());if(o&&typeof o==='object'&&!Array.isArray(o))NAMES.set(c.fips,o)}
  catch(e){NAMES.delete(c.fips)}
}
// Loads a county's names once per open (MAN = this open's manifest).
function ensureNames(fips){if(NAPI.on||!NAMES_FILES)return Promise.resolve();const c=MAN&&MAN.counties.find(x=>x.fips===fips&&x.names);if(!c)return Promise.resolve();
  if(!NAMEP.has(fips))NAMEP.set(fips,loadNames(DB,MAN,c).catch(()=>{}));return NAMEP.get(fips)}
function namesInView(){if(NAPI.on){napiAge();napiLabels();return}if(!NAMES_FILES||!map||!MAN||map.getZoom()<OWNZ-1)return;const b=map.getBounds(),v=[b.getWest(),b.getSouth(),b.getEast(),b.getNorth()];
  MAN.counties.filter(c=>c.names&&c.bbox&&meets(c.bbox,v)).slice(0,4).forEach(c=>ensureNames(c.fips))}
// The one read of a parcel's names: from its own county's file (the STATEID starts with the county FIPS code).
function nameOf(pid){if(NAPI.on)return napiName(pid);if(!NAMES_FILES)return null;const N=pid?NAMES.get(fipsOf(pid)):null,n=N&&Object.prototype.hasOwnProperty.call(N,pid)?N[pid]:null;
  return Array.isArray(n)&&n.length?n:null}
// Owner labels (mb16): one point per ownership shape in the own tiles (layer ownpt, only a member parcel ID p, set only
// for parcels that may carry a name), the text from the verified names file. No names -> no labels; a parcel absent from
// the names file (blank, redacted, removed, decoy) -> no label. Rebuilt on idle and whenever loadNames runs (kill switch,
// expiry and checksum failures clear them).
// Public land (PL1): a merged public shape's point carries only its tax-roll class c and county f, worded by publicOwner
// (no names file, no names API lookup), and only while the manifest lists that county's names (the own file comes only
// with them) and the names API isn't off (pubLabel).
// MB-L4 (Milwaukee has ~95k label points; sending all of them, JSON-compared, on every idle froze the page for up to
// 2.6 s on a phone): labels are built from OWNZ - .5 (so they're ready when the layer starts at OWNZ), at most one per
// LBLC cell (48 x 20 px, OL1) of a grid fixed to the map (Web Mercator world pixels at the zoom rounded down to a half step,
// lblCell), only for whole cells inside the view plus LBLM of its size on each side (a cell is in or out as a whole, so
// its label doesn't change as the edge moves), and rebuilt only when the view, the zoom, LBLG (an own tile of the zoom in
// use loaded, ownTile) or LBLN (loadNames ran) changed since the last build (LBLR). The point a cell keeps: the lowest
// placement order r, then the most room d, then the lowest parcel ID (stable). Below OWNZ - .5, or without names, the
// source is emptied (once), so the clearing rules above still hold.
// OL1 (owner Dec 6: labels should scale like onX; UI/UX 2026-12-06): every ownpt point carries d, the shape's inscribed
// radius at the point in metres (the build's label_spot; a lower bound on the public label grid). A label shows only
// where it has room on screen: 2 d in screen px (lblRoom, at the half-step zoom refreshLabels passes and the point's
// latitude) >= lblFit(z) (60 px at z13 to 64 at z15; from z16 the text width, OL1b), so labels don't sit across property lines and zoomed out only
// the big blocks carry a name. A group's floor point (b = 1, its deepest pole, which MB-L1 always labels) skips the room
// test from z16, so an owner whose only shape is a 5 m strip still gets its one label (still sorted by d). A point without a numeric d (an own file built before OL1: the deploy before the next Map
// data run, a restored last-good county, an offline save) keeps the pre-OL1 rules: always eligible, after every point
// with d in its cell and in the sort, at the base size (m 0). d is no privacy gate (names are gated by nameOf / pubLabel).
// OL1b (QA 2026-12-06): z13 showed 1 owner label on a phone, so the room needed rises from LBLFIT13 (60 px) at z13 to
// LBLFIT (64 px) at z15 (lblFit). Not lower: at 44.86 N a 40-acre lot is ~59 px across at z13, so 48 px let in every 40
// (14 labels, 7 wider than their lot, measured on the live data). At every zoom a label also needs the room its text
// takes (lblW: LBLEM em per character at the zoom's base size, capped at its wrap w, lblWw), so a name doesn't spill
// out of its lot (chief: <= 10 % wider than their lot at any half step). A floor point (b = 1) skips the room minimum
// from z16, and the text test as a strip (d < LBLMIN) or at z17; a roomier floor point waits for the zoom its text fits.
const LBLM=.25,LBLC=[48,20],LBLFIT=64,LBLFIT13=60,LBLFIT16=28,LBLBIG=140,LBLMIN=15,LBLEM=.62;
const lblFit=z=>z>=16?LBLFIT16:Math.min(LBLFIT,LBLFIT13+(LBLFIT-LBLFIT13)*Math.max(0,z-13)/2);
// Room in screen px of a point with inscribed radius d metres at latitude y and zoom z (512 px tiles, like MapLibre's).
const lblRoom=(d,y,z)=>2*d*2**z/(78271.517*Math.cos(y*Math.PI/180));
// OL1 label size: 11.5 / 12.5 / 14 px at z13 / 15 / 17, one step bigger where the shape has >= LBLBIG px of room at that
// zoom (m = the room at z0, so m * 2^z is the room at z), never over 16 px. Data-driven inside the zoom interpolate.
const LBLSZ=[[13,11.5,12.5],[14,12,13],[15,12.5,13.5],[16,13,15],[17,14,16]];
const lblSize=()=>['interpolate',['linear'],['zoom'],...LBLSZ.flatMap(([z,a,b])=>[z,['case',['>=',['get','m'],LBLBIG/2**z],b,a]])];
// The size lblSize gives at zoom z (big: the room step), linear between the stops like the style.
const lblPx=(z,big)=>{const S=LBLSZ,i=big?2:1;if(z<=S[0][0])return S[0][i];for(let j=1;j<S.length;j++)if(z<=S[j][0]){const a=S[j-1],b=S[j];
  return a[i]+(b[i]-a[i])*(z-a[0])/(b[0]-a[0])}return S[S.length-1][i]};
// Estimated label width in px (t: the label text, s: its size): LBLEM em per character, capped at the 7 em wrap.
// MapLibre breaks lines only at spaces, so a word longer than the wrap (WISCONSIN, INVESTMENTS) sets the width (lblLw:
// the longest word's length).
const lblLw=t=>Math.max(0,...String(t).split(' ').map(v=>v.length));
const lblW=(t,s,w=7)=>Math.max(Math.min(t.length*LBLEM,w),lblLw(t)*LBLEM)*s;
// OL1b round 2 (chief: <= 10 % of labels wider than their lot at every half step): the wrap narrows zoomed out, LBLWR
// em at each zoom (5 em at z13-14, 7 em from z16, linear between), so a name fits a 40-acre lot in more lines. Per label
// (feature property w, own-label's text-max-width) it widens again as far as needed to keep the text to 3 lines
// (len * LBLEM / 3 em), never past 7 em.
const LBLWR=[[13,5],[14,5],[16,7]];
const lblWrap=z=>{const S=LBLWR;if(z<=S[0][0])return S[0][1];for(let j=1;j<S.length;j++)if(z<=S[j][0]){const a=S[j-1],b=S[j];
  return a[1]+(b[1]-a[1])*(z-a[0])/(b[0]-a[0])}return S[S.length-1][1]};
const lblWw=(t,z)=>Math.round(Math.max(lblLw(t)*LBLEM,Math.min(7,Math.max(lblWrap(z==null?OWNZ:z),t.length*LBLEM/3)))*10)/10;
// OL1 label text, at most ~3 lines: several owners joined past 26 characters read as the first owner + " +N"; one name
// is cut at 32 characters with an ellipsis. Only the map label: the tap panel keeps the full text (ownerOf).
const lblText=n=>{const a=n.map(v=>{const s=String(v);return s.length>32?s.slice(0,31)+'…':s}),j=a.join(' & ');
  return a.length>1&&j.length>26?a[0]+' +'+(a.length-1):j};
let LBL={type:'FeatureCollection',features:[]},LBLG=0,LBLN=0,LBLR=null,LBLS=true;
// World pixel cell [column, row] of a point at zoom z (512 px tiles, like MapLibre's).
function lblCell(x,y,z){const W=512*2**z,sy=Math.sin(Math.max(-85.05,Math.min(85.05,y))*Math.PI/180);
  return [Math.floor((x+180)/360*W/LBLC[0]),Math.floor((.5-Math.log((1+sy)/(1-sy))/(4*Math.PI))*W/LBLC[1])]}
// sourcedata: count only own tiles of the tile zoom the map is using (vector sources: floor(zoom), PZ..15) near OWNZ.
function ownTile(e){const z=map.getZoom(),t=e&&e.sourceId==='own'&&e.tile&&e.tile.tileID;
  if(t&&z>=OWNZ-.5&&t.canonical.z===Math.max(PZ,Math.min(15,Math.floor(z))))LBLG++}
// One label per point: the same point comes from neighbouring tiles' buffers and from tiles of other zooms with slightly
// different coordinates, so a point of the same p within LBLD degrees (~16 x 22 m) of one already kept is the same point
// (MB-L1; the build puts two labelled pieces of one owner >= 30 m apart, LABEL_MIN_M in map_data.py).
// box: [w, s, e, n]; z: the grid's zoom. With z, one label per lblCell, only from cells wholly inside box; without, every point.
const LBLD=2e-4;
// Placement order (PL2 review): r = 0 owner names, 1 public pole labels, 2 public grid labels; own-label's symbol-sort-key
// k = r * 10000 + 9999 - min(d, 9899) places lower r first and, within one r, the most room first (OL1: a 160-acre farm
// beats the 1-acre homestead next door); the features are sorted the same way, so a public label never hides the owner
// label next door. OL1b: from z16 a floor point under LBLMIN m (a strip lot's only label) wins its map cell over points
// of its r and gets k = r * 10000 + LBLMIN - 1 - d, first within its r (the wider strip first; symbol-sort-key can't vary
// with zoom, so k is rebuilt per half-step zoom). It keeps the cell limit, so a block of small town lots stays one label
// per cell. a = 1: the label (up to 3 lines) fits shifted above or below its point inside the inscribed circle, so
// own-label may move it there.
// Public land label grid (PL2): besides its pole label a big public shape has points on a lattice fixed to the map
// (~500 m; g = 0..2: also on the 1 / 2 km lattice, public_grid in map_data.py). Only g >= lblGrid(z) are drawn (z = the
// half-step zoom refreshLabels passes), so they stay ~145-290 px apart from z12.5 up (a 390 px wide phone always has a
// column in view, even just under a half step); the choice depends on the zoom only, never the view, so labels don't
// jump while panning. Without a zoom, all.
const lblGrid=z=>z==null?0:Math.max(0,Math.min(2,Math.floor(14.5-z)));
function ownLabels(feats,look,box,z,pub){const out=[],seen=new Map(),win=new Map();if(!look&&!pub)return {type:'FeatureCollection',features:out};
  const add=(n,x,y,r,d,f)=>{const t=lblText(n),u=d<0||z==null?0:lblRoom(d,y,z),s=lblPx(z==null?OWNZ:z,u>=LBLBIG),h=3.3*s,w=lblWw(t,z);
    out.push({type:'Feature',properties:{t,r,k:r*1e4+(f?LBLMIN-1-d:9999-Math.min(Math.max(d,0),9899)),m:d<0?0:lblRoom(d,y,0),a:u*u/4>=lblW(t,s,w)**2/4+h*h?1:0,w},geometry:{type:'Point',coordinates:[x,y]}})};
  const g0=box&&z!=null?lblCell(box[0],box[3],z):null,g1=g0&&lblCell(box[2],box[1],z);
  for(const f of feats){const q=f.properties||{},g=f.geometry,p=q.p?String(q.p):q.c&&q.f?'~'+q.c+'|'+q.f:'';if(!p||!g||g.type!=='Point')continue;
    const x=Math.round(g.coordinates[0]*1e5)/1e5,y=Math.round(g.coordinates[1]*1e5)/1e5;if(!Number.isFinite(x)||!Number.isFinite(y))continue;
    let c=null;if(g0){c=lblCell(x,y,z);if(c[0]<=g0[0]||c[0]>=g1[0]||c[1]<=g0[1]||c[1]>=g1[1])continue}
    else if(box&&!(x>=box[0]&&x<=box[2]&&y>=box[1]&&y<=box[3]))continue;
    if(q.g!=null&&!(q.g>=lblGrid(z)))continue;
    const d=typeof q.d==='number'&&q.d>=0&&q.d<=1e4?Math.round(q.d):-1,fl=q.b===1&&z>=16;if(d>=0&&z!=null&&!fl&&lblRoom(d,y,z)<lblFit(z))continue;
    const s=seen.get(p);if(s&&s.some(q=>Math.abs(q[0]-x)<LBLD&&Math.abs(q[1]-y)<LBLD))continue;
    const n=q.p?look&&look(p):pub&&pub(q.c,q.f,x,y);if(!n)continue;
    if(d>=0&&z!=null&&!(fl&&(d<LBLMIN||z>=17))){const t=lblText(n);if(lblRoom(d,y,z)<lblW(t,lblPx(z),lblWw(t,z)))continue}
    if(s)s.push([x,y]);else seen.set(p,[[x,y]]);
    const r=q.p?0:q.g!=null?2:1,fp=fl&&d>=0&&d<LBLMIN;if(!c){add(n,x,y,r,d,fp);continue}
    const k=(c[0]-g0[0])*1e6+c[1]-g0[1],o=win.get(k);if(!o||r<o.r||(r===o.r&&(fp>o.fp||(fp===o.fp&&(d>o.d||(d===o.d&&p<o.p))))))win.set(k,{p,n,x,y,r,d,fp})}
  for(const o of win.values())add(o.n,o.x,o.y,o.r,o.d,o.fp);
  out.sort((a,b)=>a.properties.k-b.properties.k);return {type:'FeatureCollection',features:out}}
// A public shape's label text (PL1), or null: only for a county whose names (and so own file) the manifest lists.
function pubLabel(c,f,x,y){if((NAPI.on&&NAPI.off)||!OWNF.has(f)||(TRIBAL_CLS.includes(c)&&x!=null&&tribalAt(y,x)))return null;const pc=MAN&&(MAN.counties||[]).find(x=>x.fips===f&&apiOn(x)),
  t=pc&&PUBLIC_LBL.includes(c)?publicOwner(c,pc.name):'';return t?[t]:null}
const PUBLIC_LBL=['state','county','fed','cfl'];
// Tribal land (TL1, R&D 2026-12-05): a parcel inside a reservation or trust area (t = tribalAt, holes included) whose tax-roll
// class is federal (trust land is held by the United States), or whose ID is a TRIBAL placeholder or has no county code
// (Menominee's "999"), and with no federal land layer (USFS / USFWS: real federal public land) under the tap, is tribal
// land: its own card, owner "Tribal or trust land", never "United States", no public owner label. Exempt (X4) parcels are
// tribal land only in a wholly tribal reservation (TRIBAL_WHOLE, TL2: Oneida's exempt parcels include churches, schools
// and town parks); elsewhere they keep the exempt reading plus the "inside the reservation" note. Never "open" / "public".
const TRIBAL_CLS=['fed'],TRIBAL_WHOLE=['Menominee'],TRIBAL_PID=/^\d{3}\s*(?:[A-Z .&\/'\u2019-]*[ .&\/'\u2019-])?TRIBAL(?![A-Z])[A-Z .&\/'\u2019-]*$/i;
function tribalLand(t,cls,pid,fed){const id=String(pid||'').trim(),k=pidKind(id);return !!(t&&!fed&&k!=='row'&&k!=='rail'&&k!=='water'&&
  (TRIBAL_CLS.includes(cls)||(cls==='exempt'&&t.k==='r'&&TRIBAL_WHOLE.includes(t.n))||TRIBAL_PID.test(id)||k==='nocode'))}
function tribalCard(n){return `<div class="lc stop"><p><b>${n?'Tribal land: '+esc(n):'Tribal land'}</b></p>`+
  `<p class="sub">${warnTxt("Tribal rules apply. Non-members need the tribe's permission to hunt here.")}</p>`+
  `<p class="sub">Hours shown are the state's; tribal hours may differ.</p>`+
  `<p class="sub"><a href="https://dnr.wisconsin.gov/topic/Hunt/regulations/OnlineHuntingRegulations/PublicPrivateOtherLands" target="_blank" rel="noopener">Tribal lands (DNR hunting rules)</a></p></div>`}
// Any other spot inside a reservation (not off-reservation trust land, whose outline is looser than a parcel): a note.
// priv: true on a private parcel, 'exempt' on a tax-exempt one (TL2: church, school, town or tribal land).
const resCard=(n,priv)=>(priv?stopCard:card)(`Inside the ${esc(n)} reservation`,[priv==='exempt'?"Tax-exempt land (a church, school, town or the tribe): get the owner's permission.":priv?"Private land: get the landowner's permission.":'',"Nearby tribal land needs the tribe's permission."]);
function refreshLabels(){const s=map&&OWN&&map.getSource('ownlbl'),z=map&&map.getZoom(),r=LBLR,
    priv=NAPI.on?!NAPI.off&&(NAPI.t.size||SECS.length):NAMES.size,pub=!(NAPI.on&&NAPI.off)&&OWNF.size;
  if(!s||!(priv||pub)||z<OWNZ-.5){LBL=ownLabels([],null);LBLR=null;if(s&&LBLS){LBLS=false;s.setData(LBL)}return}
  const b=map.getBounds(),w=b.getWest(),so=b.getSouth(),e=b.getEast(),n=b.getNorth(),k=[w,so,e,n,z].map(v=>v.toFixed(6))+'|'+LBLG+'|'+LBLN;
  if(r&&r.k===k)return;const dx=(e-w)*LBLM,dy=(n-so)*LBLM;
  // OL1b review: a build that throws clears the labels (once: no stale names stay drawn) and records its key, so it is
  // retried only when the view, tiles or names change (not on every idle, which its own setData would trigger); the
  // warning carries the error's type only, no name or ID.
  try{LBL=ownLabels(map.querySourceFeatures('own',{sourceLayer:'ownpt'}),priv?nameOf:null,[w-dx,so-dy,e+dx,n+dy],Math.floor(z*2)/2,pub?pubLabel:null)}
  catch(err){LBLR={k,err:1};LBL=ownLabels([],null);if(LBLS){LBLS=false;s.setData(LBL)}console.warn('Owner labels: build failed, cleared ('+(err&&err.name||'Error')+')');return}
  LBLR={k};LBLS=true;s.setData(LBL)}
// The one owner path. A parcel whose name is blank, county-redacted, removed on request or picked as a removal decoy is
// simply absent from the names file, so all four read "Private" here, identically (and all get the same removal link).
// Names API path: a parcel without an answer (the lookup failed or timed out) reads napiDown(), the same for every parcel.
function ownerOf(pid){const n=nameOf(pid);
  return n?n.map(String).join(' & '):napiKnown(pid)?'Private':napiDown()}
// Public parcels by tax-roll class (AUXCLASS X2 state, X3 county, X1 federal, W4 county forest) name the public owner, not
// "Private" (QA M11). No removal link on them (no person's name; see ownerHtml). The one wording for public owners: the tap
// panel (cn = the tap's county) and the merged public shapes' map labels (PL1, cn = the shape's county).
function publicOwner(cls,cn=COUNTY){return cls==='county'?(cn?cn+' County':'County land'):cls==='cfl'?(cn?cn+' County Forest':'County forest'):({state:'State of Wisconsin',fed:'United States'})[cls]||''}

