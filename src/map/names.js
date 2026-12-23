// ---- Land at a tapped spot (card B5; design sections 1, 4-6) ----
// Owner names come only from the names API below (NA7bc: no names files any more), and only for a county whose manifest
// entry has api: 1 (absent while NAMES_LIVE is off, outside NAMES_COUNTIES, or for a county restored from its last good
// copy: then its parcels read "Private"). The old names file code below is dead (NAMES_FILES false) until NA7d deletes it.
// No search by owner name, ever: names are only read one parcel at a time, by nameOf.
const REMOVAL_EMAIL='removals@wishootinghours.com';
// mb19 disclosure (owner, Dec 2 2026; reworded S126G, owner Dec 10; same words in privacy.html "For landowners"): removals go out
// with the next map build (never later than 10 business days), and a removed name is still in the county's records, and a
// removal can be worked out from our map and earlier copies of it.
// The owner block under the removal link: the visible email fallback, this one line, then REMOVAL_NOTE (pinned to privacy.html) in a "How removal works" details.
const REMOVAL_SHORT='Takes effect within 10 business days. County records keep the name, and comparing this map with them or an older copy can show the removal.';
const REMOVAL_NOTE='Removals take effect the next time we rebuild the map. That is usually within a week and always within 10 business days. Removing your name from our map doesn’t remove it from county records or from the state’s public parcel data. Someone who compares our map with those records, or with an earlier copy of our map, could work out which parcels had a name removed, many at a time. A removal also can’t reach a copy of the name that someone saved before it took effect. If you need your name out of public records, ask your county as well.';
const NAME_DAYS=30;
// NAMES: county FIPS -> that county's verified names file. COUNTY / ASOF: the tapped spot's county and its as-of dates.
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
// FIPS + letters, are never sent: SecOps S42) and owner labels (l/{z}/{x}/{y}, z14-17: z17 only under a full z16 answer, OL5 at napiLabels; the names of the top label points
// of a tile in view and, in pt, where those labels go: S126A step 2, okPt below). Answers live in memory only (NAPI.t,
// pid -> {n, at}; NAPI.pt, label tile -> its points), for at most NAPI_TTL (1 h), all dropped when
// the page comes back after more than NAPI_HIDDEN (10 min) hidden. Any answer with off: true (names off, control missing,
// or the live run more than 8 days old) drops every answer, clears the labels and deletes every saved map area (napiOff).
// A parcel the server answers null for (no name, redacted, removed, decoy) reads "Private" like every other; a failed
// lookup reads the same NAPI_DOWN text for every parcel (never "Private"). Names reach the page only through ownerOf (esc)
// and the label layer's text, one parcel at a time; there is no owner-name search.
// Saved map areas (NA5b, design section 5): an n x n block of z13 tiles on the fixed grid (n 4, then 3 / 2 if too many
// properties) with every owner name in it and those owners' label points, in IndexedDB store sections. Used only within SECTION_DAYS (14) of its last
// successful refresh, and while online only once refreshed to the current run (the manifest's names_api.run, else a
// refresh this open). Deleted at open when expired, when the API path or a county's names are off, on a refused token
// (410) or an over-cap refresh (413), with its county's saved map, and on any off answer.
const NAPI_TTL=36e5,NAPI_HIDDEN=6e5,NAPI_RECHECK=18e5,NAPI_WAIT=8e3,SECTION_DAYS=14,LBL_TILES=16,LBL_MAX=2,LBL_FINE=17,LBL_FINEZ=16.5,LBL_FULL=64,LBL_FINE_WAIT=18e5,LBL_FINE_RETRY=6e4;
const NAPI_DOWN={busy:'Owner name unavailable right now',net:'Owner names need a connection',mine:'Tap the parcel on the map to look up its owner name'};
const NAPI_FLAG=(()=>{try{const q=new URLSearchParams(location.search).get('names');if(q==='api')sessionStorage.setItem('wiNamesApi','1');
  else if(q==='file')sessionStorage.removeItem('wiNamesApi');return sessionStorage.getItem('wiNamesApi')==='1'}catch(e){return false}})();
const NAPI={w:new Map(),slow:false,gone:false,gh:new Set(),fol:false,fz:null,mine:false,on:false,off:false,bad:false,fresh:false,checkedAt:0,run:'',fips:new Set(),box:[],t:new Map(),l:new Map(),pt:new Map(),ok:new Set(),down:'',downAt:0,busyAt:0,lw:false,lq:[],lf:0,tp:0,fu:new Map(),fw:false,fo:false,fb:0,db:null,bt:0,ui:()=>{},lp:false,lpAt:0,pw:false,pr:new Set(),note:()=>{}};
// Label tiles never asked for this open (FT1, FT2): NAPI.gh holds the z14, z15 and z16 tile keys touched by the accuracy
// circle of every position the phone gave (Here, each fix of the live dot, a mark) and of every opened spot marked from one.
// Squares only, never the positions, so an hour of walking leaves a few keys and no track. A fix worse than 110 yd (HOLD_M)
// holds its own point's tiles only. Nothing takes a key out. A z17 tile is held through its z16 parent (lblPump).
const HOLD_M=101.1;
const gpsHold=(lng,lat,acc)=>{const m=acc>0&&acc<=HOLD_M?acc*1.01:0;for(const z of [14,15,16]){const n=2**z,o=tileXY(lng,lat,z);NAPI.gh.add(z+'/'+o[0]+'/'+o[1]);if(!m)continue;
    const fx=(lng+180)/360*n,fy=(1-Math.asinh(Math.tan(lat*Math.PI/180))/Math.PI)/2*n,q=m*n/(40075016.7*Math.cos(lat*Math.PI/180));
    for(let x=Math.floor(fx-q);x<=Math.floor(fx+q);x++)for(let y=Math.floor(fy-q);y<=Math.floor(fy+q);y++)
      if(Math.hypot(fx-Math.max(x,Math.min(fx,x+1)),fy-Math.max(y,Math.min(fy,y+1)))<=q)NAPI.gh.add(z+'/'+x+'/'+y)}};
// FT2, one view per act: a fix from the phone never causes an owner-name request; only something the hunter does can, for one
// view each time. While the map follows the hunter (NAPI.fol) napiLabels() asks only for the tiles of NAPI.fz, the view as it
// was at a Here tap or after a zoom button or key (lblFreeze), for LBL_VIEW from then; with none it asks nothing and the
// queue is dropped. Every caller goes through it (map idle, the minute sweep, a pause that ended, back in front, the names
// re-check, the z17 pass). A follow, Go, padding or resize move never sets it. Following that ends by itself (off the map,
// location refused) leaves the gate shut until the hunter's next act (lblGate(false): a drag, a tapped place, Turn off).
const LBL_VIEW=6e4;
const lblGate=on=>{if(on&&!NAPI.fol)lblDrop();NAPI.fol=on;if(!on)NAPI.fz=null};
const lblFreeze=()=>{if(NAPI.fol&&map)NAPI.fz={b:map.getBounds(),z:map.getZoom(),at:Date.now()}};
// Our own small move while measuring (fitSheet): only the view from before it is asked for, until the hunter's next act.
const lblHold=()=>{if(!NAPI.fol){lblGate(true);lblFreeze()}};
const lblView=()=>{if(!NAPI.fol)return {b:map.getBounds(),z:map.getZoom()};if(NAPI.fz&&Date.now()-NAPI.fz.at>=LBL_VIEW)NAPI.fz=null;return NAPI.fz};
// Are there label tiles in the view that moving the map by hand would load (the follow line)? Never the held ones.
const lblNames=()=>NAPI.on&&!NAPI.off&&!PLAIN&&NAPI.box.length>0;
function lblSkipped(){if(!NAPI.fol||NAPI.lp||!map||!lblNames())return false;const z=map.getZoom(),now=Date.now();if(z<OWNZ)return false;const lz=Math.min(16,Math.max(14,Math.floor(z)));
  return lblWant(map.getBounds(),lz).slice(0,LBL_TILES).some(([x,y])=>{const k=lz+'/'+x+'/'+y,e=NAPI.l.get(k),bb=tileBox(lz,x,y);
    return !(e&&now-e<NAPI_TTL)&&!NAPI.gh.has(k)&&NAPI.box.some(c=>meets(c,bb))&&!SECS.some(s=>s.hp&&secUsable(s)&&secHas(s,x>>(lz-13),y>>(lz-13)))})}
const SECS=[];
// A saved area's row names the town nearest its middle (shared.js nearest() takes degrees west, positive; QA NA6 B2).
const secTown=(la,lo)=>PLACES[nearest(la,-lo)][0];
const napiRoot=()=>new URL('../../api/names/v1/',DATA).href;
// The Lambda's parcel ID shape (contract.go reParcel); placeholders (FIPS + letters only, or no county code: TL2) are never looked up.
const napiAsk=pid=>typeof pid==='string'&&!noFips(pid)&&NAPI.fips.has(fipsOf(pid))&&pid.length<=43&&/^\d{3}[0-9A-Za-z .\-\/]{1,40}$/.test(pid)&&!/^\d{3}\s*[A-Z][A-Z .&\/'\u2019-]*$/i.test(pid);
const okNames=v=>Array.isArray(v)&&v.length>=1&&v.length<=2&&v.every(x=>typeof x==='string'&&x.length>0&&x.length<=200)?v.slice():null;
// Owner label points (S126A step 2): the label layer's owner points come only from names API answers, never from the own
// tiles. A label answer (l/) and a saved-area answer (s/) carry pt, rows [pid, lon, lat, r, b] (r: the room at the point
// in whole metres, b: 1 = the owner's floor point), for parcels named in that same answer (the points contract in data/).
// A row is kept only as exactly that shape: its pid named in the same answer (names: the pids that passed okNames and
// napiAsk there, so a point never arrives without its name,
// and a name is joined to a point only by the equal parcel ID, at draw time, through nameOf), inside the tile or area
// asked for (PT_EPS: the server picks rows by the shard's own numbers, so a sent point can lie 0.0000005 degrees outside),
// r finite and >= 0 (clamped to PT_RMAX, so a point always has a room number and never falls under ownLabels' "no d"
// rule), b 0 or 1; one row per (pid, lon, lat). At most PT_PER_NAME x the answer's names + PT_SLACK rows of one answer
// are read (the build's own bound on a section, SECTION_PT_PER_NAME / SECTION_PT_SLACK in map_data.py: SecOps S140), so
// a malformed answer can't stall the label build. Label-tile points live in NAPI.pt (tile key -> {at, bb, f}; at: when
// the tile was asked, the time its entry in NAPI.l carries, so both end together: 1 h, hidden 10 min, names off, a
// county or the path switched off); a saved area's points are in its record. No answer, a refused or failed one,
// names off: no points, so no owner labels.
const PT_PER_NAME=4,PT_SLACK=64,PT_RMAX=1e4,PT_EPS=1e-6;
function okPt(row,box,names){if(!Array.isArray(row)||row.length!==5)return null;const [p,lon,lat,r,b]=row;
  if(typeof p!=='string'||!names.has(p))return null;
  if(typeof lon!=='number'||typeof lat!=='number'||!Number.isFinite(lon)||!Number.isFinite(lat)
    ||lon<box[0]-PT_EPS||lon>box[2]+PT_EPS||lat<box[1]-PT_EPS||lat>box[3]+PT_EPS)return null;
  if(typeof r!=='number'||!Number.isFinite(r)||r<0||(b!==0&&b!==1))return null;
  return [p,lon,lat,Math.min(Math.round(r),PT_RMAX),b]}
// The checked rows of one answer's pt (names: a Set of the pids that answer names; box: [w, s, e, n]).
function ptRows(pt,box,names){const out=[],seen=new Set();if(!Array.isArray(pt))return out;
  const cap=Math.min(pt.length,PT_PER_NAME*names.size+PT_SLACK);
  for(let i=0;i<cap;i++){const v=okPt(pt[i],box,names);if(!v)continue;const k=v[0]+'|'+v[1]+'|'+v[2];if(seen.has(k))continue;seen.add(k);out.push(v)}
  return out}
// A checked row as the point feature ownLabels reads (p: its parcel ID, d: room, b: floor mark).
const ptFeat=v=>({properties:{p:v[0],d:v[3],b:v[4]},geometry:{type:'Point',coordinates:[v[1],v[2]]}});
// Every owner point the page may label now: fresh label-tile answers and usable saved areas; none while names are off.
// box ([w, s, e, n], the label build's view + margin): only tiles and areas that meet it are handed over, so one build's
// work follows the view, not everything looked at in the last hour.
function napiPts(box){const out=[],now=Date.now();if(!NAPI.on||NAPI.off)return out;
  for(const e of NAPI.pt.values())if(now-e.at<NAPI_TTL&&(!box||meets(e.bb,box)))for(const f of e.f)out.push(f);
  for(const s of SECS)if(s.pt&&secUsable(s)&&(!box||meets(secBox(s.x,s.y,s.n),box)))for(const f of s.pt)out.push(f);
  return out}
// The label layer's input: the own tiles' public points (a tile point carrying a parcel ID p is never read, whatever the
// file's age) plus the names API's owner points.
const lblFeats=(fs,box)=>fs.filter(f=>!(f&&f.properties&&'p' in f.properties)).concat(napiPts(box));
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
  NAPI.t.clear();NAPI.l.clear();NAPI.pt.clear();NAPI.ok.clear();NAPI.down='';NAPI.busyAt=0;NAPI.pw=false;NAPI.pr.clear();lblPaused(false,1);await secSweep()}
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
// Names off (an off answer): nothing held in memory (names, label tiles, label points), no labels, no saved map areas.
// If the saved areas can't be deleted (no database this open, or the clear fails twice), localStorage wiSecDead marks them
// dead: secSweep never loads any saved area while it's set and deletes them all at the next chance.
// One area whose delete failed (Remove, a sweep) goes on the same marker as a list of area ids ('1' = every area).
const napiLog=c=>{try{console.warn('wi-names: '+c)}catch(e){}};
const deadGet=()=>{try{const v=localStorage.getItem('wiSecDead');if(!v)return [];if(v==='1')return true;const a=JSON.parse(v);return Array.isArray(a)?a.filter(x=>typeof x==='string'):true}catch(e){return []}};
const deadSet=v=>{try{if(v===true||v==='slow')localStorage.setItem('wiSecDead',v===true?'1':'2');else if(!v||!v.length)localStorage.removeItem('wiSecDead');else localStorage.setItem('wiSecDead',JSON.stringify(v))}catch(e){}};
const secDead=v=>{if(v===undefined)return deadGet()===true;deadSet(v==='slow'?v:v?true:[]);return v};
// '2': every area too, dead only because the phone's storage didn't open in time (NAPI.slow). The next open that can count them says so (NAPI.gone, drawSave).
const deadSlow=()=>{try{return localStorage.getItem('wiSecDead')==='2'}catch(e){return false}};
const secDeadAdd=sec=>{const d=deadGet();if(typeof sec==='string'&&d!==true&&!d.includes(sec))deadSet(d.concat(sec))};
const secDeadDel=sec=>{const d=deadGet();if(d!==true&&d.includes(sec))deadSet(d.filter(x=>x!==sec))};
async function secClear(db){for(let i=0;i<2&&db;i++)try{await stx(db,'readwrite',s=>s.clear());return true}catch(e){}return false}
async function napiOff(){NAPI.off=true;NAPI.t.clear();NAPI.l.clear();NAPI.pt.clear();SECS.length=0;lblPaused(false,1);
  secDead(!await secClear(NAPI.db));
  LBLN++;refreshLabels();NAPI.ui()}
function napiBump(){if(!NAPI.bt)NAPI.bt=setTimeout(()=>{NAPI.bt=0;LBLN++;refreshLabels()},150)}
// Memory TTL: answers older than NAPI_TTL and map areas past SECTION_DAYS are dropped (run every minute and on idle).
// Label tiles are asked again from here only when something drawn expired: a tile that named nobody (public land,
// water) expires without a re-ask. S126A5: a hidden tab asks no label tile on any path (napiHid in napiLabels and
// lblPump: the minute sweep, a map idle after the labels were rebuilt, a names re-check, a queue left from before the
// tab was hidden); both would spend the network's daily label tiles on an idle tab. Back in front, napiResume asks for
// what the view lacks (a page opened hidden counts as hidden from the open, so its first show asks too).
const napiHid=()=>typeof document!=='undefined'&&!!document.hidden;
function napiAge(){const now=Date.now();let ch=false;
  for(const [k,e] of NAPI.t)if(now-e.at>=NAPI_TTL){NAPI.t.delete(k);ch=true}
  for(const [k,e] of NAPI.l)if(now-e>=NAPI_TTL)NAPI.l.delete(k);
  for(const [k,at] of NAPI.fu)if(NAPI.l.get(k)!==at)NAPI.fu.delete(k);
  for(const [k,e] of NAPI.pt)if(now-e.at>=NAPI_TTL){NAPI.pt.delete(k);if(e.f.length)ch=true}
  for(const s of SECS.slice())if(now-s.refreshed>=SECTION_DAYS*864e5){secDrop(s);ch=true}
  if(ch){LBLN++;refreshLabels();napiLabels()}else if(NAPI.lw&&Date.now()-NAPI.busyAt>=6e4)napiLabels()}
// The page records when it went hidden; back in front after more than NAPI_HIDDEN it drops the answers, then re-checks names.
function napiWatch(doc,recheck){let hidAt=doc.hidden?Date.now():0;doc.addEventListener('visibilitychange',()=>{if(doc.hidden)hidAt=Date.now();
  else{if(hidAt){napiResume(Date.now()-hidAt);hidAt=0}recheck()}})}
function napiResume(ms){if(ms>NAPI_HIDDEN){NAPI.t.clear();NAPI.l.clear();NAPI.pt.clear();LBLN++;refreshLabels()}napiAge();napiLabels()}
function napiName(pid){if(!NAPI.on||NAPI.off||!napiAsk(pid))return null;const e=NAPI.t.get(pid);if(e&&Date.now()-e.at<NAPI_TTL)return e.n;
  for(const s of SECS)if(secUsable(s)&&Object.prototype.hasOwnProperty.call(s.names,pid))return okNames(s.names[pid]);return null}
// Known = an answer for this parcel (name or null), or a parcel that is never looked up (its county's names are off, a
// placeholder ID, names off for this open): those read "Private".
const napiKnown=pid=>!NAPI.on||NAPI.off||!napiAsk(pid)||!!napiName(pid)||(NAPI.t.has(pid)&&Date.now()-NAPI.t.get(pid).at<NAPI_TTL);
// "Use my location" never sends the parcel under the user (privacy.html: location stays on the device): tap it instead.
const napiDown=()=>NAPI.mine?NAPI_DOWN.mine:NAPI.down==='net'||!NAPI.fresh?NAPI_DOWN.net:NAPI_DOWN.busy;
// A tap, once the card is drawn (LF1). A usable saved area holding the parcel's tile answers without a request.
// A public tax-roll class (state, county, fed, county forest) names its owner without a lookup (QA NA6 L2).
// The Lambda's reserved concurrency is small (QA NA6 B1): a tap goes out at once, never queued behind label tiles, and no
// new label request starts while it's pending (NAPI.tp); a 429 is retried once after 300-800 ms (unless another tap came
// since: cur()), then reads "unavailable" and pauses labels. Answers true when a request went out (landAt's limit, LY6f).
// napiHave: no request is needed (names off, a number that is never asked, a public owner, an answer already here, or a saved area's, which is
// kept now): landAt asks it before the card is written, so what is known stands in the first write (LF1).
function napiHave(pid,lat,lng,cls){if(!NAPI.on||NAPI.off||!napiAsk(pid)||publicOwner(cls))return true;const e=NAPI.t.get(pid);if(e&&Date.now()-e.at<NAPI_TTL)return true;
  const [x,y]=tileXY(lng,lat,13),s=SECS.find(q=>secUsable(q)&&secHas(q,x,y));if(!s)return false;
  NAPI.t.set(pid,{n:Object.prototype.hasOwnProperty.call(s.names,pid)?okNames(s.names[pid]):null,at:Date.now(),s:1});return true}
// LF1: the parcels being looked up now (NAPI.w: ID -> how many lookups, and whether they take over OWN_SLOW). ownerOf reads it like any other state, so a card
// drawn meanwhile never says that the lookup failed. The same words for every parcel; what the answer will be changes nothing here.
const OWN_SLOW=4e3,OWN_WAIT=['Looking up the owner…','Still looking up the owner…'];
function napiWait(pid,on){let e=NAPI.w.get(pid);if(on){if(e){e.n++;return}e={n:1,slow:0};NAPI.w.set(pid,e);const q=e;setTimeout(()=>{if(NAPI.w.get(pid)===q){q.slow=1;ownPut()}},OWN_SLOW);return}
  if(e&&!--e.n)NAPI.w.delete(pid);ownPut()}
async function napiTap(pid,lat,lng,mine,cls,cur){if(napiHave(pid,lat,lng,cls))return;const [x,y]=tileXY(lng,lat,13);
  if(mine)return;
  // S88b: the tile and parcel go in the X-Wi-Tap header on the bare path p, never in the URL (the tap-header
  // contract in data/, S88a). A failed fetch (status 0) is retried once and read like a 429.
  const tap=x+'/'+y+'/'+encodeURIComponent(pid);let a;NAPI.tp++;
  try{a=await napiGet('p',1,tap);
    if(a&&(a.status===429||a.status===0)&&!NAPI.off&&(!cur||cur())){await new Promise(k=>setTimeout(k,300+Math.random()*500));if(!NAPI.off&&(!cur||cur()))a=await napiGet('p',1,tap)}
    if(a&&(a.status===429||a.status===0||a.status>=500))napiBusy()}
  finally{NAPI.tp--;lblPump()}
  if(!NAPI.off&&a&&a.status===200&&a.body&&'n' in a.body&&(a.body.n===null||okNames(a.body.n))){NAPI.t.set(pid,{n:a.body.n===null?null:okNames(a.body.n),at:Date.now()});napiBump()}return true}
// A tile's points are dropped the moment the tile is asked again (napiLabels, which then rebuilds the labels), so a
// queued, refused or failed tile has none. A saved area holds back its label tiles only when its own points cover it
// (s.hp: it has points, or it names nobody); one without a points list (saved before S126A step 2, or its answer
// carried no pt), or with names and no point, gets its labels from the tiles.
// Owner labels: one request per label tile in view (z14 below map zoom 15, then z15 / z16, and z17 too under a full z16
// answer from map zoom 16.5: OL5, below; at most LBL_TILES, nearest the center first), only from OWNZ (where the label
// layer draws), only over counties with names and not inside a usable saved
// area; an answer is used for NAPI_TTL, a failure retried after a minute, no label asked for a minute after a refusal (429 /
// 5xx, NAPI.busyAt; taps still go). Requests go through a queue: at most LBL_MAX in flight, none started while a tap is
// pending, and each view's call replaces what's still queued (QA NA6 B1).
// A pause sets NAPI.lw, so napiAge (every minute) asks the view again once it's over, even if the map never moves.
function lblDrop(){for(const j of NAPI.lq)if(NAPI.l.get(j.k)===j.at)NAPI.l.delete(j.k);NAPI.lq=[]}
// Finer label tiles (card OL5). A label answer carries at most LBL_FULL (64) names, the roomiest first, so where house
// lots are dense a z16 tile's answer left lots without a label. From map zoom LBL_FINEZ the page also asks the z17
// (LBL_FINE) tiles in view, a quarter of the ground each under the same 64, but only:
// - under a z16 tile whose own answer, still held, came back full (NAPI.fu: tile key -> the time it was asked, good only
//   while NAPI.l holds that same time). Farm and forest land, where a z16 answer already names everyone, costs exactly
//   the requests it did before; the z16 tiles themselves are asked as before at every zoom, so no view loses a label;
// - when all the view's z17 tiles fit in LBL_TILES (a big window at 16.5 stays on z16). One call then never queues more
//   than LBL_TILES requests in all: a z16 tile still to be asked has at least one z17 tile in view that isn't asked;
// - never under a z16 tile a position from the phone touched (lblPump), so the hole the unasked tile leaves is no
//   smaller than before.
// The lookup counts z17 tiles against a smaller daily allowance of their own. A z17 tile refused with 429 stops z17
// requests (NAPI.fb) for LBL_FINE_WAIT when it is the lookup's own refusal ({err:'unavailable'}: the allowance), for
// LBL_FINE_RETRY when it is any other 429 (a passing throttle), and nothing else: no pause, no note, the z16 labels stay
// and z16 tiles go on being asked (if the whole label limit is used up, the next z16 tile says so and pauses as before). A z17 tile
// answered 400 means the lookup doesn't know z17 (an older one): z17 is off for this open (NAPI.fo, set once, logged
// once as wi-names: label-z17-refused) and the page is back on z16 alone; only a 400 to a z17 tile does that. A 5xx,
// a rejected fetch or an off answer take the same paths as for any label tile.
const lblFull=(k,now)=>{const at=NAPI.fu.get(k);return at!==undefined&&NAPI.l.get(k)===at&&now-at<NAPI_TTL};
const lblFineOn=()=>!NAPI.fo&&Date.now()-NAPI.fb>=LBL_FINE_WAIT;
// The label tiles of zoom tz that meet the view, nearest its center first.
function lblWant(b,tz){const [x0,y0]=tileXY(b.getWest(),b.getNorth(),tz),[x1,y1]=tileXY(b.getEast(),b.getSouth(),tz),cx=(x0+x1)/2,cy=(y0+y1)/2,want=[];
  for(let x=x0;x<=x1;x++)for(let y=y0;y<=y1;y++)want.push([x,y]);
  return want.sort((a,c)=>Math.hypot(a[0]-cx,a[1]-cy)-Math.hypot(c[0]-cx,c[1]-cy))}
function napiLabels(){lblDrop();if(napiHid()||!map||!NAPI.on||NAPI.off||!NAPI.box.length)return;const v=lblView();if(!v)return;const z=v.z;if(z<OWNZ)return;
  if(Date.now()-NAPI.busyAt<6e4){NAPI.lw=true;return}NAPI.lw=false;
  const lz=Math.min(16,Math.max(14,Math.floor(z))),b=v.b,now=Date.now();
  const ask=(tz,x,y)=>{const k=tz+'/'+x+'/'+y,e=NAPI.l.get(k);if(e&&now-e<NAPI_TTL)return;
    const bb=tileBox(tz,x,y);if(!NAPI.box.some(c=>meets(c,bb)))return;
    if(SECS.some(s=>s.hp&&secUsable(s)&&secHas(s,x>>(tz-13),y>>(tz-13))))return;
    NAPI.l.set(k,now);if(NAPI.pt.delete(k))napiBump();NAPI.lq.push({k,at:now,z:tz,x,y})};
  for(const [x,y] of lblWant(b,lz).slice(0,LBL_TILES))ask(lz,x,y);
  if(z>=LBL_FINEZ&&lblFineOn()){const w=lblWant(b,LBL_FINE);
    if(w.length<=LBL_TILES)for(const [x,y] of w)if(lblFull((LBL_FINE-1)+'/'+(x>>1)+'/'+(y>>1),now))ask(LBL_FINE,x,y)}
  lblPump()}
function lblPump(){if(napiHid()||NAPI.fol&&!lblView()){lblDrop();return}if(NAPI.off||Date.now()-NAPI.busyAt<6e4){if(NAPI.lq.length)NAPI.lw=true;lblDrop();return}
  while(!NAPI.tp&&NAPI.lf<LBL_MAX&&NAPI.lq.length){const {k,at,z:lz,x,y}=NAPI.lq.shift(),fine=lz===LBL_FINE;if(NAPI.l.get(k)!==at)continue;
    // A tile the hunter's own position touched this open is never asked (NAPI.gh, gpsHold; checked when the request is
    // sent, so a tile queued before the fix is dropped too), nor is any z17 tile under a z16 tile it touched (OL5).
    if(NAPI.gh.has(fine?(lz-1)+'/'+(x>>1)+'/'+(y>>1):k)){NAPI.l.delete(k);continue}
    // A z17 tile still queued when z17 went off (a 400) or on hold (a 429) is not sent.
    if(fine&&!lblFineOn()){NAPI.l.delete(k);continue}
    NAPI.lf++;
    napiGet('l/'+k,fine).then(a=>{const n=!NAPI.off&&a&&a.status===200&&a.body?a.body.n:null;
      if(fine&&a&&!a.off&&!NAPI.off){
        if(a.status===400){if(!NAPI.fo){NAPI.fo=true;napiLog('label-z17-refused')}if(NAPI.l.get(k)===at)NAPI.l.delete(k);return}
        if(a.status===429){NAPI.fb=Date.now()-(a.body&&a.body.err==='unavailable'?0:LBL_FINE_WAIT-LBL_FINE_RETRY);if(NAPI.l.get(k)===at)NAPI.l.delete(k);return}
        if(a.status>=500)napiBusy()}
      // A label fetch rejected cross-origin while online (status 0, the app) is a throttle like a 429 (S88b round 2).
      if(NAPI.on&&!NAPI.off&&a&&(a.status===429||a.status===0)){lblPaused(true);if(a.status===0)napiBusy()}else if(n&&typeof n==='object'&&!Array.isArray(n))lblPaused(false);
      if(!n||typeof n!=='object'||Array.isArray(n)){if(NAPI.l.get(k)===at)NAPI.l.set(k,at-NAPI_TTL+6e4);return}
      const t=Date.now(),ok=new Set();for(const p in n){const v=okNames(n[p]);if(v&&napiAsk(p)){NAPI.t.set(p,{n:v,at:t});ok.add(p)}}
      // A good answer without a pt array (not what the lookup sends) means names with no owner labels: logged once an open.
      if(!Array.isArray(a.body.pt)&&!NAPI.pw){NAPI.pw=true;napiLog('label-points-missing')}
      // The tile's points, only while this answer is still the tile's current one (not dropped or asked again since).
      if(NAPI.l.get(k)===at){const bb=tileBox(lz,x,y);NAPI.pt.set(k,{at,bb,f:ptRows(a.body.pt,bb,ok).map(ptFeat)});
        // OL5: a z16 answer as full as an answer gets may have left lots out: its z17 tiles are worth asking.
        if(lz===LBL_FINE-1){if(Object.keys(n).length>=LBL_FULL){NAPI.fu.set(k,at);NAPI.fw=true}else NAPI.fu.delete(k)}}
      napiBump()}).finally(()=>{NAPI.lf--;lblPump();
      // Once the view's z16 answers are in, one more pass asks the z17 tiles under the full ones; not while the map is
      // moving (the idle that follows asks for the view the user stops on).
      if(NAPI.fw&&!NAPI.lq.length&&!NAPI.lf){NAPI.fw=false;if(map&&map.getZoom()>=LBL_FINEZ&&!(map.isMoving&&map.isMoving()))napiLabels()}})}}
// ---- Saved map areas (NA5b) ----
// pt: the record's label points, checked again as read (ptRows: only pids in its names, inside its box), as point
// features; null for a record without them (saved before S126A step 2, or its answer carried no pt array): such an
// area answers taps as before (secUsable looks at the run only), draws no label of its own and is refreshed for its
// points, once an open (secCurrent, NAPI.pr). hp: its points cover its labels (it has some, or it names nobody).
const secBox=(x,y,n)=>[tLon(x,13),tLat(y+n,13),tLon(x+n,13),tLat(y,13)];
const secParse=r=>{const m=r&&typeof r.sec==='string'&&/^s\/(\d{1,5})\/(\d{1,5})\/([234])$/.exec(r.sec);
  if(!(m&&typeof r.run==='string'&&typeof r.tok==='string'&&Number.isFinite(r.refreshed)&&r.names&&typeof r.names==='object'&&!Array.isArray(r.names)))return null;
  const ks=Object.keys(r.names),pt=Array.isArray(r.pt)?ptRows(r.pt,secBox(+m[1],+m[2],+m[3]),new Set(ks)).map(ptFeat):null;
  return {sec:r.sec,run:r.run,built:r.built,refreshed:r.refreshed,names:r.names,tok:r.tok,x:+m[1],y:+m[2],n:+m[3],pt,hp:!!pt&&(pt.length>0||!ks.length)}};
const secHas=(s,x,y)=>x>=s.x&&x<s.x+s.n&&y>=s.y&&y<s.y+s.n;
const secForget=()=>{for(const [k,e] of NAPI.t)if(e.s)NAPI.t.delete(k)};
const secRun=s=>NAPI.run!==''?s.run===NAPI.run:Date.now()-s.refreshed<216e5;
const secCurrent=s=>!!s.pt&&secRun(s);
// Saved areas work offline (the check couldn't reach the server) for up to 14 days since their last refresh. Online they're
// used within NAPI_RECHECK (30 min) of the last good names check and once refreshed to the current run; after a check the
// server answered badly (5xx, malformed: NAPI.bad) they aren't used until a good one. Any check or answer saying off wipes them.
const secUsable=s=>!NAPI.bad&&Date.now()-s.refreshed<SECTION_DAYS*864e5&&(!NAPI.fresh||(Date.now()-NAPI.checkedAt<NAPI_RECHECK&&(NAPI.ok.has(s.sec)||secRun(s))));
// A section bundle from the server -> the stored record (only names of counties with names on, in the contract's shape;
// pt: its checked label point rows [pid, lon, lat, r, b], only for parcels in the record's names and inside the area;
// null when the answer has no pt array, logged).
function secRecord(b,sec,now){const m=/^s\/(\d{1,5})\/(\d{1,5})\/([234])$/.exec(sec);if(!m||!b||b.v!==1||b.sec!==sec||typeof b.run!=='string'||!/^\d{1,20}(-\d{1,3})?$/.test(b.run)||typeof b.tok!=='string'||b.tok.length>300
    ||!Number.isFinite(Date.parse(b.built))||!b.names||typeof b.names!=='object'||Array.isArray(b.names))return null;
  const names={};for(const p in b.names){const v=okNames(b.names[p]);if(v&&napiAsk(p))names[p]=v}
  if(!Array.isArray(b.pt))napiLog('section-points-missing');
  return {sec,run:b.run,built:b.built,refreshed:now,names,tok:b.tok,pt:Array.isArray(b.pt)?ptRows(b.pt,secBox(+m[1],+m[2],+m[3]),new Set(Object.keys(names))):null}}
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
// No storage this open (MP2: openDb gave up on a slow one) while the manifest is fresh: the areas can be neither checked nor deleted, so all are marked dead.
// Without that, names switched off or changed since would show again at the next open without a signal.
async function secSweep(){const db=NAPI.db,now=Date.now();SECS.length=0;if(secDead()){let n=0;if(db&&deadSlow())try{n=(await stx(db,'readonly',q=>q.getAll())||[]).length}catch(e){}
    if(await secClear(db)){secDead(false);if(n)NAPI.gone=true;}return}
  if(!db){if(NAPI.fresh)secDead(NAPI.slow?'slow':true);return}let all=[];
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
// An area on the current run that only lacks its points list is tried once an open (NAPI.pr, marked at every try of
// an area without one), whatever the answer: a refused or point-less refresh isn't asked again at every names re-check.
let SECRF=null;
function secRefreshAll(){return SECRF||(SECRF=(async()=>{if(!NAPI.on||NAPI.off||!NAPI.fresh)return;
  for(const s of SECS.slice()){if(secCurrent(s)||NAPI.off)continue;if(!s.pt){if(secRun(s)&&NAPI.pr.has(s.sec))continue;NAPI.pr.add(s.sec)}await secRefresh(s)}})().finally(()=>{SECRF=null}))}
// Save a new area holding (lat, lng): ok | have | big (over the cap: try a smaller n) | busy | net | off.
async function secSave(n,lat,lng){if(!NAPI.on||NAPI.off)return 'off';if(!NAPI.db||secDead())return 'nodb';const [x,y]=tileXY(lng,lat,13),sec=`s/${x-x%n}/${y-y%n}/${n}`;
  if(SECS.some(s=>s.sec===sec))return 'have';
  const a=await napiGet(sec);if(NAPI.off)return 'off';if(!a)return 'net';if(a.status===413)return 'big';if(a.status!==200)return 'busy';
  const rec=secRecord(a.body,sec,Date.now());if(!rec)return 'busy';if(!await secPut(rec))return NAPI.off?'off':'nodb';NAPI.ok.add(sec);NAPI.gone=false;return 'ok'}
// Removing a county's saved map removes the saved areas that hold its parcels or meet its box.
// All at once: every area is off the map right away, however long the phone takes over the first delete.
async function secDropCounty(c){const w=[];for(const s of SECS.slice()){const bb=[tLon(s.x,13),tLat(s.y+s.n,13),tLon(s.x+s.n,13),tLat(s.y,13)];
  const ks=Object.keys(s.names);if(ks.some(p=>fipsOf(p)===c.fips)||(!ks.length&&c.bbox&&meets(c.bbox,bb)))w.push(secDrop(s))}await Promise.all(w)}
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
  if(lost){NAPI.t.clear();NAPI.l.clear();NAPI.pt.clear();await secSweep()}
  if(gained){NAPI.l.clear();NAPI.pt.clear();if(!was)await namesFilesDrop();napiLabels()}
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
// Owner labels (mb16; S126A step 2): one point per ownership shape, from the names API's answers only (lblFeats: label
// tiles' and saved areas' pt rows, a member parcel ID p each; an own tile's point with p is dropped unread), the text
// from nameOf for that same parcel ID at draw time. No name -> no label: a parcel the lookup doesn't name (blank,
// redacted, removed, decoy), an answer that expired, names off, a lookup that was refused or failed. Rebuilt on idle and
// whenever the names in memory change (LBLN: an answer, the TTL, names off, a saved area written or dropped).
// Public land (PL1): a merged public shape's point carries only its tax-roll class c and county f, worded by publicOwner
// (no names file, no names API lookup), and only while the manifest lists that county's names (the own file comes only
// with them) and the names API isn't off (pubLabel).
// MB-L4 (Milwaukee has ~95k label points; sending all of them, JSON-compared, on every idle froze the page for up to
// 2.6 s on a phone): labels are built from OWNZ - .5 (so they're ready when the layer starts at OWNZ), at most one per
// LBLC cell (48 x 20 px, OL1; from z16 LBLC16, 12 x 12 px, OL4) of a grid fixed to the map (Web Mercator world pixels at the zoom rounded down to a half step,
// lblCell), only for whole cells inside the view plus LBLM of its size on each side (a cell is in or out as a whole, so
// its label doesn't change as the edge moves), and rebuilt only when the view, the zoom, LBLG (an own tile of the zoom in
// use loaded, ownTile) or LBLN (loadNames ran) changed since the last build (LBLR). The point a cell keeps: the lowest
// placement order r, then the most room d, then the lowest parcel ID (stable). Below OWNZ - .5, or without names, the
// source is emptied (once), so the clearing rules above still hold.
// OL1 (owner Dec 6: labels should scale like onX; UI/UX 2026-12-06): every ownpt point carries d, the shape's inscribed
// radius at the point in metres (the build's label_spot; a lower bound on the public label grid). A label shows only
// where it has room on screen: 2 d in screen px (lblRoom, at the half-step zoom refreshLabels passes and the point's
// latitude) >= lblFit(z) (60 px at z13 to 64 at z15; from z16 LBLFIT16 and the fit of OL4 below), so labels don't sit across property lines and zoomed out only
// the big blocks carry a name. A group's floor point (b = 1, its deepest pole, which MB-L1 always labels) skips the room
// minimum from z16, so an owner whose only shape is a 5 m strip still gets its one label once it fits, at the top zoom at the latest (OL4; still sorted by d;
// but a lot too narrow for a label along itself, under about 6.5 m, can lose its last resort to a neighbour's label: the tap names the owner; OL7). A point without a numeric d (an own file built before OL1: the deploy before the next Map
// data run, a restored last-good county, an offline save) keeps the pre-OL1 rules: always eligible, after every point
// with d in its cell and in the sort, at the base size (m 0). d is no privacy gate (names are gated by nameOf / pubLabel).
// OL1b (QA 2026-12-06): z13 showed 1 owner label on a phone, so the room needed rises from LBLFIT13 (60 px) at z13 to
// LBLFIT (64 px) at z15 (lblFit). Not lower: at 44.86 N a 40-acre lot is ~59 px across at z13, so 48 px let in every 40
// (14 labels, 7 wider than their lot, measured on the live data). Below z16 a label also needs the room its text
// takes (lblW: LBLEM em per character at the zoom's base size, capped at its wrap w, lblWw), so a name doesn't spill
// out of its lot (chief: <= 10 % wider than their lot at any half step). From z16 the page lays the label out itself
// (OL4, below lblText): a floor point (b = 1) skips only the LBLFIT16 minimum, never the fit.
const LBLM=.25,LBLC=[48,20],LBLC16=[12,12],LBLFIT=64,LBLFIT13=60,LBLFIT16=28,LBLBIG=140,LBLMIN=15,LBLEM=.62;
const lblFit=z=>z>=16?LBLFIT16:Math.min(LBLFIT,LBLFIT13+(LBLFIT-LBLFIT13)*Math.max(0,z-13)/2);
// Room in screen px of a point with inscribed radius d metres at latitude y and zoom z (512 px tiles, like MapLibre's).
const lblRoom=(d,y,z)=>2*d*2**z/(78271.517*Math.cos(y*Math.PI/180));
// OL1 label size: 11.5 / 12.5 / 14 px at z13 / 15 / 17, one step bigger where the shape has >= LBLBIG px of room at that
// zoom (m = the room at z0, so m * 2^z is the room at z), never over 16 px. Data-driven inside the zoom interpolate.
const LBLSZ=[[13,11.5,12.5],[14,12,13],[15,12.5,13.5],[16,13,15],[17,14,16]];
const lblSize=()=>['interpolate',['linear'],['zoom'],...LBLSZ.flatMap(([z,a,b])=>[z,['case',['has','s'],['get','s'],['>=',['get','m'],LBLBIG/2**z],b,a]])];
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
// OL4 (owner Dec 10: in a subdivision at z16-17 labels wider than their lot sat across the property lines and the
// collision then dropped the neighbours' labels; a third of the lots had no name). The harness count behind it (a made-up
// subdivision, 1280 px, z17): 77 named lots, 77 passed the room rules, 74 left by the cell limit, 46 drawn, 29 of those
// wider than their lot; at z16 317 / 282 / 194 / 63, all 63 wider. The cause was the two OL1b exemptions (a floor point
// under LBLMIN from z16, every floor point at z17, drawn at the full size whatever the lot), then the 48 x 20 px cell.
// From z16 every point with a room number is laid out by the page to fit its own lot (lblLay) or is not drawn:
// - room (lblRoomy): the label's box plus LBLPAD16 on each side (own-label's text-padding from z16) lies inside the
//   inscribed circle (2 (d - 0.5) px across: d is rounded to whole metres, so the real radius can be half a metre
//   less), or inside the own shape under the point (lblShapes: the outlines the map already
//   draws, so a lot wider than it is deep has the room it really has). Two neighbours' collision boxes then each stay
//   in their own lot and neither drops the other;
// - lines are broken here at spaces (lblLays: first about LBLWRAP16 em wide on up to 3 lines, then narrower on up to
//   LBLLINES lines, then wider on fewer) and sent as line breaks in t, with w = LBLW16 so MapLibre adds none; widths are
//   the font's own advances (LBLADV: noto-medium's, in em, for the capitals own-label draws, + LBLLS letter spacing; a
//   character not in the table counts LBLEM), not the LBLEM average, which is 25 % short on a word of M and W;
// - the size s steps down 1 px at a time from the zoom's size (lblPx) to LBLSMIN (10 px, the smallest that reads); the
//   whole label text is tried at every size first, then the shorter forms of round 2 (below);
// - nothing fits: the label waits for the zoom where it does. Only an owner's floor point (b = 1) at the map's top zoom
//   (LBLTOP = maxZoom, MB-L1: every named owner is labelled once) is still drawn, cut (lblCut, round 2 below); the tap
//   panel has the full name. Not every one: a lot too narrow for a label along itself (under about 6.5 m; OL7 below
//   lblShapes) can lose that label to a neighbour's. Public land's label is never cut.
// Cells from z16 are LBLC16 (12 x 12 px: its diagonal is under LBLFIT16, so two lots with room never share one; 24 x 12
// before round 2, which dropped 8 of 82 labels turned up 9-10 m lots in the harness's city blocks at z17).
const LBLSMIN=10,LBLPAD16=2,LBLLH=1.1,LBLLS=.03,LBLLINES=4,LBLWRAP16=7,LBLW16=40,LBLTOP=17;
const LBLADV={A:.625,B:.625,C:.625,D:.708,E:.542,F:.5,G:.708,H:.708,I:.333,J:.25,K:.625,L:.5,M:.917,N:.75,O:.75,P:.583,Q:.75,R:.625,S:.542,T:.542,U:.708,V:.583,
  W:.917,X:.583,Y:.542,Z:.542,0:.542,1:.542,2:.542,3:.542,4:.542,5:.542,6:.542,7:.542,8:.542,9:.542,' ':.25,'&':.708,'+':.542,'.':.25,',':.25,'-':.292,"'":.208,'/':.375,'…':.792};
// Width of a string in em as own-label draws it (upper case).
const lblEm=t=>{let w=0;for(const c of String(t).toUpperCase())w+=(LBLADV[c]||LBLEM)+LBLLS;return w};
const lblWords=t=>String(t).split(/\s+/).filter(Boolean);
// The ways to set t's words on lines, in the order lblLay tries them, each {ls: the lines, mx: the widest in em} and as
// narrow as its line count allows: first LBLWRAP16 em wide (wider for a longer word, or to keep it under LBLLINES
// lines), then narrower with more lines (at most LBLLINES), then wider with fewer, down to one line.
function lblLays(t){const ws=lblWords(t),em=ws.map(lblEm),sp=lblEm(' '),out=[];if(!ws.length)return out;
  const fill=c=>{const ls=[];let cur='',w=0,mx=0;ws.forEach((v,i)=>{if(cur&&w+sp+em[i]<=c){cur+=' '+v;w+=sp+em[i]}else{if(cur)ls.push(cur);cur=v;w=em[i]}mx=Math.max(mx,w)});
    ls.push(cur);return {ls,mx}};
  const even=o=>{for(let i=0;i<8;i++){const q=fill(o.mx-1e-6);if(q.ls.length!==o.ls.length||q.mx>=o.mx)break;o=q}return o};
  let c=Math.max(LBLWRAP16,...em),o=fill(c);while(o.ls.length>=LBLLINES&&c<LBLW16){c+=.5;o=fill(c)}
  const base=even(o);
  for(let q=base;q.ls.length<=LBLLINES;){out.push(q);const n=fill(q.mx-1e-6);if(n.mx>=q.mx)break;q=even(n)}
  for(let k=base.ls.length-1;k>=1;k--){while(fill(c).ls.length>k&&c<LBLW16)c+=.5;const q=fill(c);if(q.ls.length>k)break;out.push(even(q))}
  return out.filter(o=>o.ls.length===1||o.ls.every(l=>l.length>LBLFRAG||l[0]==='+'))}
const lblOut=(ls,s)=>({t:ls.join('\n'),s,W:Math.max(...ls.map(lblEm))*s,H:ls.length*LBLLH*s});
// The room test for one point: (W, H) -> does a label box of W x H px centred on the point, with LBLPAD16 around it,
// fit. R: the inscribed circle's diameter in px (the box's corners stay inside the circle, so it holds for a lot at any
// angle); poly: () -> the test of the own shapes under the point (lblShapes) or null, asked only when the circle is too
// small. With poly the test has v: the same for the label turned a quarter turn (its box H wide and W tall, in the shape),
// o: the same for the label along the shape's own axis (OL7: {sh}, how far along the axis it slid to fit, or false; text up to LBLAXW px
// wide), x: the same square to that axis (OL9: {sh, an}, an the angle), ax(): that axis (null without a shape), sl(W): the way of a label W wide that fits nowhere
// ({sh, an?}: along the axis, or square to it where the lot is longer that way, OL9).
const lblRoomy=(R,poly)=>{let P;const sh=()=>P===undefined?(P=poly?poly():null):P,F=(W,H)=>{const w=W+2*LBLPAD16,h=H+2*LBLPAD16;if(w*w+h*h<=R*R)return true;const q=sh();return !!(q&&q(w,h))};
  if(poly){F.v=(W,H)=>{const q=sh();return !!(q&&q(H+2*LBLPAD16,W+2*LBLPAD16))};F.ax=()=>{const q=sh();return q&&q.o&&Number.isFinite(q.ax)?q.ax:null};
    F.o=(W,H)=>W<=LBLAXW&&F.ax()!=null&&sh().o(W+2*LBLPAD16,H+2*LBLPAD16);F.x=(W,H)=>W<=LBLAXW&&F.ax()!=null&&!!sh().x&&sh().x(W+2*LBLPAD16,H+2*LBLPAD16);F.sl=W=>F.ax()!=null&&sh().sl?sh().sl(W+2*LBLPAD16):{sh:0}}return F};
// OL4 round 2 (QA on live, Dec 10: with the fit alone a subdivision showed 3 of 235 names at z16, about 20 % at z16.5
// and all of them only at z17; and on narrow lots the cut labels were one- and two-letter fragments). Shorter forms are
// tried before a label waits, and the text may run up the lot:
// - forms, in order (lblForms): the whole label text; the first owner + " +N"; the owner's key word + " +N"; the key
//   word alone. The key word (lblKey) is the first owner's surname where the page can tell, else the first word: a
//   company or public body and a name with a comma keep their first word (round 3 below: an organisation its leading words); for people the word order is voted
//   per county in each label build (lblOrder: two owners of one parcel who share their last word but not their first
//   say "surname last", the reverse says "surname first"; LBLVOTE votes and twice the other side, else the first word);
//   initials and suffixes (LBLSUF) are never the key word;
// - every form is tried level first, each at every size; only when none fits level, not even the key word at LBLSMIN,
//   the forms are tried again turned a quarter turn (ro = -90, own-label's text-rotate; it reads upward): a lot deeper
//   than wide. Turned, the box must fit the lot's own shape (the circle has no long side); own-label turns a quarter
//   turn only, because MapLibre's collision box is the turned label's upright bounding box, so any other angle would
//   reach over the neighbours and drop their labels. A turned label doesn't move off its point (a = 0). OL7: when no
//   form fits a quarter turn round either, the forms are tried along the lot's own axis (below lblShapes);
// - public land keeps its whole label text (no key word: "State" says nothing), level or turned;
// - no line of LBLFRAG (2) characters or fewer (an initial alone on a line), except "+N", unless it is the whole label;
// - the top zoom's last resort (lblCut) is one line: the key word cut to as many letters as fit, never under LBLCUT (3)
//   and an ellipsis, level, turned or along the lot's axis; when even that doesn't fit, those LBLCUT letters and the
//   ellipsis are drawn anyway (MB-L1: every named owner is labelled once, but where it loses to a neighbour's label),
//   along the lot's axis (OL7), placed after every label that fits (round 4: public land's too), and can reach a few
//   px over the lot (its box with the padding is about 34 x 15 px, 14 x 6.5 m at the top zoom).
const LBLFRAG=2,LBLCUT=3,LBLVOTE=3;
// Round 3 (QA on live, Dec 11: of 212 key-word labels in 7 counties about 9 % were a given name, 15 of those 19 from a
// trust named after a person; 5 % a generic word: WEST, EAST, IN, BIG, CO, FIRST, BANK; 3 % two letters: HW, LE):
// - LBLSUF words are never part of a name: JR, HW, JT, DATED, "ET AL" and the like; LBLTAIL words are dropped from a
//   name's end while three words or more are left (EST, INT, LIV, TR). LE and IN at the end of three words or more can
//   be a suffix (life estate) or the surname, so the key word is then the last two words (OAK LE, ANN LE);
// - a trust, estate or living trust named after a person (an LBLTRUST word and no organisation word) is that person:
//   the words before the first trust word (after it when none come before: ESTATE OF ...), and the surname by the
//   county's order, like any person's;
// - any other organisation (lblOrgish) has no single key word unless its first word says something: its key forms are
//   its leading words, as many as fit, down to two; down to one only when that word is over two letters and no generic,
//   direction or legal word (lblGeneric); never ending in OF or a surname particle (VAN). Else the label waits. A
//   two-word name ending in a word that can also be a surname (LBLWEAK: CHURCH, NATION, BANK ...) may be a person:
//   it votes like one and has no key word (it waits whole: neither a bare JOHN nor a bare BANK);
// - a key word of two letters or fewer is drawn only as a person's surname by position.
// Round 4 (QA on live, Dec 11, main 9131dad: two trusts written "... RV TRUST" / "... LV TRUST" showed RV and LV):
// - trust type codes are trust words (RV, LV, LT, RT, RLT, JRT, IRRV, REVOC ...); any other word of two letters or
//   fewer right before a trust word is a code or a short surname, so it is shown with the word before it (OAKLEAF QX,
//   BO NG), alone only when it is the person's only word (NG TRUST);
// - BROS, BROTHERS, SONS, SISTERS and DAUGHTERS (LBLKIN) in a name with no organisation word: the people are the
//   words before the first of them (OAKLEAF BROS, JOHN OAKLEAF & SONS: OAKLEAF); when one of those words is generic
//   (WEST BEND BROS) they are shown together or, one word, not at all. The kin word itself is never a key word, and
//   such a name doesn't vote. With an organisation word (LITTLE SISTERS OF THE ..., ... BROS LLC): the leading words;
// - the owner's name ends at C/O, DBA, D/B/A, AKA, FKA, NKA, ATTN or % (LBLSTOP; a name that starts with one starts
//   after it): what follows is a care-of address or another name, so no key word, comma or vote comes from it. The
//   label's whole text is unchanged.
// - a last resort that doesn't fit (lblCut's x) is placed after every label that fits, public land's too (k from
//   30100: the roomier of two last resorts first), and in a map cell it loses to any label that fits.
const LBLSUF=/^(?:JR|SR|II|III|IV|ETAL|ETUX|ETVIR|HW|H&W|H\/W|JT|JTWROS|JTS|TTEE|TTEES|TRUSTEES?|DTD|DATED|UTD|UAD|UTA|U\/A|U\/D\/T|U\/T\/A|UNDER|AS|NO|AKA|FKA|NKA|DBA|AND)$/,LBLTAIL=/^(?:EST|INT|LIV|TR|SURV|ETC)$/,LBLSOFT=/^(?:LE|IN)$/;
const LBLTRUST=/^(?:TRUST|TR|TRST|ESTATE|EST|LIVING|LIV|REVOCABLE|REV|IRREVOCABLE|IRREV|IRR|FAMILY|FAM|JOINT|MARITAL|SURVIVORS?|SURVIVORSHIP|LIFE|TESTAMENTARY|DECLARATION|AGREEMENT|HEIRS|DECEASED|DECD|TRUSTS|RV|LV|LT|RT|RLT|JRT|JLT|FLT|IRRV|IRREVOC|REVOC)$/,LBLKIN=/^(?:BROS|BROTHERS|SONS|SISTERS|DAUGHTERS)$/;
const LBLWEAKW='BANK|CHURCH|PARISH|CLUB|LODGE|LEGION|FARM|HOMES|UNION|FUND|GROUP|CREDIT|SOCIETY|NATION|COMMUNITY|TRIBE|CITY|VILLAGE|TOWN|COUNTY|STATE|SCHOOL|DISTRICT|COLLEGE|AMERICA|AMERICAN|NATIONAL|UNITED|DAIRY|RANCH|ACRES';
const LBLORGW='LLC|LLP|LLLP|LP|INC|CORP|CORPORATION|CO|COMPANY|LTD|DIOCESE|CONGREGATION|MINISTRIES|LUTHERAN|CATHOLIC|METHODIST|BAPTIST|CEMETERY|ASSN|ASSOC|ASSOCIATION|ASSOCIATES|FARMS|ORCHARDS|PROPERTIES|HOLDINGS|INVESTMENTS|PARTNERS|PARTNERSHIP|ENTERPRISES|VENTURES|REALTY|RENTALS|APARTMENTS|CONDOMINIUMS?|DEVELOPMENT|MANAGEMENT|CONSTRUCTION|BUILDERS|SERVICES|INDUSTRIES|MUTUAL|INSURANCE|INS|SAVINGS|FOUNDATION|COOP|COOPERATIVE|UTILITIES|ELECTRIC|RAILROAD|RAILWAY|DIST|UNIVERSITY|HOSPITAL|AUTHORITY|COMMISSION|CONSERVANCY|DEPARTMENT|DEPT|WISCONSIN|USA|OF|THE|'+LBLWEAKW;
const LBLORGX=new RegExp('^(?:'+LBLORGW+')$'),LBLWEAK=new RegExp('^(?:'+LBLWEAKW+')$');
const LBLGEN=/^(?:WEST|EAST|NORTH|SOUTH|NORTHERN|SOUTHERN|EASTERN|WESTERN|NORTHWEST|NORTHEAST|SOUTHWEST|SOUTHEAST|CENTRAL|MIDWEST|UPPER|LOWER|BIG|LITTLE|GREAT|NEW|OLD|FIRST|SECOND|THIRD|ONE|TWO|ALL|HILL|HILLS|LAKE|LAKES|RIVER|VALLEY|RIDGE|ESTATE|ESTATES|MC|MAC|ST|SAINT|MT|MOUNT|FORT|PORT|LAND|LANDS|FOR|AT|ON|BY|TO|IN|AN|MY|OUR)$/;
// A name's words for the key word: upper case, punctuation dropped, without initials, "&", "ET AL" / "ET UX" / "ET VIR"
// and LBLSUF words; then without its LBLTAIL end.
const LBLSTOPW='(?:(?:^|\\s)(?:C\\/O|D\\/B\\/A|DBA|A\\/K\\/A|AKA|F\\/K\\/A|FKA|N\\/K\\/A|NKA|ATTN)(?=[\\s:.]|$)|%)',LBLSTOP=new RegExp(LBLSTOPW+'.*$'),LBLSTOP0=new RegExp('^'+LBLSTOPW+'[:.]?\\s*');
const lblHead=v=>String(v).toUpperCase().replace(LBLSTOP0,'').replace(LBLSTOP,'').replace(/[\s,;]+$/,'');
const lblNameWords=v=>{const w=lblHead(v).replace(/[.,;]/g,' ').replace(/(?:^| )ET +(?:AL|UX|VIR)(?= |$)/g,' ').split(/\s+/).filter(w=>w.length>1&&!LBLSUF.test(w)&&/[A-Z]/.test(w));
  while(w.length>2&&LBLTAIL.test(w[w.length-1]))w.pop();return w};
// Name words w are an organisation's (not a person's, not a trust on a person): an organisation word, but for a two-word
// name that only ends in one that is also a surname (JOHN CHURCH), and but for OF / THE next to a trust word.
const lblOrgish=w=>{const t=w.some(x=>LBLTRUST.test(x)),o=w.filter(x=>LBLORGX.test(x)&&!(t&&/^(?:OF|THE)$/.test(x)));
  return o.length>0&&!(o.length===1&&w.length===2&&!t&&LBLWEAK.test(w[1]))};
// A two-word name that ends in such a word (JOHN CHURCH or MAPLE BANK: a surname or not) has no key word: it waits whole.
const lblWeak2=w=>w.length===2&&LBLWEAK.test(w[1])&&!LBLORGX.test(w[0])&&!LBLTRUST.test(w[0]);
// One vote on a county's word order from two owners of one parcel: 'l' surname last, 'f' surname first, '' none.
function lblVote(n){if(!n||n.length!==2||n.some(v=>/,/.test(lblHead(v))))return '';const a=lblNameWords(n[0]),b=lblNameWords(n[1]);
  if(a.length<2||b.length<2||[a,b].some(w=>lblOrgish(w)||w.some(x=>LBLTRUST.test(x)||LBLKIN.test(x))))return '';const f=a[0]===b[0],l=a[a.length-1]===b[b.length-1];return f===l?'':l?'l':'f'}
// The key forms of owner names n, longest first (last: the county's people are written surname last): one word or a
// surname with its particle for a person, a comma name and a trust named after a person; the leading words for any
// other organisation; none for a name of initials or an organisation whose first words say nothing alone.
// A leading THE is skipped; "CITY OF X" (LBLOF) gives X, all its words (none when X is one generic word: STATE OF
// WISCONSIN waits); a surname particle (LBLPART) keeps the word it belongs to (VAN DYKE, ST PAUL, MC DONALD; MC and
// MAC only with two words after them, so "MAC, JOHN" is MAC).
const LBLOF=/^(?:CITY|TOWN|VILLAGE|COUNTY|STATE|UNIVERSITY|DIOCESE|ARCHDIOCESE|BOARD|DEPARTMENT|DEPT)$/,LBLPART=/^(?:VAN|VON|DE|DEN|DER|DU|DI|DEL|LA|LE|ST|TEN|TER|MC|MAC)$/;
const lblGeneric=w=>w.length<=LBLFRAG||LBLGEN.test(w)||LBLORGX.test(w)||LBLTRUST.test(w)||LBLKIN.test(w)||LBLSUF.test(w)||LBLTAIL.test(w)||LBLSOFT.test(w);
function lblKeys(n,last){const v=lblHead(n[0]),comma=/,/.test(v);let w=lblNameWords(v);if(w[0]==='THE')w.shift();if(!w.length)return [];
  if(w[1]==='OF'&&LBLOF.test(w[0]))return w.length>3||(w.length===3&&!lblGeneric(w[2]))?[w.slice(2).join(' ')]:[];
  const first=()=>{let i=0;while(i<w.length-1&&LBLPART.test(w[i])&&!(/^MA?C$/.test(w[i])&&w.length-i<3))i++;return [w.slice(0,i+1).join(' ')]};
  if(lblOrgish(w)){const out=[];for(let k=Math.min(w.length-1,4);k>=1;k--){const e=w[k-1];if(/^(?:OF|THE|FOR|AT|ON|BY|TO|IN)$/.test(e)||LBLPART.test(e)||(k===1&&lblGeneric(e)))continue;out.push(w.slice(0,k).join(' '))}return out}
  if(comma)return first();if(lblWeak2(w))return [];
  const ki=w.findIndex(x=>LBLKIN.test(x));if(ki>=0){const b=w.slice(0,ki);if(!b.length)return [];if(b.some(x=>lblGeneric(x)&&!LBLTRUST.test(x)&&!/^(?:OF|THE)$/.test(x)))return b.length>1?[b.join(' ')]:[];w=b}
  let two=false;const ti=w.findIndex(x=>LBLTRUST.test(x));if(ti>=0){const strip=a=>a.filter(x=>!LBLTRUST.test(x)&&!/^(?:OF|THE)$/.test(x)),b=strip(w.slice(0,ti));two=b.slice(-1).some(x=>x.length<=LBLFRAG);w=b.length?b:strip(w.slice(ti));if(!w.length)return []}
  if(!last)return first();
  if(two||(w.length>2&&LBLSOFT.test(w[w.length-1])))return [w.slice(-2).join(' ')];
  let i=w.length-1;while(i>0&&LBLPART.test(w[i-1]))i--;return [w.slice(i).join(' ')]}
// The key word: the shortest key form ('' when there is none).
const lblKey=(n,last)=>{const k=lblKeys(n,last);return k.length?k[k.length-1]:''};
// The label texts to try, each shorter (in em) than the one before; K: the key word.
function lblForms(n,last){const T=lblText(n),N=n.length-1,S=N?lblText([n[0]])+' +'+N:T,ks=lblKeys(n,last),K=ks.length?ks[ks.length-1]:'',out=[T];
  for(const t of [S].concat(...ks.map(k=>[N?k+' +'+N:'',k])))if(t&&lblEm(t)<lblEm(out[out.length-1]))out.push(t);return {out,K}}
// The top zoom's last resort: the key word K on one line at LBLSMIN, cut to the most letters (LBLCUT at least) that fit
// the room F with an ellipsis, level, turned, along the lot's axis or square to it (lblWays); nothing fits: LBLCUT letters and the ellipsis (K whole when that is no
// longer), and it is marked x: it doesn't fit, so it is placed after every label that does (k from 30100: after
// public land's labels too; of two last resorts the roomier first) and loses its cell to any label that fits (e). It
// is still drawn however far it reaches (QA on live, Dec 11: 31 of 42 such labels in one view reached 2.5 to 3.5 px
// over the line; a lot without a name is worse). OL7: with the lot's shape it runs along the lot's axis, slid along it
// to the lot's middle where the point sits near an end (F.sl), so it reaches over the line least (OL9: square to the axis
// where the lot runs longer that way through the point, a flag lot's arm); and every last resort
// is a line feature (level without a shape), drawn by own-label-axis after every label own-label drew.
// lblWays: the ways a label is tried, in order: level, a quarter turn, along the lot's axis, square to it (OL9). lblTurn
// marks the layout o with its way (ro -90; an: the angle, the axis unless g has its own, sh: the slide g gave).
const lblWays=F=>[[F,0],...(F.v?[[F.v,-90]]:[]),...(F.o?[[F.o,'ax']]:[]),...(F.x?[[F.x,'ax']]:[])],lblTurn=(o,ro,F,g)=>ro==='ax'?Object.assign(o,{an:g&&g.an!=null?g.an:F.ax(),sh:g&&g.sh||0}):ro?Object.assign(o,{ro}):o;
function lblCut(K,F){const s=LBLSMIN,c=[...String(K).replace(/\s+/g,' ').trim()],H=LBLLH*s,j=k=>c.slice(0,k).join('').trimEnd()+'…';if(!c.length)return null;
  const k0=(()=>{let m=0,i=0;for(;i<c.length&&m<LBLCUT;i++)if(c[i]!==' ')m++;return i})();
  for(let k=c.length-1;k>=k0;k--){const t=j(k),W=lblEm(t)*s;for(const [G,ro] of lblWays(F)){const g=G(W,H);if(g)return lblTurn(lblOut([t],s),ro,F,g)}}
  const o=lblOut([c.length<=k0+1?c.join(''):j(k0)],s);o.x=1;return F.ax&&F.ax()!=null?lblTurn(o,'ax',F,F.sl(o.W)):o}
// The layout of owner names n at zoom z (the half step ownLabels works at) in the room F (lblRoomy): {t, s, W, H, ro?, an?, sh?}
// (text with its line breaks, size, width and height in px, ro -90 when turned, an and sh when along the lot's axis or square to it, OL9: an is the label's own angle), or null when nothing fits (cut: then
// draw the key word, or a name of initials, cut, the owner's floor point at LBLTOP). big: the room step of lblPx. last: the county's word
// order (lblOrder). key: an owner's names (the shorter forms and the cut apply). lc: a Map that keeps each text's layouts for one label build (never longer: it holds label
// text). A text that fits at no layout at LBLSMIN fits at no size, so it is dropped after that one pass.
function lblLay(n,z,big,F,cut,lc,last,key){const s0=lblPx(z,big),{out,K}=key?lblForms(n,last):{out:[lblText(n)],K:''};
  for(const [G,ro] of lblWays(F))for(const t of out){let C=lc&&lc.get(t);if(!C){C=lblLays(t);if(lc)lc.set(t,C)}
    if(!C.some(l=>G(l.mx*LBLSMIN,l.ls.length*LBLLH*LBLSMIN)))continue;
    for(let s=s0;;s=Math.max(LBLSMIN,s-1)){for(const l of C){const g=G(l.mx*s,l.ls.length*LBLLH*s);if(g)return lblTurn(lblOut(l.ls,s),ro,F,g)}if(s<=LBLSMIN)break}}
  return cut?lblCut(K||out[0],F):null}
// The word order of people's names by county for one label build: a Set of the county codes (a parcel ID's first three
// characters) written surname last (lblVote: LBLVOTE votes at least and twice the votes for surname first; one vote
// per parcel, however many label points it has). keep: a Set the result is added to (refreshLabels passes LBLORD, so a
// county once voted stays for the session and a lot's short label doesn't change with the view; county codes only).
function lblOrder(feats,look,keep){const v=new Map(),out=keep||new Set(),did=new Set();if(!look)return out;
  for(const f of feats){const p=f&&f.properties&&f.properties.p;if(!p||did.has(String(p)))continue;did.add(String(p));const r=lblVote(look(String(p)));if(!r)continue;const k=String(p).slice(0,3),c=v.get(k)||{l:0,f:0};c[r]++;v.set(k,c)}
  for(const [k,c] of v)if(c.l>=LBLVOTE&&c.l>=2*c.f)out.add(k);return out}
// The own shapes (fs: the own layer's polygon features, lon / lat) as a room test by point: (x, y) -> null (no shape
// there) or (W, H) -> a box of W x H px at zoom z centred on the point lies inside every shape the point is in (no edge
// meets the box; every, not any: where shapes overlap, a condominium unit over its common land, the smaller one rules;
// pieces with one shape number o count as one shape). Shapes are kept in world pixels at z in a LBLSG px grid; a shape over more than LBLSMAX cells (a farm, a
// forest) is left out: the circle's room is plenty there; so is a shape wholly outside box ([w, s, e, n], the label
// build's view + margin). A lot cut by a tile edge is two features, each with the
// tile's buffer, both with the shape's number o, and the pieces of one shape are joined (round 2: QA saw 4 of 9 tile-edge lots with
// a smaller label than their neighbours): a box that fits no single piece (the pieces under the point or not) is cut in two, 1 px inside a piece's own
// bounding box (where a tile edge cut it), and each part must fit a piece, its middle inside it (cut twice at most: a lot on a tile corner). While a zoom's tiles load,
// the map can hold a second, coarser copy of a lot under the same number: the roomier copy then rules until the tile arrives and the labels are rebuilt;
// pieces that don't overlap there (no buffer) fall back to the circle. Shapes only: no name or ID is read here.
const LBLSG=128,LBLSMAX=64;
// OL7 (owner: zoomed-in lots without a name; QA on live, Dec 11: 65 last resorts in one isthmus view, 51 over the lot
// line, 10 dropped by a neighbour's): text along the lot. A label that fits no form level or a quarter turn round is
// tried along its lot's own axis (lblShapes' T.o: the box at the axis' angle inside every shape the point is in, slid
// along the axis up to LBLAXN / 2 steps of LBLAXS px when the point sits near an end; an edge counts as outline unless
// the shape is on both sides of it LBLAXE px away, which is how a tile edge's cut through a lot is told from its
// outline). Such a label is a line feature (lblLine: LBLAXL text widths + 2 sizes long, so the text still has its line
// when the map zooms out a whole step before the labels are rebuilt) that the layer own-label-axis draws along the line:
// MapLibre's collision circles follow line text, so neighbours on narrow lots keep their labels. That layer sits right
// below own-label, so it is placed after it; every last resort is a line feature too. Text wider than LBLAXW px is not
// tried (the line must stay inside the label source's tile buffer). lblAx: the long axis of a lot (g: the pieces of one shape, world
// px, y down) as an angle in radians, the way own-label-axis draws along it: 0 level, negative turned counter-clockwise.
// It is the direction most of the outline runs in: the edge whose direction, give or take LBLAXT (5 degrees), holds the
// most outline length (so the two long sides of a lot add up, a side split by a neighbour's corner counts whole, and
// ends that are not square to the sides, a lot on a street crossing at an angle, don't pull it), then the
// length-weighted mean of those edges (each direction doubled, so opposite sides agree); edges where a tile edge cut
// the lot (on a side of the piece's bounding box, when the shape has more than one piece) are left out. Text reads
// left to right; within LBLAXUP of upright it reads upward (like the quarter turn, so one block's lots a degree either
// side of upright don't alternate; the flip is at 10 degrees past upright instead, where a block's lots can still differ).
// OL9: when no form fits along the axis either, the forms are tried square to it (lblShapes' T.x), slid the same way: an
// L-shaped or flag lot whose outline runs mostly one way while the room at its point runs the other (two of the last
// resorts a Milwaukee view dropped were such lots, about 85 x 21 px where the label sits), and a lot whose point is a px
// or two too near a side for the level form.
const LBLAXUP=10*Math.PI/180,LBLAXT=5*Math.PI/180,LBLAXE=.75,LBLAXW=200,LBLAXL=2,LBLAXS=4,LBLAXN=9;
const lblUp=a=>a>Math.PI/2-LBLAXUP?a-Math.PI:a;
function lblAx(g){const es=[],E=.01,cut=(o,p,q)=>g.length>1&&((Math.abs(p[0]-q[0])<E&&(Math.abs(p[0]-o.a)<E||Math.abs(p[0]-o.c)<E))||(Math.abs(p[1]-q[1])<E&&(Math.abs(p[1]-o.b)<E||Math.abs(p[1]-o.d)<E)));
  for(const skip of [true,false]){for(const o of g)for(const r of o.P)for(let i=1;i<r.length;i++){const p=r[i-1],q=r[i];if(skip&&cut(o,p,q))continue;const x=q[0]-p[0],y=q[1]-p[1],l=Math.hypot(x,y);if(!l)continue;
      es.push([Math.atan2(y,x),l,(x*x-y*y)/l,2*x*y/l])}if(es.length)break}
  const near=(a,b)=>{let d=Math.abs(a-b)%Math.PI;if(d>Math.PI/2)d=Math.PI-d;return d<=LBLAXT};let best=null,bs=0,sx=0,sy=0;
  for(const e of es){let s=0;for(const f of es)if(near(e[0],f[0]))s+=f[1];if(s>bs+1e-9){bs=s;best=e}}if(!best)return 0;
  for(const f of es)if(near(best[0],f[0])){sx+=f[2];sy+=f[3]}
  return lblUp(Math.atan2(sy,sx)/2)}
// World pixels of lon / lat at zoom z (512 px tiles, like MapLibre's), and the line own-label-axis draws a label along:
// len px long at zoom z through the point at angle an, as [[lon, lat], [lon, lat]].
const lblWorld=(x,y,z)=>{const W=512*2**z,sy=Math.sin(Math.max(-85.05,Math.min(85.05,y))*Math.PI/180);return [(x+180)/360*W,(.5-Math.log((1+sy)/(1-sy))/(4*Math.PI))*W]};
function lblLine(x,y,z,an,len,sh){const W=512*2**z,c=Math.cos(an),s=Math.sin(an),p=lblWorld(x,y,z),X=p[0]+(sh||0)*c,Y=p[1]+(sh||0)*s,ux=c*len/2,uy=s*len/2,
    ll=(X,Y)=>[Math.round((X/W*360-180)*1e7)/1e7,Math.round(Math.atan(Math.sinh(Math.PI*(1-2*Y/W)))*180/Math.PI*1e7)/1e7];
  return [ll(X-ux,Y-uy),ll(X+ux,Y+uy)]}
const lblSeg=(x1,y1,x2,y2,a,b,c,d)=>{if((x1<a&&x2<a)||(x1>c&&x2>c)||(y1<b&&y2<b)||(y1>d&&y2>d))return false;let t0=0,t1=1;const dx=x2-x1,dy=y2-y1;
  for(const [p,q] of [[-dx,x1-a],[dx,c-x1],[-dy,y1-b],[dy,d-y1]]){if(p===0){if(q<0)return false}else{const r=q/p;if(p<0){if(r>t1)return false;if(r>t0)t0=r}else{if(r<t0)return false;if(r<t1)t1=r}}}
  return [t0,t1]};
function lblShapes(fs,z,box){const W=512*2**z,cells=new Map(),byo=new Map(),px=(x,y)=>{const sy=Math.sin(Math.max(-85.05,Math.min(85.05,y))*Math.PI/180);
    return [(x+180)/360*W,(.5-Math.log((1+sy)/(1-sy))/(4*Math.PI))*W]},B0=box&&px(box[0],box[3]),B1=box&&px(box[2],box[1]);
  for(const f of fs||[]){const g=f&&f.geometry,ps=!g?[]:g.type==='Polygon'?[g.coordinates]:g.type==='MultiPolygon'?g.coordinates:[];
    for(const rings of ps){if(!Array.isArray(rings)||!Array.isArray(rings[0])||rings[0].length<4)continue;
      const P=rings.map(r=>r.map(c=>px(c[0],c[1])));let a=Infinity,b=Infinity,c=-Infinity,d=-Infinity;
      for(const [X,Y] of P[0]){if(X<a)a=X;if(X>c)c=X;if(Y<b)b=Y;if(Y>d)d=Y}if(!Number.isFinite(a+b+c+d)||(box&&(c<B0[0]||a>B1[0]||d<B0[1]||b>B1[1])))continue;
      const i0=Math.floor(a/LBLSG),i1=Math.floor(c/LBLSG),j0=Math.floor(b/LBLSG),j1=Math.floor(d/LBLSG);if((i1-i0+1)*(j1-j0+1)>LBLSMAX)continue;
      const o={P,a,b,c,d,o:f.properties&&f.properties.o};if(o.o!=null){const q=byo.get(o.o);if(q)q.push(o);else byo.set(o.o,[o])}for(let i=i0;i<=i1;i++)for(let j=j0;j<=j1;j++){const k=i+'/'+j,v=cells.get(k);if(v)v.push(o);else cells.set(k,[o])}}}
  const inside=(P,X,Y)=>{let h=false;for(const r of P)for(let i=0,j=r.length-1;i<r.length;j=i++)if((r[i][1]>Y)!==(r[j][1]>Y)&&X<(r[j][0]-r[i][0])*(Y-r[i][1])/(r[j][1]-r[i][1])+r[i][0])h=!h;return h};
  return (x,y)=>{const [X,Y]=px(x,y),v=cells.get(Math.floor(X/LBLSG)+'/'+Math.floor(Y/LBLSG)),hit=v?v.filter(o=>X>=o.a&&X<=o.c&&Y>=o.b&&Y<=o.d&&inside(o.P,X,Y)):[];
    if(!hit.length)return null;
    const G=new Map();hit.forEach((o,i)=>{if(o.o==null)G.set('#'+i,[o]);else G.set(o.o,byo.get(o.o))});
    const one=(o,a,b,c,d)=>a>=o.a&&c<=o.c&&b>=o.b&&d<=o.d&&inside(o.P,(a+c)/2,(b+d)/2)&&!o.P.some(r=>r.some((q,i)=>i>0&&lblSeg(r[i-1][0],r[i-1][1],q[0],q[1],a,b,c,d)));
    const fit=(g,a,b,c,d,n)=>g.some(o=>one(o,a,b,c,d))||n>0&&g.some(o=>[o.a+1,o.c-1].some(x=>x>a&&x<c&&fit(g,a,b,x,d,n-1)&&fit(g,x,b,c,d,n-1))||[o.b+1,o.d-1].some(y=>y>b&&y<d&&fit(g,a,b,c,y,n-1)&&fit(g,a,y,c,d,n-1)));
    const T=(w,h)=>{const a=X-w/2,b=Y-h/2,c=X+w/2,d=Y+h/2;return [...G.values()].every(g=>fit(g,a,b,c,d,g.length>1?2:0))};
    const gs=[...G.values()],ga=g=>{let a=Infinity,b=Infinity,c=-Infinity,d=-Infinity;for(const o of g){if(o.a<a)a=o.a;if(o.b<b)b=o.b;if(o.c>c)c=o.c;if(o.d>d)d=o.d}return (c-a)*(d-b)};
    T.ax=lblAx(gs.reduce((p,g)=>ga(g)<ga(p)?g:p));
    const ins=(g,x,y)=>g.some(o=>x>=o.a&&x<=o.c&&y>=o.b&&y<=o.d&&inside(o.P,x,y));
    // a point t of the way along the edge p-q lies inside the shape g on both sides of the edge: no outline there (a tile edge's cut)
    const open=(g,p,q,t)=>{const dx=q[0]-p[0],dy=q[1]-p[1],l=Math.hypot(dx,dy)||1,nx=-dy/l*LBLAXE,ny=dx/l*LBLAXE,x=p[0]+dx*t,y=p[1]+dy*t;return ins(g,x+nx,y+ny)&&ins(g,x-nx,y-ny)};
    // the room along the angle an (the axis, or square to it): {o, sl, len: the free run through the point}
    const along=an=>{const cs=Math.cos(an),sn=Math.sin(an);
    // the box w x h along it, its middle s px along it from the point, lies inside every shape
    const box=(s,w,h)=>{const cx=X+s*cs,cy=Y+s*sn,hw=w/2,hh=h/2;
      return gs.every(g=>g.every(o=>o.P.every(r=>r.every((q,i)=>{if(!i)return true;const p=r[i-1],ax=p[0]-cx,ay=p[1]-cy,bx=q[0]-cx,by=q[1]-cy,
        c=lblSeg(ax*cs+ay*sn,ay*cs-ax*sn,bx*cs+by*sn,by*cs-bx*sn,-hw,-hh,hw,hh);return !c||[c[0],(c[0]+c[1])/2,c[1]].every(t=>open(g,p,q,t))}))))};
    // the free run along it from the point to the outline, forward and back, in px
    let run=null;const runs=()=>{if(run)return run;let f=Infinity,b=Infinity;
      for(const g of gs)for(const o of g)for(const r of o.P)for(let i=1;i<r.length;i++){const p=r[i-1],q=r[i],v1=(p[1]-Y)*cs-(p[0]-X)*sn,v2=(q[1]-Y)*cs-(q[0]-X)*sn;if((v1>0)===(v2>0))continue;
        const k=v1/(v1-v2),t=(p[0]+(q[0]-p[0])*k-X)*cs+(p[1]+(q[1]-p[1])*k-Y)*sn;if(open(g,p,q,k))continue;if(t>=0){if(t<f)f=t}else if(-t<b)b=-t}
      return run=[f,b]};
    const sl=w=>{const [f,b]=runs();return Number.isFinite(f+b)?(w<=f+b?Math.max(w/2-b,Math.min(f-w/2,0)):(f-b)/2):0};
    const o=(w,h)=>{const [f,b]=runs();if(!(w<=f+b))return false;const lo=w/2-b,hi=f-w/2,s0=sl(w);
      for(let i=0;i<LBLAXN;i++){const s=s0+(i%2?1:-1)*LBLAXS*Math.ceil(i/2);if(s>=lo&&s<=hi&&box(s,w,h))return {sh:Math.round(s*10)/10}}return false};
    return {o,sl,len:()=>runs()[0]+runs()[1]}};
    const A=along(T.ax),an=lblUp(T.ax+Math.PI/2);let C=null;const B=()=>C||(C=along(an));T.o=A.o;T.x=(w,h)=>{const g=B().o(w,h);return g&&{sh:g.sh,an}};
    T.sl=w=>B().len()>A.len()+1?{sh:B().sl(w),an}:{sh:A.sl(w)};
    return T}}
let LBL={type:'FeatureCollection',features:[]},LBLG=0,LBLN=0,LBLR=null,LBLS=true;const LBLORD=new Set();
// FT5: names turn with their lots on a map turned with the compass, so the ones that would then stand on their head are turned
// half round about their own point (the same box, so they still fit). LBLB: the bearing they are laid out for (compass.js,
// lblSpin); 0, north up: LBL as it is. A name's angle on the screen is kept from 100 degrees left to 80 right of level (LBLAXUP).
let LBLB=0;
const lblOver=a=>{const d=((a-LBLB+100)%360+360)%360;return d>180.01&&d<359.99};
const lblTurned=()=>LBLB?{type:LBL.type,features:LBL.features.map(f=>{const g=f.geometry,p=f.properties;if(g.type==='Point')return lblOver(p.ro||0)?{...f,properties:{...p,ro:(p.ro||0)+180}}:f;
  const [a,b]=g.coordinates,u=lblWorld(a[0],a[1],0),v=lblWorld(b[0],b[1],0);return lblOver(Math.atan2(v[1]-u[1],v[0]-u[0])*180/Math.PI)?{...f,geometry:{...g,coordinates:[b,a]}}:f})}:LBL;
// World pixel cell [column, row] of a point at zoom z (512 px tiles, like MapLibre's).
function lblCell(x,y,z){const W=512*2**z,C=z>=16?LBLC16:LBLC,sy=Math.sin(Math.max(-85.05,Math.min(85.05,y))*Math.PI/180);
  return [Math.floor((x+180)/360*W/C[0]),Math.floor((.5-Math.log((1+sy)/(1-sy))/(4*Math.PI))*W/C[1])]}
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
// label next door while that one is level or a quarter turn round (one along its lot, own-label-axis, is placed after public land's). OL1b: from z16 a floor point under LBLMIN m (a strip lot's only label) wins its map cell over points
// of its r (when its label fits, OL4; one that doesn't, lblCut's x, gets k = 39999 - min(d, 9899), after every r) and gets k = r * 10000 + LBLMIN - 1 - d, first within its r (the wider strip first; symbol-sort-key can't vary
// with zoom, so k is rebuilt per half-step zoom). It keeps the cell limit, so a block of small town lots stays one label
// per cell. a = 1: the label (up to 3 lines; from z16 its laid-out width and height) fits shifted above or below its point inside the inscribed circle, so
// own-label may move it there.
// Public land label grid (PL2): besides its pole label a big public shape has points on a lattice fixed to the map
// (~500 m; g = 0..2: also on the 1 / 2 km lattice, public_grid in map_data.py). Only g >= lblGrid(z) are drawn (z = the
// half-step zoom refreshLabels passes), so they stay ~145-290 px apart from z12.5 up (a 390 px wide phone always has a
// column in view, even just under a half step); the choice depends on the zoom only, never the view, so labels don't
// jump while panning. Without a zoom, all.
const lblGrid=z=>z==null?0:Math.max(0,Math.min(2,Math.floor(14.5-z)));
function ownLabels(feats,look,box,z,pub,shp,keep){const out=[],seen=new Map(),win=new Map(),lc=new Map(),ord=z>=16?lblOrder(feats,look,keep):null;if(!look&&!pub)return {type:'FeatureCollection',features:out};
  const add=(n,x,y,r,d,f,L)=>{const t=L?L.t:lblText(n),u=d<0||z==null?0:L?L.R:lblRoom(d,y,z),s=lblPx(z==null?OWNZ:z,u>=LBLBIG),h=L?L.H:3.3*s,w=L?LBLW16:lblWw(t,z),ln=!!L&&(L.an!=null||!!L.x);
    out.push({type:'Feature',properties:{t,r,k:L&&L.x?39999-Math.min(Math.max(d,0),9899):r*1e4+(f?LBLMIN-1-d:9999-Math.min(Math.max(d,0),9899)),m:d<0?0:lblRoom(d,y,0),a:!(L&&(L.ro||ln))&&u*u/4>=(L?L.W:lblW(t,s,w))**2/4+h*h?1:0,w,...(L?{s:L.s}:{}),...(L&&L.ro?{ro:L.ro}:{})},
      geometry:ln?{type:'LineString',coordinates:lblLine(x,y,z,L.an||0,LBLAXL*L.W+2*L.s,L.sh)}:{type:'Point',coordinates:[x,y]}})};
  const g0=box&&z!=null?lblCell(box[0],box[3],z):null,g1=g0&&lblCell(box[2],box[1],z);
  for(const f of feats){const q=f.properties||{},g=f.geometry,p=q.p?String(q.p):q.c&&q.f?'~'+q.c+'|'+q.f:'';if(!p||!g||g.type!=='Point')continue;
    const x=Math.round(g.coordinates[0]*1e5)/1e5,y=Math.round(g.coordinates[1]*1e5)/1e5;if(!Number.isFinite(x)||!Number.isFinite(y))continue;
    let c=null;if(g0){c=lblCell(x,y,z);if(c[0]<=g0[0]||c[0]>=g1[0]||c[1]<=g0[1]||c[1]>=g1[1])continue}
    else if(box&&!(x>=box[0]&&x<=box[2]&&y>=box[1]&&y<=box[3]))continue;
    if(q.g!=null&&!(q.g>=lblGrid(z)))continue;
    const d=typeof q.d==='number'&&q.d>=0&&q.d<=1e4?Math.round(q.d):-1,fl=q.b===1&&z>=16;if(d>=0&&z!=null&&!fl&&lblRoom(d,y,z)<lblFit(z))continue;
    const s=seen.get(p);if(s&&s.some(q=>Math.abs(q[0]-x)<LBLD&&Math.abs(q[1]-y)<LBLD))continue;
    const n=q.p?look&&look(p):pub&&pub(q.c,q.f,x,y);if(!n)continue;
    let L=null;if(d>=0&&z>=16){const R=lblRoom(Math.max(0,d-.5),y,z);L=lblLay(n,z,R>=LBLBIG,lblRoomy(R,shp?()=>shp(x,y):null),fl&&!!q.p&&z>=LBLTOP,lc,!!q.p&&ord.has(String(q.p).slice(0,3)),!!q.p);if(!L)continue;L.R=R}
    else if(d>=0&&z!=null){const t=lblText(n);if(lblRoom(d,y,z)<lblW(t,lblPx(z),lblWw(t,z)))continue}
    if(s)s.push([x,y]);else seen.set(p,[[x,y]]);
    const r=q.p?0:q.g!=null?2:1,fp=fl&&d>=0&&d<LBLMIN;if(!c){add(n,x,y,r,d,fp,L);continue}
    const k=(c[0]-g0[0])*1e6+c[1]-g0[1],o=win.get(k),e=L&&L.x?3:r;if(!o||e<o.e||(e===o.e&&(fp>o.fp||(fp===o.fp&&(d>o.d||(d===o.d&&p<o.p))))))win.set(k,{p,n,x,y,r,e,d,fp,L})}
  for(const o of win.values())add(o.n,o.x,o.y,o.r,o.d,o.fp,o.L);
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
// OL4: the own shapes for a label build from z16. A failure to read them leaves the circle's room (every label still
// fits its lot; some show later or smaller) and warns with the error's type only, no name or ID.
function lblShp(box,z){try{return lblShapes(map.querySourceFeatures('own',{sourceLayer:'own'}),z,box)}
  catch(err){console.warn('Owner labels: lot shapes not read ('+(err&&err.name||'Error')+')');return null}}
// MP1, a quieter map: below z16 an owner's words stand once per LBLREP px on screen (from z16, where people read lot by lot, all stay). Public land, whose
// name repeats across the whole block, has them at every zoom once per LBLPUB of the clear map's longer side within one block (over(x, y): the ownership shape
// drawn there, asked only for places in sight); between two blocks the owner's rule holds, so neither takes the other's name. A forest is many blocks under one name
// ("Eau Claire County Forest"): once for all of them in sight (LBLFOR), and where that one found no room among the other names the next block's (LBLNO, forestLook). First the labels already up
// (LBLUP, so they don't hop when the map moves), then those nearest the middle of what is in sight. Every shape is still drawn and answers a tap.
const LBLREP=200,LBLPUB=.7;let LBLUP=new Set(),LBLNO=new Set(),LBLFOR=[],LBLNK='',LBLNT=0;
function lblThin(c,z,v,over){const k=512*2**z/360,near=z>=16?0:LBLREP,at=new Map(),keep=new Set(),yk=y=>k/Math.cos(y*Math.PI/180),P=f=>f.geometry.type==='Point'?f.geometry.coordinates:f.geometry.coordinates[0],id=f=>f.properties.t+P(f),pub=f=>f.properties.r>0,
  far=v?Math.max(LBLREP,LBLPUB*Math.max((v[2]-v[0])*k,(v[3]-v[1])*yk(v[1]))):LBLREP,inn=f=>{const [x,y]=P(f);return !!v&&x>=v[0]&&x<=v[2]&&y>=v[1]&&y<=v[3]},mid=f=>{const [x,y]=P(f);return v?Math.hypot((x-(v[0]+v[2])/2)*k,(y-(v[1]+v[3])/2)*yk(y)):0},rank=f=>inn(f)?LBLUP.has(id(f))?0:1:2,
  take=(f,d,o)=>{const [x,y]=P(f),t=f.properties.t,s=at.get(t)||[],ky=yk(y);if(s.some(q=>d===Infinity||Math.hypot((q[0]-x)*k,(q[1]-y)*ky)<(o!=null&&q[2]!=null&&q[2]!==o?near:d)))return;s.push([x,y,o]);at.set(t,s);keep.add(f)};
  for(const f of c.features)if(!pub(f)){if(near)take(f,near,null);else keep.add(f)}
  LBLFOR=[];const ps=c.features.filter(pub).map(f=>[f,rank(f),mid(f)]).sort((a,b)=>a[1]-b[1]||a[2]-b[2]),wood=(f,r)=>r<2&&/ FOREST$/i.test(f.properties.t.replace(/\s+/g,' '))&&!LBLNO.has(id(f)),left={};for(const [f,r] of ps)if(wood(f,r))left[f.properties.t]=(left[f.properties.t]||0)+1;
  for(const [f,r] of ps){const all=wood(f,r);if(r<2&&LBLNO.has(id(f)))continue;take(f,all?Infinity:far,r<2&&!all&&over?over(...P(f)):null);if(all&&keep.has(f))LBLFOR.push({id:id(f),t:f.properties.t,at:P(f),more:f.geometry.type==='Point'&&left[f.properties.t]>1})}
  LBLUP=new Set(ps.filter(q=>keep.has(q[0])).map(q=>id(q[0])));return {...c,features:c.features.filter(f=>keep.has(f))}}
function refreshLabels(){const s=map&&OWN&&map.getSource('ownlbl'),z=map&&map.getZoom(),r=LBLR,
    priv=NAPI.on?!NAPI.off&&(NAPI.t.size||SECS.length):NAMES.size,pub=!(NAPI.on&&NAPI.off)&&OWNF.size;
  if(!s||!(priv||pub)||z<OWNZ-.5){LBL=ownLabels([],null);LBLR=null;if(s&&LBLS){LBLS=false;s.setData(LBL)}return}
  const b=map.getBounds(),w=b.getWest(),so=b.getSouth(),e=b.getEast(),n=b.getNorth(),sight=lblSight(),k=[w,so,e,n,z].map(v=>v.toFixed(6))+'|'+LBLG+'|'+LBLN+'|'+(sight||[]).map(v=>v.toFixed(4));
  if(r&&r.k===k)return;if(k!==LBLNK){LBLNK=k;LBLNO=new Set();LBLNT=0}const dx=(e-w)*LBLM,dy=(n-so)*LBLM;
  // OL1b review: a build that throws clears the labels (once: no stale names stay drawn) and records its key, so it is
  // retried only when the view, tiles or names change (not on every idle, which its own setData would trigger); the
  // warning carries the error's type only, no name or ID.
  try{const box=[w-dx,so-dy,e+dx,n+dy],zh=Math.floor(z*2)/2;LBL=ownLabels(lblFeats(map.querySourceFeatures('own',{sourceLayer:'ownpt'}),box),priv?nameOf:null,box,zh,pub?pubLabel:null,
    zh>=16?lblShp(box,zh):null,LBLORD);LBL=lblThin(LBL,z,sight,blockAt)}
  catch(err){LBLR={k,err:1};LBL=ownLabels([],null);if(LBLS){LBLS=false;s.setData(LBL)}console.warn('Owner labels: build failed, cleared ('+(err&&err.name||'Error')+')');return}
  LBLR={k};LBLS=true;s.setData(lblTurned())}
// Once the labels are drawn (idle): a forest whose one name isn't up at its place (a copy under the card or past the edge doesn't count) tries its next block in sight, three times at most for one screen;
// the last block keeps the name, so it shows as soon as there is room.
function forestLook(){if(!map||!LBLS||!LBLR||LBLR.err||!LBLFOR.length||LBLNT>2||!map.isSourceLoaded('ownlbl')||!lblOn('own-label',map.getZoom()))return;
  const px=c=>map.project(c),on=map.queryRenderedFeatures({layers:['own-label','own-label-axis']}).filter(f=>f.geometry.type==='Point').map(f=>[f.properties.t,px(f.geometry.coordinates)]),
    no=LBLFOR.filter(q=>{const p=px(q.at);return q.more&&!on.some(([t,o])=>t===q.t&&Math.hypot(o.x-p.x,o.y-p.y)<20)});if(!no.length)return;
  LBLNT++;for(const q of no)LBLNO.add(q.id);LBLR=null;refreshLabels()}
// The one owner path. A parcel whose name is blank, county-redacted, removed on request or picked as a removal decoy is
// simply absent from the names file, so all four read "Private" here, identically (and all get the same removal link).
// Names API path: a parcel without an answer reads that it is being looked up (NAPI.w) or napiDown() (failed, timed out, never asked), the same for every parcel.
function ownerOf(pid){const n=nameOf(pid);
  return n?n.map(String).join(' & '):napiKnown(pid)?'Private':NAPI.w.has(pid)?OWN_WAIT[NAPI.w.get(pid).slow]:napiDown()}
// Public parcels by tax-roll class (AUXCLASS X2 state, X3 county, X1 federal, W4 county forest) name the public owner, not
// "Private" (QA M11). No removal link on them (no person's name; see ownerHtml). The one wording for public owners: the tap
// panel (cn = the tap's county) and the merged public shapes' map labels (PL1, cn = the shape's county).
function publicOwner(cls,cn=COUNTY){return cls==='county'?(cn?cn+' County':'County land'):cls==='cfl'?(cn?cn+' County Forest':'County forest'):({state:'State of Wisconsin',fed:'United States'})[cls]||''}
// Placeholder STATEIDs that aren't tax parcels: county FIPS + letters only (053DEEDED ROW, 053WATER, 053UNIDENTIFIED, ...).
// Right-of-way and water ones are named as such (no owner, no removal link), and so are railroads ('rail': "Railroad
// (private)", PL4a; map_data's open_pid still counts RAIL as open for its label grid) and placeholders named as public land
// ('pub': STATE, PUBLIC, NWR, DNR, COUNTY, FEDERAL, NATIONAL: "Listed as public land", or the public owner when the class is
// public; PL4a); any other placeholder stays a normal parcel.
// An ID whose three-digit start isn't a Wisconsin county FIPS code is 'nocode' (WI_FIPS / noFips, defined by fipsOf).
// The apostrophe and CREEK / SPRING / FLOWAGE / POND / CHANNEL: Vilas (map-data Gate 1) names its water placeholders; BOG:
// Sawyer. A private road (Langlade "ROW PVT", "PRIVATE ROAD") is never a public right-of-way: it stays a normal parcel.
function pidKind(pid){if(noFips(pid))return 'nocode';const m=/^\d{3}\s*([A-Z][A-Z .&\/'\u2019-]*)$/i.exec(String(pid||'').trim());if(!m)return '';const t=m[1].toUpperCase();
  return /\bPVT\b|\bPRIVATE\b/.test(t)?'':/\bRAIL|\bRR\b/.test(t)?'rail':/\bR\.?O\.?W\b|RIGHT[ -]?OF[ -]?WAY|\bROAD|\bHWY|HIGHWAY|\bSTREET/.test(t)?'row':/WATER|HYDRO|LAKE|RIVER|\b(?:CREEKS?|SPRINGS?|FLOWAGES?|PONDS?|CHANNELS?|BOGS?)\b/.test(t)?'water':/\bSTATE\b|\bPUBLIC\b|\bNWR\b|\bDNR\b|\bCOUNTY\b|\bFEDERAL\b|\bNATIONAL\b/.test(t)?'pub':''}
// Owner block. "Request name removal" shows on every parcel that goes through ownerOf (named or "Private" alike, so it reveals
// nothing about removed names); not on public owners (tax-roll class) or right-of-way / water placeholders (QA MB3).
// LF1: OWNB is the owner line of the card as it stands: its parcel, the grant-land parcels under the spot (g, or null) and its words. ownPut writes that line
// again, and nothing else, from what is known now about the card's own parcel (ownerOf): an answer for another one can't get in, whichever tap asked.
let OWNB=null;
const ownBox=b=>`<p>${esc(ownerOf(b.pid))}</p>`+(b.g?grantLink(b.g):''),ownEl=()=>{const l=$('land');return OWNB&&l?l.querySelector(':scope>h3+p'):null};
function ownPut(){const b=OWNB,p=ownEl();if(!p)return;const h=ownBox(b);if(h!==b.h){const k=p.nextElementSibling;if(k&&k.className==='ownlk')k.remove();p.outerHTML=h;HTM0=HTM0.replace(b.h,()=>h);b.h=h}ownSay()}
function ownerHtml(pid,cls,tribal,g){const pub=publicOwner(cls),pk=pidKind(pid);
  if(tribal)return `<h3>Owner</h3><p>Tribal or trust land</p>`+(pid&&pk!=='nocode'?`<p class="sub">Parcel ${esc(pid)}</p>`:'');
  if(pk&&!((pk==='nocode'||pk==='pub')&&pub))return `<h3>Owner</h3><p>${pk==='row'?'Public right-of-way (not a tax parcel)':pk==='rail'?'Railroad (private)':pk==='pub'?'Listed as public land (not a tax parcel)':pk==='nocode'?'No owner on file (not a county tax parcel number)':'Water (not a tax parcel)'}</p>`+(pid?`<p class="sub">Parcel ${esc(pid)}</p>`:'');
  if(!pub){OWNB={pid,g:g||null};OWNB.h=ownBox(OWNB)}
  return `<h3>Owner</h3>${pub?`<p>${esc(pub)}</p>`:OWNB.h}`+(pid?`<p class="sub">Parcel ${esc(pid)}</p>`+(pub?'':
    `<a class="rm" href="${esc(removalHref(pid,COUNTY))}">Request name removal</a>`+
    `<p class="sub">Link not working? Email ${esc(REMOVAL_EMAIL)} with parcel ${esc(pid)}.</p><p class="sub">${REMOVAL_SHORT}</p>`+
    `<details class="rmhow"><summary><span>How removal works</span></summary><p class="sub">${REMOVAL_NOTE}</p></details>`):'')}
// A spot in a county without land data (n = its name; '' in the ~100 m shore gaps of the county outlines). Never "No public land".
const outsideTxt=n=>`${n?`No land data for ${esc(n)} County yet.`:'No land data here.'} Check the DNR's maps.`;
const outsideHtml=n=>`<h3>Land here</h3><div class="lc"><p><b>${outsideTxt(n)}</b></p><p class="sub">${PAL}</p></div>`;
// Removal request: the parcel number and county only. No name, no coordinates, no device details. The user's own mail app sends it.
function removalHref(pid,county){return 'mailto:'+REMOVAL_EMAIL+'?subject='+encodeURIComponent(`Name removal request: parcel ${pid}`)+
  '&body='+encodeURIComponent(`Please remove the owner name shown for parcel ${pid} in ${county} County on wishootinghours.com.`)}
