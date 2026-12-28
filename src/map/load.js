// Hours data and Step A geometry, filled in by build.py (same as the home page).
const D=__DATA__,EST=new Set(__EST__);
const PLACES=__PLACES__;
const AREALINE=__AREALINE__;
const WIMAP=__OUTLINE__;
const COUNTIES=__COUNTIES__;
const TRIBAL=__TRIBAL__;
// ISL1: boxes around islets no outline has (data/map-counties.json): [county, west, south, east, north].
const ISLETS=__ISLETS__;
// LA3a: land trusts with a hunting page of their own (data/grant-owners.json): [how the owner name starts, page, last day the link shows].
const GRANTORS=__GRANT_OWNERS__;
let kind='big';try{const k=localStorage.getItem('wiKind');if(k==='big'||k==='bird')kind=k}catch(e){}
// The hunt type saved now: the hours page may have changed it in another tab since this page opened. Every link to the hours page
// uses it; kind itself changes only in show(), which draws the rows again (liveTick writes them by place in that order).
const kindNow=()=>{try{const k=localStorage.getItem('wiKind');if(k==='big'||k==='bird')return k}catch(e){}return kind};
// Spring turkey picked there: it has the waterfowl hours in its season, and deer hours on any other day (HP9). Read together with kind.
const turkNow=()=>{try{return localStorage.getItem('wiKind')==='bird'&&localStorage.getItem('wiMode')==='turkey'}catch(e){return false}};let turk=turkNow();
__SHARED__
const $=id=>document.getElementById(id);
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
const KINDS={big:'Deer, bear, small game & fall turkey',bird:'Waterfowl & spring turkey'};

// ---- Map data (card mbC1) ----
// manifest.json (v1 or v2) is read fresh (no-store) on each open, the stored copy offline; it lists the counties with land
// data and their files. Tiles are read straight from the county files on our own domain with HTTP range requests
// (pmtiles FetchSource), so the first screen needs a small part of a county instead of all of it. "Save this county"
// downloads a county's files whole (size + sha256 checked against the manifest) into IndexedDB (db wiMap, store files:
// {file, version = sha256, blob, fetched}) for offline use; saved files are read first. If range requests don't work
// (the iOS app when CORS or the host refuses them), the page falls back to whole files: the county in view is
// downloaded like before. The iOS app and local previews read the live site.
const LIVE='https://wishootinghours.com/map/data/';
const DATA=location.protocol==='capacitor:'||/^(localhost|127\.0\.0\.1)$/.test(location.hostname)?LIVE:new URL('data/',location.href).href;
// Version 2 adds the store sections (NA5b: owner names saved for a map area, {sec, run, built, refreshed, names, tok}).
const idb=()=>new Promise((ok,no)=>{const r=indexedDB.open('wiMap',2);r.onupgradeneeded=()=>{const d=r.result;
    if(!d.objectStoreNames.contains('files'))d.createObjectStore('files',{keyPath:'file'});if(!d.objectStoreNames.contains('sections'))d.createObjectStore('sections',{keyPath:'sec'})};
  r.onblocked=()=>no(new Error('blocked'));r.onsuccess=()=>{r.result.onversionchange=()=>r.result.close();ok(r.result)};r.onerror=()=>no(r.error)});
// MP2: the phone's storage can stay silent (a full or busy device, a known iPhone fault), and a Save, a Remove or the map's start would wait for good. Every
// read and write has a limit; one that ran out is taken back and fails as "idb stuck", and until something answers again the next
// ones wait less; full: a downloaded file's write and the saved owner names (whose storage counts as unreadable, and is emptied, when a read fails) always get the long wait.
const WAIT={read:3e4,write:12e4,again:5e3,est:5e3,open:8e3};let STUCK=false;
// f after ms, unless called off. A phone that slept runs its timers late and all at once: then the whole wait starts again.
const limit=(f,ms)=>{let h=0;const go=()=>{const at=Date.now()+ms;h=setTimeout(()=>{if(Date.now()-at>5e3)go();else f()},ms)};go();return ()=>clearTimeout(h)};
const within=(p,ms)=>new Promise((ok,no)=>{const off=limit(()=>no(new Error('late')),ms);p.then(v=>{off();ok(v)},e=>{off();no(e)})});
// A request's error (e.g. a QuotaExceededError on put in WebKit / Firefox) bubbles to onerror while t.error is still null:
// reject with the request's error, never with null (SV1).
const slowDb=e=>!!e&&/^idb (stuck|unread)$/.test(e.message);
const tx=(db,mode,fn,st='files',full)=>new Promise((yes,nay)=>{const t=db.transaction(st,mode),r=fn(t.objectStore(st));let off=()=>{};const ok=v=>{off();STUCK=false;yes(v)},no=e=>{off();nay(e)};
  off=limit(()=>{STUCK=true;nay(new Error('idb stuck'));try{t.abort()}catch(x){}},full?WAIT.write:STUCK?WAIT.again:mode==='readonly'?WAIT.read:WAIT.write);
  t.oncomplete=()=>ok(r?r.result:undefined);t.onerror=e=>no((e&&e.target&&e.target.error)||t.error||new Error('idb'));t.onabort=()=>no(t.error||new Error('idb abort'))});
const stx=(db,mode,fn)=>tx(db,mode,fn,'sections',true);
const hex=b=>[...new Uint8Array(b)].map(x=>x.toString(16).padStart(2,'0')).join('');
const MB=n=>(n/1e6).toFixed(1)+' MB';
// MP2: opening the map never waits for good. man / kept: the list of counties, without and with a saved county to show meanwhile; file: a
// saved county's update with nothing coming in, all: all of them together (then the copy that is here is shown); say: when the page says it is still at it.
const OPEN={man:6e4,kept:15e3,file:15e3,all:3e4,say:8e3};
// Opening it has a limit too (WAIT.open), and so has its first answer; else null, and this open goes on without it: nothing saved is read, changed, downloaded again or deleted.
// DBSLOW: it is there but didn't answer (a browser without it is not slow). A storage that opens later is closed again.
let DBSLOW=false;const SLOWDB='this device’s storage didn’t open; reload the page and try again';
async function openDb(){let late=false,d=null;DBSLOW=false;const p=idb();p.then(x=>{if(late)x.close()},()=>{});
  try{d=await within(p,WAIT.open);await within(tx(d,'readonly',s=>s.count()),WAIT.open);return d}
  catch(e){late=true;DBSLOW=!!d||!!e&&e.message==='late';console.warn('Saved maps not opened:',e&&(e.name+' '+e.message));if(d)try{d.close()}catch(x){}return null}}
// The page's first read takes the request the head has already made (wiEarly), once. The whole read, answer and body, has the one limit (within), whoever asked, and what is late is
// also ended. One that fails while the page waits for it is the page's own failure: straight to the kept copy, not a second wait. A head
// script that didn't run is no early answer.
async function manifest(db){const w=typeof wiEarly==='undefined'?null:wiEarly,ac=new AbortController(),early=!!w&&!w.bad&&Math.abs(Date.now()-w.at)<3e4;if(w)wiEarly=null;
  // FIRST (MW2): no manifest was kept here when the page opened. Asked before this open's own is written; no storage, or one that fails (full: it would never keep one), is no first visit.
  // done: the write failed or was given up (WAIT.open), and a count that answers after that says nothing.
  let done=false;FIRST=false;if(db)tx(db,'readonly',s=>s.count('manifest.json')).then(n=>{FIRST=!done&&n===0},()=>{});
  const ask=async()=>{const r=await fetch(DATA+'manifest.json',{cache:'no-store',signal:ac.signal});if(!r.ok)throw new Error('manifest '+r.status);return r.text()};
  try{const text=await within(early?w.text:ask(),db&&savedSet().size?OPEN.kept:OPEN.man).catch(e=>{ac.abort(e);if(w)w.off(e);throw e});
    const m=JSON.parse(text);
    if(db)await within(tx(db,'readwrite',s=>s.put({file:'manifest.json',version:'',blob:new Blob([text]),fetched:Date.now()})),WAIT.open).catch(()=>{FIRST=false;done=true});
    m.fresh=true;return m}
  catch(e){const have=db&&await tx(db,'readonly',s=>s.get('manifest.json')).catch(x=>{if(slowDb(x))DBSLOW=true;return null});if(have)return JSON.parse(await have.blob.text());throw e}
}
// stall (LY4c, Save only: SAVE_STALL): the download stops ("stall") after that many ms with no progress (no answer, no
// chunk); its timer restarts on every chunk, and the fetch is aborted, so a hung Save ends in its "Check your signal" line.
// The abort carries the stall error as its reason (SV2), so the fetch and the body read reject with it, not an AbortError.
// keep (SV1, Save only): an object; the write is not swallowed and the record is read back (version + size). If the device
// didn't keep the file, keep.err is set (the first such error: a QuotaExceededError, 'nodb' with no IndexedDB, 'readback')
// and the downloaded file is still returned, for this open only. Without keep the write is best-effort, as before.
// keep.db: the files returned from the device's own record. keep.stale (the start-up refresh of saved counties only): when
// a newer version can't be downloaded and checked, the device's older record is returned (keep.old, keep.oldf), so an
// offline open still shows the saved county; never for a record of the same version (a wrong size is broken, not older)
// or one that doesn't start like a PMTiles archive.
// keep.until (the start-up refresh): a download still going then is given up, as a stall is.
// An older record is used only if it still starts like a PMTiles v3 archive (cheap: its first 7 bytes).
const pmMagic=async b=>{try{return new TextDecoder().decode(await b.slice(0,7).arrayBuffer())==='PMTiles'}catch(e){return false}};
async function getFile(db,name,info,onp,url,stall,keep){
  // A saved county is never downloaded again because the phone was slow to hand it over ("idb unread"): not at open (keep.open), not in a Save.
  let slow=false;const have=db&&await tx(db,'readonly',s=>s.get(name)).catch(e=>{slow=slowDb(e);return null});if(slow&&(keep&&keep.open||savedFile(name)))throw new Error('idb unread');
  const own=()=>{(keep.db||(keep.db=new Set())).add(name);return have.blob};
  // OFF1 keep.redo (Save / Update only): a file whose saved copy couldn't be read this open is downloaded again, even
  // though its record has the right version and size.
  if(have&&have.version===info.sha256&&(!keep||have.blob&&have.blob.size===info.bytes)&&!(keep&&keep.redo&&keep.redo.has(name)))return keep?own():have.blob;
  const ac=stall?new AbortController():null;let tm=()=>{},rd=null;
  const stop=ac?new Promise((_,no)=>ac.signal.addEventListener('abort',()=>no(ac.signal.reason||new Error(name+' stall')))):null;if(stop)stop.catch(()=>{});
  const arm=()=>{if(ac){tm();tm=limit(()=>ac.abort(new Error(name+' stall')),stall)}},w=p=>stop?Promise.race([p,stop]):p;
  const parts=[];let got=0,blob;
  const over=()=>{if(keep&&keep.until&&Date.now()>keep.until){const e=new Error(name+' late');if(ac)ac.abort(e);throw e}};
  try{over();arm();const r=await w(fetch(url||DATA+name,ac?{cache:'no-store',signal:ac.signal}:{cache:'no-store'}));if(!r.ok)throw new Error(name+' '+r.status);
    if(r.body&&r.body.getReader){rd=r.body.getReader();for(;;){arm();const {done,value}=await w(rd.read());if(done)break;over();parts.push(value);got+=value.length;onp(got)}}
    else parts.push(await w(r.arrayBuffer()));
    blob=new Blob(parts);
    if(blob.size!==info.bytes)throw new Error(name+' size');
    if(window.crypto&&crypto.subtle&&hex(await crypto.subtle.digest('SHA-256',await blob.arrayBuffer()))!==info.sha256)throw new Error(name+' checksum')}
  catch(e){if(rd&&ac&&ac.signal.aborted)try{rd.cancel().catch(()=>{})}catch(x){}
    if(keep&&keep.stale&&have&&have.blob&&have.version!==info.sha256&&await pmMagic(have.blob)){keep.old=true;(keep.oldf||(keep.oldf=new Set())).add(name);
      console.warn('Saved map: an older copy kept:',e&&e.name);return own()}
    throw e}
  finally{tm()}
  const rec={file:name,version:info.sha256,blob,fetched:Date.now()};
  if(!keep){if(db)await tx(db,'readwrite',s=>s.put(rec)).catch(()=>{});return blob}
  try{if(!db)throw new Error('nodb');await tx(db,'readwrite',s=>s.put(rec),'files',true);const back=await tx(db,'readonly',s=>s.get(name));
    if(!back||back.version!==info.sha256||!back.blob||back.blob.size!==info.bytes)throw new Error('readback')}
  catch(e){if(!keep.err)keep.err=e||new Error('write')}
  return blob;
}
let MAN=null,DB=null,RANGE=false,GEN=0;
const PACKS=new Map(),REMOTE=new Map();
// SV1: saved counties whose saved copy isn't current on this device (a refresh not kept, or an older copy in use);
// OLDF: file -> county for the older copies in use (wiTile logs once per county when one can't be read: OLDW);
// NEEDSAID: the not-up-to-date line start() said, kept in front of a later Topo removal message (withNeed).
// SLOWC: saved counties the phone was too slow to hand over at this open: still saved, so nothing calls them missing. SLOWALL: it couldn't even say which ones are saved.
const SLOWC=new Set();let SLOWALL=false;
const slowC=c=>!!c&&(SLOWALL||SLOWC.has(c.fips)),slowLead=(n,all)=>`${all?'Any':'Your'} saved ${n} County map couldn’t be opened on this device`,SLOWLOAD='Reload the page to try again.';
const savedFile=f=>!!MAN&&(MAN.counties||[]).some(c=>[c.base,c.overlays,c.own].includes(f)&&savedSet().has(c.fips));
const NEEDUP=new Set(),OLDF=new Map(),OLDW=new Set();let NEEDSAID='';
const withNeed=t=>{const m=$('mstat').textContent;return NEEDSAID&&m.endsWith(NEEDSAID)?m+' '+t:t};
// A county has land data when the manifest lists its base and overlays files (v1 manifests have no status).
const hasData=c=>!!(c&&c.base&&c.overlays&&c.status!=='none');
// NA7bc: a county's owner names come only from the names API, and only while its manifest entry has api: 1 (the field the
// kill switch, the S3 scrub and every restore clear). Its ownership file (lines + label points) is used only with it.
const apiOn=c=>!!c&&c.api===1;
const filesOf=c=>[c.base,c.overlays,...(apiOn(c)&&c.own?[c.own]:[])].filter(f=>f&&MAN.files[f]);
// No names file is ever downloaded or saved (NA7bc): names come from lookups and saved map areas.
const namesOf=c=>'';
const sizeOf=c=>filesOf(c).reduce((a,f)=>a+MAN.files[f].bytes,0)+(namesOf(c)?MAN.files[c.names].bytes:0);
// Saved counties (FIPS codes; localStorage wiMapSaved). Never set before = the old whole-file map: keep what's saved.
const savedSet=()=>{try{return new Set(JSON.parse(localStorage.getItem('wiMapSaved')||'[]'))}catch(e){return new Set()}};
// Returns the write's error (null when written); Remove and the first-run migration ignore it. Save also reads the list
// back (savedSet) before it says "saved", and names the error's cause (SV1).
const setSaved=s=>{try{localStorage.setItem('wiMapSaved',JSON.stringify([...s]));return null}catch(e){return e||new Error('ls')}};
// QC2: a county's names file stays in IndexedDB only while that county is saved; streamed counties keep names in memory.
const keepNames=c=>savedSet().has(c.fips);
// QC1: the status line when the map opens from saved counties without range streaming (offline, or a host without ranges).
const savedMsg=(names,fresh)=>(fresh?'Showing':'Offline: showing')+' your '+(names.length===1?`saved ${names[0]} County map.`:
  names.length===2?`saved ${names[0]} and ${names[1]} County maps.`:`${names.length} saved county maps.`);
// OFF1: without range reads only saved counties show land. When the middle of the map is in a county with land data that
// isn't on this device, the status line says so instead of "showing your saved … map" (which read as covering the view).
const offMsg=(n,names,fresh,slow)=>slow?`${slowLead(n,SLOWALL)}, so its land isn’t shown. ${SLOWLOAD}`:(fresh?`${n} County isn’t downloaded on this device, so its land isn’t shown. ${RANGEBACK&&onLine()?'Reload the map to see it, or download':'Download'} it from Save offline in Tools.`
  :`Offline: ${n} County isn’t saved on this device, so its land isn’t shown.`+(names.length===1?` Your saved ${names[0]} County map still works.`
    :names.length===2?` Your saved ${names[0]} and ${names[1]} County maps still work.`:names.length?` Your ${names.length} saved county maps still work.`:''));
// Only from PZ in (closer out, several counties are in view and the saved one may be among them).
// OFFLEAD: the saved / not-saved line this page last put at the start of #mstat ('' = none, or another message replaced
// it). While the status starts with it, offNote swaps it and keeps the text after it (NEEDSAID, a Topo note). Any other
// message (a Save or Remove line, the first open's download) is replaced by the not-saved line only when the map's center
// has just moved into such a county (OFFCN: the last center county + zoom side), never during a Save (SAVING), and is never
// replaced by the saved line. start() sets OFFLEAD from the status text. A county too slow to open is not said in front of start()'s own line about it (slowMsg).
let OFFLEAD='',OFFCN=null;
function offNote(){if(RANGE||!map||!MAN)return;const m=$('mstat').textContent,mine=!!OFFLEAD&&m.startsWith(OFFLEAD);if(!mine)OFFLEAD='';
  const ce=map.getCenter(),n=countyAt(ce.lat,ce.lng),near=map.getZoom()>=PZ,key=n+'|'+near,moved=key!==OFFCN;OFFCN=key;
  const c=near&&MAN.counties.find(x=>hasData(x)&&x.name===n),names=MAN.counties.filter(x=>hasData(x)&&PACKS.has(x.overlays)).map(x=>x.name),
    un=!!c&&!PACKS.has(c.overlays)&&!(mine&&slowC(c)&&m.includes(SLOWLOAD,OFFLEAD.length));
  if(mine){const lead=un?offMsg(n,names,MAN.fresh,slowC(c)):names.length?savedMsg(names,MAN.fresh):OFFLEAD;if(lead!==OFFLEAD){say(lead+m.slice(OFFLEAD.length));OFFLEAD=lead}}
  else if(un&&moved&&!SAVING){OFFLEAD=offMsg(n,names,MAN.fresh,slowC(c));say(OFFLEAD)}}
const needMsg=n=>n.length===1?`Your saved ${n[0]} County map isn’t up to date on this device. Update it from Save offline in Tools.`
  :`${n.length} of your saved county maps aren’t up to date on this device. Update them from Save offline in Tools.`;
// The same in the status line. n: their names (none: which ones are saved couldn't be read); part: the land did open, not all of the rest (the property lines).
const slowMsg=(n,part)=>part?`Your saved ${n.length===1?n[0]+' County map':'county maps'} couldn’t all be opened on this device: property lines may be missing. ${SLOWLOAD}`
  :!n.length?`Any map saved on this device couldn’t be opened. ${SLOWLOAD}`:n.length===1?`${slowLead(n[0])}. ${SLOWLOAD}`:`${n.length} of your saved county maps couldn’t be opened on this device. ${SLOWLOAD}`;
// A piece of a file from our server: the library's own read, that also notes when data last came in (MOVED: for a tile, by its caller's signal; MOVEH: for a file's header and
// directories, which the library reads under a signal of its own). Anything but a plain piece of the same file (another ETag, a whole file, 416) is left to the library's read.
const MOVED=new WeakMap(),clock=()=>performance.now();let MOVEH=0;
async function rangeRead(s,own,at,n,sig,tag){const on=()=>{if(sig&&MOVED.has(sig))MOVED.set(sig,clock());else MOVEH=clock()},
    r=await fetch(s.url,{signal:sig,cache:s.mustReload?'reload':s.chromeWindowsNoCache?'no-store':'default',headers:new Headers({range:`bytes=${at}-${at+n-1}`})});on();
  let e=r.headers.get('Etag');if(e&&e.startsWith('W/'))e=null;if(r.status===206)PIECED=true;
  if(r.status>=300&&r.status!==416)throw new Error('Bad response code: '+r.status);
  if(r.status!==206||tag&&e&&e!==tag||!r.body){if(r.body)r.body.cancel().catch(()=>{});return own(at,n,sig,tag)}
  const b=[],rd=r.body.getReader();let len=0,i=0;for(let c;!(c=await rd.read()).done;){b.push(c.value);len+=c.value.length;on()}
  const all=new Uint8Array(len);for(const c of b){all.set(c,i);i+=c.length}
  return {data:all.buffer,etag:e||undefined,cacheControl:r.headers.get('Cache-Control')||undefined,expires:r.headers.get('Expires')||undefined}}
// p, given up only when nothing has come in for ms: a slow line that moves is waited for. A timer that comes late (the device slept) starts the wait over.
const quiet=(p,sig,ms)=>new Promise((ok,no)=>{let t=clock(),h=0,due=Infinity;const go=()=>{if(clock()-due>5e3)t=clock();const left=Math.max(t,MOVEH,MOVED.get(sig)||0)+ms-clock();if(left<=0)no(new Error('quiet'));else{due=clock()+left+5;h=setTimeout(go,left+5)}};go();
  p.then(v=>{clearTimeout(h);ok(v)},e=>{clearTimeout(h);no(e)})});
// MW2: a file read piece by piece from our server. Each piece has an address of its own (&r=<start>-<length>; the server ignores it): Chrome lets only one
// request at a time through to one address, so 12 pieces of one file took 7.2 s on a slow line and 1.8 s this way (qa, Dec 23). The library still sees one
// file (getKey, and one ETag for all its pieces); once the file has changed under it (mustReload), every piece is read past the browser's cache.
// Not in the iPhone app (inShell): its page isn't on our domain, so WebKit may ask the server's permission once per address (a second request per piece). Untested there.
// The first screen of a first visit (FIRST) in order: the middle of the screen (its base map, land and property lines: what a hunter looks at and taps), then the rest of the base
// map, then the rest of the land and lines. With every piece at once they shared the line and all came late (qa, Dec 23, to the end of the base map and to the answer of a tap: 14.3 s
// and 14.8 s, in order 10.6 s and 9.5 s). MapLibre asks for the tiles nearest the middle first, so the first tile asked of each source is the middle one (turn, from lostTile, for tiles above the low
// zooms). Only a tile's own piece over 16 KB waits, never a file's header or its lists (they come without the tile's signal), and ORDER_MS at most from the first tile; then the
// order is over for good. A later visit has most of it in the browser's cache, where waiting only made the answer later: no order.
let FIRST=false,ORDER=null;const TURN=new WeakMap(),ORDER_MS=4000;
// Tells a tile (its source k, its request's signal) its place; the caller calls what it gives back once the tile is in, failed or was dropped.
function turn(k,sig){if(!FIRST)return ()=>{};
  if(!ORDER){const gate=()=>{let go;const p=new Promise(r=>go=r);return {p,go,n:0}};ORDER={mid:gate(),base:gate(),seen:new Set()};setTimeout(orderEnd,ORDER_MS)}
  const o=ORDER,g=!o.seen.has(k)?o.mid:k==='base'?o.base:null;o.seen.add(k);if(g)g.n++;
  if(g!==o.mid)TURN.set(sig,g?o.mid.p:Promise.all([o.mid.p,o.base.p]));
  return ()=>{if(g)g.n--;if(!o.mid.n){o.mid.go();if(!o.base.n)orderEnd()}}}
function orderEnd(){FIRST=false;ORDER.mid.go();ORDER.base.go()}
// ours: a file of the map itself (remote), read by rangeRead, in the app too (there on the plain address); photos and heights by the library.
function streamed(url,ours){const pm=new pmtiles.PMTiles(url),s=pm.source,app=inShell();if(!s||!s.getBytes||app&&!ours)return pm;
  if(ours){const zxy=pm.getZxy.bind(pm);pm.getZxy=(z,x,y,sig)=>{if(sig&&!MOVED.has(sig))MOVED.set(sig,0);return zxy(z,x,y,sig)}}
  if(app){const own=s.getBytes.bind(s);s.getBytes=(...a)=>rangeRead(s,own,...a);return pm}
  s.getBytes=(at,n,sig,tag)=>{const go=()=>{const p=new pmtiles.FetchSource(url+(url.includes('?')?'&':'?')+'r='+at+'-'+n),own=p.getBytes.bind(p);
    p.mustReload=s.mustReload;return (ours?rangeRead(p,own,at,n,sig,tag):own(at,n,sig,tag)).catch(e=>{if(p.mustReload)s.mustReload=true;throw e})};
    const w=n>16384&&sig&&TURN.get(sig);return w?w.then(go):go()};return pm}
function remote(f){if(!REMOTE.has(f))REMOTE.set(f,streamed(DATA+f+'?v='+String(MAN.files[f].sha256||'').slice(0,12),true));return REMOTE.get(f)}
// Range streaming works here? (the host answers a range request for the start of a county file). No: whole files.
// PIECED: a part of a file came from our server on this open (rangeRead, from the answer's first line: on a slow line the rest can take long; pieceCheck in pieces.js).
// PROBEWHY: why the last probe that asked got no answer (the error's name only; '' = it answered or asked nothing).
let PROBEWHY='',PIECED=false;
async function probeRange(){PROBEWHY='';const c=MAN.counties.find(hasData);if(!c||!MAN.fresh)return false;
  try{await Promise.race([remote(c.overlays).getHeader(),new Promise((_,no)=>setTimeout(()=>no(Object.assign(new Error('timeout'),{name:'TimeoutError'})),8000))]);return true}
  catch(e){PROBEWHY=e&&e.name||'Error';if(!RANGE)REMOTE.clear();return false}}   // !RANGE: a late re-probe never drops the files a streaming map has open
// OFF1c: the pmtiles library keeps a failed header (or directory) read for the life of its PMTiles object, so every later
// read of that file failed at once with no request (QA Dec 10: "Try again" could never recover a county whose first read
// failed). After a read that failed for any reason but an abort (the map moved on: nothing is kept for those), the
// file's streamed object goes and the next read opens a new one; a saved copy gets a new object over the same blob. Only
// the object that failed (pm): a newer one that another tile already opened stays.
function reopen(f,pm,e){if(e&&e.name==='AbortError')return;if(REMOTE.get(f)===pm)REMOTE.delete(f);else if(PACKS.get(f)===pm&&pm.source)PACKS.set(f,new pmtiles.PMTiles(pm.source))}
// OFF1c: the map opened with a fresh manifest but without range reads (RANGE false: the probe failed in a signal gap, or
// the host has none), so only downloaded counties show. When the browser says the connection is back, the probe runs
// again (reprobe, one at a time: PROBING); if it answers, RANGEBACK: the "isn't downloaded" lines also offer "Reload the map"
// (a reload streams every county). RANGE is set by start() (a fresh manifest: the map opens as if parts of files work, SPD2) and turned off by
// noPieces (pieces.js) when they don't, never turned on later: the Save paths, the status lines and Topo's source were all built without it. start() clears RANGEBACK; a probe that outlives its manifest sets nothing.
// On the device's own manifest (opened offline) probeRange asks nothing: "Reload the map" is already offered there.
// The first request after a reconnect often fails, and no second online event comes: the probe also runs after a map
// move, at most once per PROBE_MS (PROBET = the last try; the online event isn't held back by it). When it answers, an
// open "isn't downloaded" land block is drawn again (landRedraw: that block only, never the whole panel), so its Reload
// button is there without another tap.
// It stops: never in the iOS app's shell (inShell; the review brief: range reads fail from capacitor://localhost, so
// every try is a wasted request. docs/layers.md records a 206 there on Dec 9: to confirm on a device, and if they answer
// drop inShell() here), and elsewhere after PROBE_MAX tries that asked and got no answer (PROBEN; a host without range
// reads never answers) until start() runs again (Retry or a reload). No try is made, or counted, while the browser says
// it is offline (navigator.onLine false), so a walk with no signal doesn't use the tries up. Each distinct cause
// is logged once (PROBEW, the error's name only), and the stop once. The status line and the land block each have their
// own try: a throw there is logged as what it is, and the probe's answer stands.
const inShell=()=>typeof location!=='undefined'&&location.protocol==='capacitor:';
let PROBET=0,PROBE_MS=6e4,PROBEN=0,PROBE_MAX=5;const PROBEW=new Set();
async function reprobe(now){if(inShell()||RANGE||RANGEBACK||PROBING||PROBEN>=PROBE_MAX||!MAN||!onLine()||now!==true&&Date.now()-PROBET<PROBE_MS)return;PROBING=true;PROBET=Date.now();const m=MAN;let ok=false,why='';
  try{ok=await probeRange();why=PROBEWHY}catch(e){why=e&&e.name||'Error'}finally{PROBING=false}
  if(m!==MAN||RANGE)return;
  if(!ok){if(why){PROBEN++;if(!PROBEW.has(why)){PROBEW.add(why);console.warn('Land map: range reads still not answering:',why)}
    if(PROBEN===PROBE_MAX)console.warn('Land map: range reads not checked again until the map is reloaded ('+PROBEN+' tries)')}return}
  RANGEBACK=true;
  try{offNote()}catch(e){console.warn('Land map: status line not updated after range reads came back:',e&&e.name)}
  try{landRedraw()}catch(e){console.warn('Land map: open land block not redrawn after range reads came back:',e&&e.name)}}
// keep (SV1, Save only): see getFile; with keep.stop the first file the device didn't keep ends it (throws keep.err), and
// with no IndexedDB nothing is downloaded. keep.stale applies only to the base and overlays files (allow-list: never an
// older ownership file or any other file).
async function openPacks(c,onp,stall,keep){const fs=filesOf(c),done={};if(keep&&keep.stop&&!DB)throw keep.err=new Error('nodb');
  if(keep&&!keep.stale)keep.redo=OVF;   // OFF1: a Save or Update replaces a copy that couldn't be read (never the start-up refresh)
  for(const f of fs){const k=keep&&keep.stale&&f!==c.base&&f!==c.overlays?Object.assign({},keep,{stale:false}):keep;   // keep.open goes along: a slow one is not downloaded again either
    const blob=await getFile(DB,f,MAN.files[f],n=>{done[f]=n;if(onp)onp(Object.values(done).reduce((a,b)=>a+b,0))},undefined,stall,k);
    if(k!==keep){if(k.err&&!keep.err)keep.err=k.err;if(k.db)keep.db=k.db}
    PACKS.set(f,new pmtiles.PMTiles(new pmtiles.FileSource(new File([blob],f))));if(keep&&keep.err&&keep.stop)throw keep.err}}
// OFF1: which land (overlay) tiles were really read, per county: OVOK / OVBAD = county FIPS -> Set of 'z/x/y'. wiTile marks
// each county file it asked for a land tile: read (a tile, or the file's answer that it has none there) or failed. A county
// that was skipped (not saved and no range reads) is never marked, and an aborted read marks nothing. landState() reads
// these, so an empty tile from a county whose file wasn't read never counts as "nothing here". Cleared by start().
// The marks belong to one tile generation (OVG = the ?g= of the tile URLs they came from): a read for a newer generation
// starts them over, a late read for an older one is dropped, and landState counts them only while OVG is the current GEN,
// so nothing read before a retile() (a county saved, removed or updated; Try again) answers for the tiles asked after it.
// MapLibre asks again only for the tiles in view that aren't mid-load at a retile: a tile whose old-URL load is still
// running keeps that read and is never asked for at the new ?g=, so it is on the map with no current mark ('wait' with
// the source loaded). landAt heals that itself: one ovRetile() per tap, then the spot is done again on idle.
// ovForget(c): a removed county's marks go with its land file, whatever the generation. A Save that wasn't kept
// (dropUnkept) forgets nothing: it takes back only the packs that Save added. With range reads, a tile panned in during
// the download that read from such a pack holds what the county's file on our domain holds, so its mark stays true;
// without them (the download-failure path also runs then) landState says 'unsaved' before it reads any mark.
// OVF: files whose saved copy couldn't be read this open (the range fallback below); a Save / Update downloads them
// again (getFile keep.redo), and a kept Save or a Remove takes them off.
// A read that fails is logged once per file (OVW), by error name only. ovBadTile: a land tile that was read but couldn't
// be used (the merge threw, or MapLibre reported an error for it) is no answer for any county in it.
// OVOLD (LINE1): 'county/z/x/y' of the parts that failed. When one comes back it is marked as read a moment before the map draws it, and until then the tile there is
// still the one without that county: landState says 'wait' until the source is loaded. Kept through a retile, whose old tiles stay on the map too.
const OVOK=new Map(),OVBAD=new Map(),OVW=new Set(),OVF=new Set(),TILEZ=15;let OVG=-1;const OVOLD=new Set();
// OFF1c: BASEW: saved base files whose low-zoom read failure was logged; BADSAID: saved counties whose unreadable copy
// was said in the status line (both cleared by start(); BADSAID also by a kept Save or a Remove of that county).
const BASEW=new Set(),BADSAID=new Set();
// Not during a Save (its progress line would replace it at the next step: the menu's "not up to date" and the console
// line still say it, and that county's next unreadable read after the Save says it), and only for a county in the saved list (a Save's
// own half-downloaded copy is not "your saved map").
// The line joins the status line's kept parts: it is (or extends) NEEDSAID, which a later Topo removal message keeps in
// front of itself (withNeed), and while a Topo fallback note is the status (DEMSAID) that note's own bookkeeping follows
// the new text, so it still leaves when Topo loads again and this line stays (DEMSB).
// OFF1d (slow): a saved copy whose read was given up (it stalled) gets its own sentence, once per county the same way;
// nothing is marked or offered for Update, since the copy may be fine.
function badSay(c,slow){if(SAVING||BADSAID.has(c.fips)||!savedSet().has(c.fips))return;BADSAID.add(c.fips);const m=$('mstat').textContent,dem=!!DEMSAID&&m===DEMSAID,
    t=slow?`Your saved ${c.name} County map is slow to open on this device, so it needs your connection for now.`:`Your saved ${c.name} County map couldn’t be read on this device, so it needs your connection. Update it from Save offline in Tools.`;
  NEEDSAID=NEEDSAID&&m.endsWith(NEEDSAID)?NEEDSAID+' '+t:t;say((m?m+' ':'')+t);if(dem){DEMSAID=$('mstat').textContent;DEMSB=(DEMSB?DEMSB+' ':'')+t}}
const ovMark=(g,fips,key,ok)=>{if(g<OVG)return;if(g>OVG){OVOK.clear();OVBAD.clear();OVG=g}const a=ok?OVOK:OVBAD,b=ok?OVBAD:OVOK;if(!a.has(fips))a.set(fips,new Set());a.get(fips).add(key);if(b.has(fips))b.get(fips).delete(key);if(!ok)OVOLD.add(fips+'/'+key)};
const ovForget=c=>{OVOK.delete(c.fips);OVBAD.delete(c.fips)};
function ovBadTile(g,z,x,y){if(!MAN)return;const bb=tileBox(z,x,y);for(const c of MAN.counties)if(hasData(c)&&c.bbox&&meets(c.bbox,bb))ovMark(g,c.fips,z+'/'+x+'/'+y,false)}
// MapLibre's error event for a land tile (a tile the worker couldn't parse): marked for the current generation.
// Only while the marks are the current generation's (an error that arrives after a retile belongs to a tile that's gone).
function ovErr(e){const id=e&&e.sourceId==='ov'&&e.tile&&e.tile.tileID&&e.tile.tileID.canonical;if(id&&Number.isInteger(id.z)&&OVG===GEN)ovBadTile(GEN,id.z,id.x,id.y)}
// One tile for MapLibre (protocol wi://base|ov|own/z/x/y): from every county with data whose box meets the tile, a saved
// file first, else a range read (when streaming works). Base tiles are the same in every county file (one planet build):
// the first one wins. Overlay / ownership tiles across a county line are merged (mergeMVT).
// SW-Z: while streaming, base and land tiles up to the manifest's low.max (z9) come from the two statewide low-zoom
// archives (built from every county file in the assemble job) instead of one range read per county in view; county files
// from z10 up, without streaming, and for a minute after a low read fails or takes over LOW_MS (LOWBAD = when). A saved
// county's base tile is read from the device first (base tiles are whole; a saved county's land is only its own part).
let LOWBAD=0,LOW_MS=6000;
const lowOf=m=>{const l=m&&m.low;return l&&typeof l==='object'&&Number.isInteger(l.max)&&l.max>=7&&l.max<PZ&&m.files&&m.files[l.base]&&m.files[l.overlays]?l:null};
const tileUrl=k=>`wi://${k}/{z}/{x}/{y}?g=${GEN}`;
const tileBox=(z,x,y)=>{const n=2**z,lon=v=>v/n*360-180,lat=v=>Math.atan(Math.sinh(Math.PI*(1-2*v/n)))*180/Math.PI;return [lon(x),lat(y+1),lon(x+1),lat(y)]};
const meets=(a,b)=>a[0]<=b[2]&&b[0]<=a[2]&&a[1]<=b[3]&&b[1]<=a[3];
// p.note (a test read, lostTry): what was read goes there ([county, read]) and not into the marks; the map's own request takes both over.
async function wiTile(p,ac){if(/^wi:\/\/dem\//.test(p.url))return demFetch(p,ac);if(/^wi:\/\/photo/.test(p.url))return satFetch(p,ac);
  const m=/^wi:\/\/(base|ov|own)\/(\d+)\/(\d+)\/(\d+)/.exec(p.url);if(!m||!MAN)return {data:new Uint8Array(0)};
  const gm=/[?&]g=(\d+)/.exec(p.url),g=gm?+gm[1]:-1,rd=[];let gave=null;
  const k=m[1],z=+m[2],x=+m[3],y=+m[4],bb=tileBox(z,x,y),got=[],bad=[],mark=(f,ok)=>{if(p.note)p.note.push([f,ok]);else ovMark(g,f,z+'/'+x+'/'+y,ok)},lo=k!=='own'&&RANGE&&Date.now()-LOWBAD>6e4?lowOf(MAN):null;
  const sb=k==='base'&&lo&&z<=lo.max&&MAN.counties.find(c=>hasData(c)&&c.bbox&&meets(c.bbox,bb)&&PACKS.has(c.base));
  // OFF1c: a saved base copy that can't be read at a low zoom is logged once per file (BASEW, error name only); the tile
  // then comes from the statewide file below.
  if(sb){const pm=PACKS.get(sb.base);try{await inTime(pm);const r=await pm.getZxy(z,x,y,ac&&ac.signal);if(r&&r.data)return {data:new Uint8Array(r.data)}}catch(e){if(ac&&ac.signal&&ac.signal.aborted)throw e;reopen(sb.base,pm,e);
    if(!BASEW.has(sb.base)){BASEW.add(sb.base);console.warn('Saved map: a saved base map copy can’t be read at a low zoom; reading the statewide file instead:',e&&e.name)}}}
  // OFF1c: the read's own failure reopens the file (also one that ends after the LOW_MS race gave up on it).
  if(lo&&z<=lo.max)try{let to;const lf=k==='base'?lo.base:lo.overlays,lp=remote(lf),rp=lp.getZxy(z,x,y,ac&&ac.signal);rp.catch(e=>reopen(lf,lp,e));
    const r=await Promise.race([rp,new Promise((_,no)=>{to=setTimeout(()=>no(new Error('slow')),LOW_MS)})]).finally(()=>clearTimeout(to));
    return {data:r&&r.data?new Uint8Array(r.data):new Uint8Array(0)}}
    catch(e){if(ac&&ac.signal&&ac.signal.aborted)throw e;LOWBAD=Date.now()}
  for(const c of MAN.counties){if(!hasData(c)||!c.bbox||!meets(c.bbox,bb))continue;
    const f=k==='base'?c.base:k==='ov'?c.overlays:(apiOn(c)&&c.own);if(!f||!MAN.files[f])continue;
    const pm=PACKS.get(f)||(RANGE?remote(f):null);if(!pm)continue;let r,err=null;
    try{await inTime(pm);r=await pm.getZxy(z,x,y,ac&&ac.signal)}
    catch(e){reopen(f,pm,e);if(ac&&ac.signal&&ac.signal.aborted)throw e;err=e||new Error('read');const o=PACKS.has(f)&&OLDF.get(f);
      if(o&&!OLDW.has(o)){OLDW.add(o);console.warn('Saved map: an older saved copy can’t be read:',e&&e.name)}
      // OFF1: a saved copy that can't be read: the county's file on our own domain instead, while range reads work. The
      // first time per file (until a kept Save or a Remove) it is logged (error name only) and the county is marked not
      // up to date (NEEDUP: the menu offers Update, which downloads that file again), so the broken copy isn't hidden
      // until the next time there is no signal. OFF1c: and said once per county in the status line (badSay). OFF1d:
      // badSay is asked at every such read, not once per file (it says a county once itself, BADSAID): a copy first
      // found unreadable during a Save (when nothing is said) is said by that county's next unreadable read.
      const slow=e&&e.name==='TimeoutError';
      if(PACKS.has(f)&&RANGE&&!slow&&!OVF.has(f)){OVF.add(f);console.warn('Saved map: a saved copy can’t be read; reading the county’s file instead:',e&&e.name);
        NEEDUP.add(c.fips);try{drawSave()}catch(x){console.warn('Saved map: the Save offline list wasn’t redrawn:',x&&x.name)}}
      if(PACKS.has(f)&&RANGE){if(!slow)badSay(c);const rm=remote(f);try{await inTime(rm);r=await rm.getZxy(z,x,y,ac&&ac.signal);err=null}catch(e2){reopen(f,rm,e2);if(ac&&ac.signal&&ac.signal.aborted)throw e2;err=e2||new Error('read')}if(slow)badSay(c,true)}}
    if(err){bad.push(c.fips);if(k==='ov'){mark(c.fips,false);if(!OVW.has(f)){OVW.add(f);console.warn('Land map: a county land file couldn’t be read:',err.name)}}if(!gave)gave=err;continue}
    if(k==='ov'){mark(c.fips,true);rd.push(c.fips)}
    if(r&&r.data){got.push(new Uint8Array(r.data));if(k==='base')break}}
  // OFF1d, MP2: a base or ownership tile with nothing in it because a file couldn't be read is an error, never an empty tile MapLibre would
  // keep as loaded. part: drawn without a county that failed (its land, or its property lines; bad: which), for lostTile, which asks again.
  if(gave&&k!=='ov'&&!got.length)throw gave;
  const part=!!gave&&k!=='base';if(got.length<2)return {data:got[0]||new Uint8Array(0),part,bad};
  // OFF1: a merge that throws leaves MapLibre without the tile: the counties just marked read are marked failed.
  try{return {data:mergeMVT(got),part,bad}}catch(e){if(k==='ov')for(const f of rd)mark(f,false);throw e}}
// OFF1d: a county file (streamed or saved) whose header read stalls with no failure is given up after READ_MS and fails
// like any other read (TimeoutError), so its open object is dropped (reopen) and Try again, the next tile or the range
// fallback asks afresh. Only the header read is limited: the library makes it without the caller's signal and keeps it
// for the life of its object, so one that never ends holds up every later read of that file. It is one small read
// (16 KB), so READ_MS passing means a stall; the tile read after it is never limited (a weak signal reads a tile
// slowly, and a read that is still moving is never given up; MapLibre aborts it when the view moves on). The given-up
// header read ends on its own; its late failure has nothing left to report (the empty catch). A saved copy that
// timed out is never marked unreadable and nothing is deleted (wiTile): the tile comes from the county's file, the
// copy is opened again, and the county is said once in the status line (badSay's slow sentence).
let READ_MS=60e3;
function inTime(pm){let to;const hp=pm.getHeader();hp.catch(()=>{});
  return Promise.race([hp,new Promise((_,no)=>{to=setTimeout(()=>no(Object.assign(new Error('slow'),{name:'TimeoutError'})),READ_MS)})]).finally(()=>clearTimeout(to))}
// Vector tiles are protobuf (Tile.layers = 3; Layer: name 1, features 2, keys 3, values 4; Feature: tags 2, packed
// key / value index pairs). Merging two counties' tiles: layers with the same name become one, features appended and
// their tags renumbered into the merged key / value tables; a layer only one tile has is copied byte for byte.
// A feature byte-identical to one already kept (after renumbering) is kept once (CF-DUP, like merge_mvt in map_data.py):
// a shape in two counties' tiles would otherwise draw twice and double a translucent fill.
function pbFields(b){const out=[];let i=0;const v=()=>{let r=0,s=1,c;do{c=b[i++];r+=(c&127)*s;s*=128}while(c&128);return r};
  while(i<b.length){const t=v(),f=Math.floor(t/8),w=t%8;
    if(w===0)out.push([f,w,v()]);else if(w===2){const n=v();out.push([f,w,b.subarray(i,i+n)]);i+=n}
    else if(w===1){out.push([f,w,b.subarray(i,i+8)]);i+=8}else if(w===5){out.push([f,w,b.subarray(i,i+4)]);i+=4}else throw new Error('mvt')}
  return out}
function pbOut(){const a=[],v=n=>{while(n>127){a.push(n%128+128);n=Math.floor(n/128)}a.push(n)};
  return {a,v,f(f,w,x){v(f*8+w);if(w===0){v(x);return}if(w===2)v(x.length);for(const y of x)a.push(y)}}}
const vlist=b=>{const o=[];let i=0;while(i<b.length){let r=0,s=1,c;do{c=b[i++];r+=(c&127)*s;s*=128}while(c&128);o.push(r)}return o};
const utf=new TextEncoder(),ftu=new TextDecoder();
// Seen features by FNV-1a hash + length, bytes compared on a hit (no big strings on the main thread for dense tiles).
function dupFeat(seen,a){let h=2166136261;for(let i=0;i<a.length;i++)h=Math.imul(h^a[i],16777619);const k=(h>>>0)+':'+a.length,l=seen.get(k);
  if(!l){seen.set(k,[a]);return false}if(l.some(b=>b.every((x,i)=>x===a[i])))return true;l.push(a);return false}
function mergeLayer(name,ls){const keys=[],ki=new Map(),vals=[],vi=new Map(),feats=[],seen=new Map();let rest=null;
  for(const x of ls){const fs=pbFields(x),km=[],vm=[];
    for(const [f,w,y] of fs){if(f===3){const k=ftu.decode(y);if(!ki.has(k)){ki.set(k,keys.length);keys.push(y)}km.push(ki.get(k))}
      else if(f===4){const s=Array.from(y).join(',');if(!vi.has(s)){vi.set(s,vals.length);vals.push(y)}vm.push(vi.get(s))}}
    if(!rest)rest=fs.filter(q=>q[0]>4);
    for(const [f,,y] of fs)if(f===2){const o=pbOut();for(const [g,w,z] of pbFields(y)){if(g===2&&w===2){const p=pbOut();vlist(z).forEach((n,i)=>p.v((i%2?vm[n]:km[n])||0));o.f(2,2,p.a)}else o.f(g,w,z)}if(!dupFeat(seen,o.a))feats.push(o.a)}}
  const l=pbOut();l.f(1,2,utf.encode(name));for(const ft of feats)l.f(2,2,ft);for(const k of keys)l.f(3,2,k);for(const v of vals)l.f(4,2,v);
  for(const [f,w,y] of rest||[])l.f(f,w,y);return l.a}
function mergeMVT(tiles){const by=new Map();
  for(const t of tiles)for(const [f,w,x] of pbFields(t))if(f===3&&w===2){const nf=pbFields(x).find(q=>q[0]===1),n=nf?ftu.decode(nf[2]):'';
    if(!by.has(n))by.set(n,[]);by.get(n).push(x)}
  const out=pbOut();for(const [n,ls] of by)out.f(3,2,ls.length===1?ls[0]:mergeLayer(n,ls));return new Uint8Array(out.a)}
// LY7: map.style is null while the WebGL context is lost: nothing to retile then (glBack restyles with the new GEN).
function retile(){GEN++;if(map&&map.style)for(const k of ['base','ov','own']){const s=map.getSource(k);if(s&&s.setTiles)s.setTiles([tileUrl(k)])}}
const say=t=>{if($('mstat').textContent!==t)$('mstat').textContent=t};
// Save a county for offline use: its files whole into IndexedDB. Checks the free space first (warns under 100 MB left)
// and asks the browser to keep the site's storage (persist). auto = the whole-file fallback (no range requests).
// LY4: a save the hunter asked for adds the county's Topo DEM pack (demSave); if only that fails,
// the county map is still saved and the message says Topo didn't download (Save shows again for it, drawSave). For a
// county already saved (that button) only the pack counts: base = 0 (its map files are read back from the device).
// LY4c: from the first progress line on, every end (saved, failed, or an unexpected error: said, never a stuck
// "Downloading") runs demLate() after the final line, so a Topo fallback that waited during the Save is shown. Once the
// county is recorded (setSaved, read back), a later error only logs (and says the saved line if it wasn't said yet).
// Downloads stop after SAVE_STALL with no progress.
// SAVING: a Save the hunter started is running (the Save button; demNote holds a Topo fallback note until it ends).
// SV1: "saved" only when every county file was written and read back (getFile keep) and wiMapSaved reads back with the
// county (recorded before its Topo pack is fetched); else the line names why (keepWhy), the county isn't recorded and
// the files this Save wrote go (dropUnkept, also after a download failure). With range reads a Save stops at the first
// file the device didn't keep and stops reading this Save's copies; without them (the automatic fallback and the
// "Download <County> County to see its land" button) every file is downloaded and the county shows for this open only.
// Every file is read back again just before the county is recorded (another tab's start-up sweep may have deleted it).
// A county already saved (a Topo-only Save, or "Update" for one not up to date: NEEDUP) keeps its record and files when
// its map files can't be brought up to date: "Couldn't update the saved copy …", and it is marked NEEDUP.
const SAVE_STALL=30e3;let SAVING=false;
// mb false: the room line without a number (a full localStorage: the storage estimate says nothing about it).
const keepWhy=async(e,mb=true)=>{if(e&&e.message==='nodb'&&DBSLOW)return SLOWDB;if(e&&e.message==='idb stuck')return 'this device didn’t finish storing it; try again';if(!(e&&/quota/i.test(e.name||'')))return 'this browser won’t keep it offline';if(!mb)return 'there isn’t enough room on this device';let f=-1;
  try{const q=await within(navigator.storage.estimate(),WAIT.est);if(q&&q.quota)f=Math.max(0,q.quota-(q.usage||0))}catch(x){}
  return 'there isn’t enough room on this device'+(f>=0?` (${MB(f)} free)`:'')};
// A county that isn't saved loses the files this Save wrote (the start-up sweep would remove them at the next open);
// unless it is shown for this open (show), the copies this Save added to PACKS (not ones there before: had) go too.
// While it is shown, a file read from the device's own record (kp.db) isn't deleted: WebKit can't read a deleted record's blob.
async function dropUnkept(c,show,had,kp){if(savedSet().has(c.fips))return;
  for(const f of filesOf(c)){if(show&&kp&&kp.db&&kp.db.has(f))continue;if(!show&&!had.has(f))PACKS.delete(f);if(DB)await tx(DB,'readwrite',s=>s.delete(f)).catch(e=>console.warn('Save: a partial file not removed (the next open removes it):',e&&e.name))}}
// The list of saved counties made from the files on the phone (a map saved before there was a list: start()). When that failed at open (SLOWALL), a Save makes it first, or saves
// nothing: a new list of only its own county would let the next open delete the others. They stay unopened (SLOWC) until then.
async function firstList(){const ks=new Set(await tx(DB,'readonly',s=>s.getAllKeys())),sv=new Set(MAN.counties.filter(c=>hasData(c)&&ks.has(c.base)).map(c=>c.fips));setSaved(sv);return sv}
async function lateList(){try{const sv=await firstList();for(const c of MAN.counties)if(sv.has(c.fips)&&!PACKS.has(c.base))SLOWC.add(c.fips);SLOWALL=false;return true}catch(e){console.warn('Save: the saved counties could not be listed');return false}}
async function saveCounty(c,auto){if(SLOWALL&&DB&&!await lateList()){say(slowMsg([]));return false}
  const dp=auto?null:demNeed(c),sp=auto?null:satNeed(c),only=!!(dp||sp)&&savedSet().has(c.fips)&&!NEEDUP.has(c.fips),base=only?0:sizeOf(c),tot=base+(dp?dp.size:0)+(sp?sp.size:0);
  if(!auto&&navigator.storage&&navigator.storage.estimate)try{const e=await within(navigator.storage.estimate(),WAIT.est);
    if(e.quota&&e.quota-(e.usage||0)-tot<100e6){say(`Not enough free space on this device to save ${c.name} County (${MB(tot)}).`);return false}}catch(e){}
  try{if(navigator.storage&&navigator.storage.persist)navigator.storage.persist().catch(()=>{})}catch(e){}
  say(`Downloading the ${c.name} County map (${MB(tot)}): 0%`);let kept=false,said=false;
  try{
  // Progress in 10% steps, so the status line (role=status) isn't re-announced for every chunk.
  const pct=n=>say(`Downloading the ${c.name} County map (${MB(tot)}): ${Math.min(100,Math.floor(n/tot*10)*10)}%`);
  const was=savedSet().has(c.fips),show=auto||!RANGE,kp={stop:!show},had=new Set(filesOf(c).filter(f=>PACKS.has(f)));
  try{await openPacks(c,pct,SAVE_STALL,kp)}
  catch(e){if(e&&e.message==='idb unread'){console.warn('Save: the saved copy could not be read in time');say(slowMsg([c.name]));return false}
    if(!kp.err||e!==kp.err){console.warn('Save download failed:',e&&e.name,e&&e.message);await dropUnkept(c,false,had,kp);
    say(/ (size|checksum|404|410)$/.test(e&&e.message||'')?`Couldn’t download the ${c.name} County map: its file is being updated; try Save again later.`
      :`Couldn’t download the ${c.name} County map. Check your signal and try again.`);return false}}
  let nk=kp.err,lsErr=null;
  // Its names file too (sha256 checked by getFile); a failure only means names are loaded online later, as before.
  const nf=namesOf(c),packs=base-(nf?MAN.files[nf].bytes:0);
  if(!nk&&nf&&DB)try{await getFile(DB,nf,MAN.files[nf],n=>pct(packs+n),undefined,SAVE_STALL)}catch(e){}
  if(!nk)for(const f of filesOf(c)){const i=MAN.files[f],r=await tx(DB,'readonly',s=>s.get(f)).catch(e=>{if(slowDb(e))nk=e;return null});
    if(!r||r.version!==i.sha256||!r.blob||r.blob.size!==i.bytes){nk=nk||new Error('readback');break}}
  if(!nk){const s=savedSet();s.add(c.fips);lsErr=setSaved(s);if(savedSet().has(c.fips))kept=true;else nk=lsErr||new Error('notlisted')}
  if(nk){console.warn('Save: not kept on this device:',nk&&nk.name,nk&&nk.message);const why=await keepWhy(nk,nk!==lsErr);await dropUnkept(c,show,had,kp);if(was)NEEDUP.add(c.fips);
    say(was?`Couldn’t update the saved copy of ${c.name} County: ${why}.`:show?`Showing the ${c.name} County map, but it isn’t saved for offline use: ${why}.`:`Couldn’t save the ${c.name} County map: ${why}.`);
    try{retile();drawSave()}catch(x){console.warn('Save: saved list not redrawn:',x)}return show}
  SLOWC.delete(c.fips);NEEDUP.delete(c.fips);for(const f of filesOf(c))OLDF.delete(f);for(const f of filesOf(c))OVF.delete(f);BADSAID.delete(c.fips);
  let dr='',cw=true;if(dp)try{cw=await demSave(c,dp,n=>pct(base+n))}catch(e){dr=demWhy(e,dp);console.warn('Topo pack not saved:',e&&e.name,e&&e.message)}
  // LY6: then its aerial photo pack, the same way (satSave); a failure of either is named after what was saved.
  let sr='';if(sp)try{await satSave(c,sp,n=>pct(base+(dp?dp.size:0)+n))}catch(e){sr=demWhy(e,sp);console.warn('Photo pack not saved:',e&&e.name,e&&e.message)}
  said=true;say(saveLine(c,only,tot,[['Topo',dp,dr],['aerial photos',sp,sr]],ctrSaid(cw)));retile();drawSave();return true}
  catch(e){if(kept){console.warn('Save finished with an error:',e);if(!said)say(`${c.name} County map saved on this device (${MB(base)}).`);
      try{drawSave()}catch(x){console.warn('Save: saved list not redrawn:',x)}return true}
    console.warn('Save failed:',e);say(`Couldn’t save the ${c.name} County map. Try again.`);return false}
  finally{demLate()}}
// The Save's last line. xs: [name, pack or null, why it didn't save ('' = it did)] for Topo and the aerial photos; only: the
// county itself was saved before, so the line is about the packs alone.
function saveLine(c,only,tot,xs,tail){const x=xs.filter(q=>q[1]),ok=x.filter(q=>!q[2]),bad=x.filter(q=>q[2]),nm=l=>l.map(q=>q[0]).join(' and '),
    up=t=>t[0].toUpperCase()+t.slice(1),why=[...new Set(bad.map(q=>q[2]))].join('; '),miss=`its ${nm(bad)} didn’t save: ${why}.`;
  if(!bad.length)return `${only?`${up(nm(ok))} for ${c.name} County`:`${c.name} County map`} saved on this device (${MB(tot)})${tail}.`;
  return !only?`${c.name} County map saved on this device, but ${miss}`:ok.length?`${up(nm(ok))} for ${c.name} County saved on this device, but ${miss}`:`${up(nm(bad))} for ${c.name} County didn’t save: ${why}.`}
// "Removed" is said only when the phone's own list of files has none of the county's left (the next open's sweep takes what it couldn't delete).
// It says so at once, and its button is off until then (REMV). hung: a delete the phone never finishes is the last one tried: the others would wait as long, one after another.
const REMV=new Set();
async function removeCounty(c){const s=savedSet();s.delete(c.fips);setSaved(s);
  if(savedSet().has(c.fips)){say(`Couldn’t remove the ${c.name} County map from this device. Try again.`);return}
  REMV.add(c.fips);say(`Removing the ${c.name} County map…`);drawSave();const own=[c.base,c.overlays,c.own,c.names].filter(Boolean);let left=!DB,hung=false;
  try{await secDropCounty(c);
  // OFF1c: nothing of it is left to update (NEEDUP), to warn about (OLDF) or to report again (BADSAID).
  NEEDUP.delete(c.fips);SLOWC.delete(c.fips);BADSAID.delete(c.fips);
  for(const f of own){PACKS.delete(f);OVF.delete(f);ovForget(c);OLDF.delete(f)}
  for(const f of own)if(DB&&!hung)await tx(DB,'readwrite',st=>st.delete(f)).catch(e=>{hung=slowDb(e)});
  hung=await demDrop(c.fips,hung);
  hung=await satDrop(c.fips,hung);
  if(hung)left=true;else if(DB)try{const ks=await tx(DB,'readonly',st=>st.getAllKeys());left=ks.some(k=>own.includes(k)||new RegExp(`^layers.*/pack-${c.fips}-`).test(k))}catch(e){left=true}
  }finally{REMV.delete(c.fips)}
  say(left?`${c.name} County is off your saved list, but this device hasn’t deleted all its files yet. The map tries again the next time you open it.`:`${c.name} County map removed from this device.`);retile();drawSave()}
// noRead: the phone was too slow to hand over what is saved of a county (any: one part of it): nothing about it is called missing, and its size isn't known.
const noRead=(c,any)=>slowC(c)||!DB&&DBSLOW||any&&(DEMLOST.has(c.fips)||SATLOST.has(c.fips)||DEMWHY==='slow'||SATWHY==='slow');
// The county the Save button is for: the one at the map's center if it has land data, else the first one that does.
function focusCounty(){if(!MAN)return null;const ce=map?map.getCenter():null,n=ce?countyAt(ce.lat,ce.lng):'';
  return MAN.counties.find(x=>hasData(x)&&x.name===n)||MAN.counties.find(hasData)||null}
// rowTxt: a row in Tools, what it does and under it the size.
function drawSave(){const rowTxt=(b,t,n)=>{b.innerHTML=`<span>${esc(t)}<small>${esc(n)}</small></span>`},c=focusCounty(),b=$('save'),sv=savedSet(),dm=c&&sv.has(c.fips)&&!noRead(c)?demNeed(c):null,sm=c&&sv.has(c.fips)&&!noRead(c)?satNeed(c):null,up=!!c&&sv.has(c.fips)&&NEEDUP.has(c.fips);
  $('satsave').hidden=!(c&&(satNeed(c)||satHave(c)));b.hidden=!c||REMV.has(c.fips)||sv.has(c.fips)&&!dm&&!sm&&!up;if(c&&!b.hidden){b.dataset.f=c.fips;const n=sizeOf(c)+((demNeed(c)||{}).size||0)+((satNeed(c)||{}).size||0);
    const pt=!up&&(dm||sm),ph=pt?sm:satNeed(c);rowTxt(b,up?`Update ${c.name} County offline`:pt?`${(!dm||DEMP.has(c.fips))&&(!sm||SATP.has(c.fips))?'Update':'Save'} ${[dm&&'Topo',sm&&'aerial photos'].filter(Boolean).join(' and ')} for ${c.name} County offline`:RANGE?`Save ${c.name} County offline`:`Download ${c.name} County to see its land`,
      pt?MB((dm?dm.size:0)+(sm?sm.size:0)):MB(n)+(ph?', with its photos':''))}
  const list=MAN?MAN.counties.filter(x=>hasData(x)&&(sv.has(x.fips)||REMV.has(x.fips))):[];
  // Owner names for a map area (NA5b): only on the names API path, online, with names on for the county at the center.
  const ce=map&&map.getCenter(),sc=ce&&focusCounty(),[tx13,ty13]=ce?tileXY(ce.lng,ce.lat,13):[0,0],sb=$('savesec');
  sb.hidden=!(NAPI.on&&!NAPI.off&&NAPI.fresh&&sc&&sc.name===countyAt(ce.lat,ce.lng)&&NAPI.fips.has(sc.fips))||SECS.some(q=>secHas(q,tx13,ty13));
  if(!sb.hidden)rowTxt(sb,'Save owner names here',`An area about ${secMi(SECN,ce.lat)} miles across`);
  const rows=list.map(x=>`<p class="svrow"><span>${esc(x.name)} County${REMV.has(x.fips)||noRead(x,true)?'':' · '+MB(sizeOf(x)+demHave(x)+satHave(x))}${NEEDUP.has(x.fips)?' · not up to date':''}</span><button type="button" class="btn" data-rm="${esc(x.fips)}"${REMV.has(x.fips)?' disabled>Removing…':'>Remove'}</button></p>`)
    .concat(SECS.map(q=>{const la=(tLat(q.y,13)+tLat(q.y+q.n,13))/2,lo=(tLon(q.x,13)+tLon(q.x+q.n,13))/2;
      return `<p class="svrow"><span>Owner names near ${esc(secTown(la,lo))} · about ${secMi(q.n,la)} miles across</span><button type="button" class="btn" data-rmsec="${esc(q.sec)}">Remove</button></p>`}),NAPI.gone&&NAPI.on&&!NAPI.off?['<p class="svrow"><span>This device was slow to open; save your owner name areas again.</span></p>']:[]);
  $('saved').innerHTML=rows.length?'<h2>Saved on this device</h2>'+rows.join(''):''}
// Saving owner names for a map area: n = 4 z13 tiles a side, then 3 / 2 when the area has too many properties (SECN).
let SECN=4;const secMi=(n,lat)=>Math.round(n*24901*Math.cos(lat*Math.PI/180)/8192);
$('savesec').addEventListener('click',async()=>{if(!map)return;const c=map.getCenter(),n=SECN;countEv('map-save-area','Map area names saved');
  try{if(navigator.storage&&navigator.storage.persist)navigator.storage.persist().catch(()=>{})}catch(e){}
  say('Saving owner names for this area…');const r=await secSave(n,c.lat,c.lng);
  if(r==='big'&&n>2){SECN=n-1;say('Too many properties in this area to save its owner names. Try the smaller area.')}
  else{SECN=4;say(({ok:`Owner names for this area are saved on this device. They update when you’re online and are deleted if not updated for ${SECTION_DAYS} days.`,
    have:'Owner names for this area are already saved.',big:'Too many properties here to save owner names offline.',
    busy:'Can’t save owner names right now. Try again later.',net:'Couldn’t save owner names. Check your signal and try again.',
    off:'Owner names are off right now.',nodb:DBSLOW?`Couldn’t save owner names: ${SLOWDB}.`:'Couldn’t save owner names on this device. Close other tabs with the land map open, then try again.'})[r])}
  drawSave()});
// LY4c: one Save at a time (a second tap while one runs is told so; it would race the first's status lines).
$('save').addEventListener('click',()=>{const c=MAN&&MAN.counties.find(x=>x.fips===$('save').dataset.f);if(c&&SAVING){say('A save is already running.');return}
  if(c){SAVING=true;countEv('map-save','Map county saved');
  saveCounty(c,false).catch(e=>{console.warn('Save failed:',e);say(`Couldn’t save the ${c.name} County map. Try again.`)}).finally(()=>{SAVING=false})}});
$('saved').addEventListener('click',e=>{const b=e.target.closest('[data-rm]'),c=b&&MAN&&MAN.counties.find(x=>x.fips===b.dataset.rm);if(c){countEv('map-unsave','Map saved copy removed');removeCounty(c)}
  const q=e.target.closest('[data-rmsec]'),s=q&&SECS.find(x=>x.sec===q.dataset.rmsec);if(s)countEv('map-unsave','Map saved copy removed');if(s)secDrop(s).then(ok=>say(ok?'Saved owner names for that area removed from this device.':
    'Couldn’t remove the saved owner names for that area from this device. They won’t be shown, and the map tries again when it next opens.'))});

