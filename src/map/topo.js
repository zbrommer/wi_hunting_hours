// ---- LY10: contour lines on Topo (docs/layers.md, docs/land-map.md) ----
// maplibre-contour 0.2.0 (vendor/add-protocol-worker.js, pinned in tools/check.py VENDOR, BSD-3) runs inside MapLibre's
// own workers: loaded the first time Topo draws (importScriptInWorkers, our own /map/vendor/ file; the service worker
// keeps it), then told where the DEM is: wi://dem/z/x/y?c=1, which MapLibre hands back to this page's wiTile -> demFetch
// -> demCont, the same saved pack / range read as the hillshade (so a saved Topo pack draws contours offline). Nothing
// else is fetched. Contours are in feet (CTR_M: the DEM is meters), interval by zoom from CTR_FT (minor; every fifth line
// is the index line, bolder and labelled "1240 ft"), from z11 (40 ft), z12-13 20 ft, z14 on 10 ft. Lines draw over the
// land fills and under roads, parcels and labels; their label is the lowest label layer. Until the workers are ready
// style() has no contour source; then the map restyles once. A failed or slow load (CTR_LOAD_MS) is logged and Topo stays
// hillshade only; the next restyle (a Map / Topo pick, night mode) tries again, so a failure never loops. In the iOS app
// (a blob: copy) and without OffscreenCanvas (older iOS: the library can't decode tiles in a worker) a failure or the
// missing canvas turns contours off for the session (CTR 3), logged once. Nothing here is counted.
// Failed contour tiles (map 'error' events of the contours source; a worker DEM read waits up to CTR_TILE_MS): after
// CTR_BURST in one view the source is reloaded once (a new URL, so MapLibre and the worker ask again); another burst in
// that view shows "Contour lines aren’t available for this view." under the picker (demNote kind 'ctr': never #mstat, so
// it can't cover Save; it goes on the next move). Other map errors are logged as MapLibre would without a listener.
// Offline: Save (demSave) and every start with a saved Topo pack (demShow) fetch the worker script (ctrWarm) and check the
// service worker's cache has it; if it isn't there, the Save line says contour lines need a signal until the map is
// opened online once. Whether WebKit answers MapLibre's blob workers' importScripts from that cache is for QA to confirm.
const CTR_FT={11:40,12:20,14:10},CTR_M=3.28084,CTR_JS=new URL('vendor/add-protocol-worker.js',location.href).href;
const CTR_LOAD_MS=15e3,CTR_TILE_MS=20e3,CTR_WARM_MS=10e3,CTR_BURST=3,CTR_NOTE='Contour lines aren’t available for this view.';
const ctrThr=()=>Object.entries(CTR_FT).map(([z,f])=>`${z}*${f}*${f*5}`).join('~');
let CTR=0,CGEN=0,CERR=0,CREL=0;   // CTR: 0 not loaded, 1 loading, 2 ready, 3 off for this session
const ctrApp=()=>!/^https?:$/.test(location.protocol);
function ctrLoad(){if(CTR||typeof maplibregl==='undefined'||!maplibregl.importScriptInWorkers)return;
  if(typeof OffscreenCanvas==='undefined'){CTR=3;console.warn('Topo: contour lines need OffscreenCanvas, which this browser lacks');return}
  CTR=1;let to,u='';
  Promise.race([(async()=>{const d=maplibregl.getGlobalDispatcher();d.registerMessageHandler('contour-worker',async()=>{});
    // The iOS app (capacitor:) may not let a blob worker import a capacitor:// URL: there it gets a blob: copy (no CSP in the app).
    if(ctrApp()){const r=await fetch(CTR_JS);if(!r.ok)throw new Error('HTTP '+r.status);u=URL.createObjectURL(await r.blob())}
    await maplibregl.importScriptInWorkers(u||CTR_JS);
    await d.broadcast('contour-worker',{demUrlPattern:'wi://dem/{z}/{x}/{y}?c=1',encoding:'terrarium',maxzoom:DEM.max,cacheSize:32,timeoutMs:CTR_TILE_MS})})(),
    new Promise((_,no)=>{to=setTimeout(()=>no(new Error('timed out')),CTR_LOAD_MS)})])
  .finally(()=>{clearTimeout(to);if(u)URL.revokeObjectURL(u)})
  // The race settles once: a load that answers after the timeout changes nothing (the next restyle loads again).
  .then(()=>{CTR=2;ctrHook();if(map&&topoOn())map.setStyle(style())},
    e=>{CTR=ctrApp()?3:0;console.warn('Topo: contour lines not loaded:',e&&(e.message||e.name))})
  // LY7: a restyle that throws once the workers are ready: logged, the contour note under the picker; Topo keeps drawing
  // without contours until the next restyle.
  .catch(e=>{console.error('Topo: contour lines loaded but the map not restyled:',e);demNote(CTR_NOTE,'ctr')})}
// Once the workers are ready: count the contours source's failed tiles per view (see above). FT2: following's own steps are no
// new view here, or walking with a weak signal would ask for the contours again at every step.
function ctrHook(){if(!map||ctrHook.on)return;ctrHook.on=1;map.on('error',ctrErr);map.on('movestart',e=>{if(folMove(e))return;CERR=CREL=0;if(DEMNK==='ctr')demNote('')})}
function ctrErr(e){if(!e||e.sourceId!=='contours'){console.error(e&&e.error||e);return}
  if(CTR!==2||!topoOn()||++CERR<CTR_BURST)return;CERR=0;
  // Offline, or a tile this connection can't stream (outside a saved box): asking again can't help, it only flickers.
  const off=demOff()||/dem-(offline|norange)/.test(String(e.error&&e.error.message||e.error||''));
  if(!CREL&&!off){CREL=1;CGEN++;console.warn('Topo: contour tiles failed; asking for them again');const s=map.getSource('contours');if(s&&s.setTiles)s.setTiles([ctrUrl()])}
  else if(!DEMNOTE){console.warn('Topo: contour tiles failed again');demNote(CTR_NOTE,'ctr')}}
// Fetched once more (through the service worker, which keeps /map/vendor/ files), then looked up in its cache: true only
// when the cache answers for it, so a failed fetch, a non-200 or an answer the cache didn't keep all say false. The fetch
// gives up after CTR_WARM_MS, so Save's final line never waits on it. The app bundles the script: always true there.
async function ctrWarm(){if(ctrApp())return true;const ac=new AbortController(),to=setTimeout(()=>ac.abort(new Error('timed out')),CTR_WARM_MS);
  try{const r=await fetch(CTR_JS,{signal:ac.signal});if(!r.ok)throw new Error('HTTP '+r.status);await r.arrayBuffer();clearTimeout(to);
    if(typeof caches==='undefined')throw new Error('no Cache Storage');
    for(let i=0;i<5;i++){if(await caches.match(new URL(CTR_JS).pathname))return true;await new Promise(f=>setTimeout(f,200))}
    throw new Error('not in the cache')}
  catch(e){console.warn('Topo: contour script not kept for offline:',e&&(e.message||e.name));return false}finally{clearTimeout(to)}}
// The Save line's addition when the contour script isn't cached (ctrWarm said false).
const ctrSaid=ok=>ok?'':'; contour lines need a signal until the map is opened online once';
const ctrUrl=()=>`dem-contour://{z}/{x}/{y}?contourLayer=contours&elevationKey=ele&levelKey=level&multiplier=${CTR_M}&thresholds=${ctrThr()}${CGEN?'&r='+CGEN:''}`;
// MW3: zoom 11's lines come from the heights one zoom out (the library's overzoom, asked for per tile: MapLibre's transformRequest). A contour tile needs the
// tiles round it too, at z11 mostly ones no hillshade shows: half of what a first Topo screen read. From z12 the lines come from the full heights, as before.
// Never give the library a coarser copy of a neighbour instead: it keeps each tile it was given, and would draw the whole tile from the copy later.
const ctrReq=u=>/^dem-contour:\/\/11\//.test(u)?{url:u+'&overzoom=1'}:undefined;
const ctrSrc=()=>{if(!topoOn())return {};if(CTR!==2){ctrLoad();return {}}
  return {contours:{type:'vector',tiles:[ctrUrl()],minzoom:11,maxzoom:14,...(BOUNDS?{bounds:BOUNDS}:{})}}};
const ctrLayers=C=>CTR===2&&topoOn()?[
  {id:'contour',type:'line',source:'contours','source-layer':'contours',filter:['!=',['get','level'],1],
    paint:{'line-color':C.ctr,'line-opacity':night()?.6:.55,'line-width':['interpolate',['linear'],['zoom'],11,.5,16,1.1]}},
  {id:'contour-index',type:'line',source:'contours','source-layer':'contours',filter:['==',['get','level'],1],
    paint:{'line-color':C.ctr,'line-opacity':.95,'line-width':['interpolate',['linear'],['zoom'],11,1,16,2.2]}}]:[];
const ctrLabel=C=>CTR===2&&topoOn()?[{id:'contour-label',type:'symbol',source:'contours','source-layer':'contours',filter:['==',['get','level'],1],
  layout:{'symbol-placement':'line','text-field':['concat',['to-string',['get','ele']],' ft'],'text-font':['noto-regular'],'text-size':11,
    'symbol-spacing':280,'text-max-angle':60,'text-padding':2},paint:{'text-color':C.ctrText,'text-halo-color':C.halo,'text-halo-width':1.6}}]:[];

// ---- LY4: map styles (Map / Topo; on for everyone since LY7, Map the default) ----
// The choice shows whenever Topo can draw (demAvail), on the site and in the app. ?styles=0 turns it off for this browser
// (localStorage wiStylesOff; an iPhone / iPad Home Screen web app has its own storage) and removes the saved Topo files;
// ?styles=1 turns it back on. wiStyles (the pre-LY7 opt-in flag) is dropped on every open. Turned off, nothing here runs:
// no request to /map/layers/, no dem source or hillshade layer, the choice, its coverage line and credit stay hidden, Save
// is unchanged; the start-up sweep always skips saved Topo files (IndexedDB layers/…), and Remove still deletes that
// county's Topo files (demDrop), on or off. The server's index (below) is the kill switch for everyone.
// Topo = client hillshade from our own statewide DEM (USGS 3DEP, Terrarium WebP 512 px, docs/layers.md) listed in
// /map/layers/index.json (same domain as the map data; no-cache, read in the background, never blocking the map). Only a
// usable entry shows Topo (demOf: v1, not a stub, area all, the file names and hashes as layers_s3 writes them); a stub,
// test-area, rejected or unreadable index means "Map" only and never removes anything. A fresh v1 index is kept in
// IndexedDB (layers/index.json); offline or after a server error that copy (at most LIX_DAYS old) only opens saved packs:
// range reads (DEMR) need a fresh answer (DEMFRESH). Kill switch (layers.yml what=off writes the off index, LY3d: v1, no
// entries, "off" lists dem): a fresh off index removes the saved Topo files at once (deliberate); a 404 hides Topo, marks
// the stored index copy gone (LY4c: offline / 5xx opens show Map until a fresh 200), and removes the files only when a
// later open (Topo on), at least GONE_MIN after the first 404 (wiTopoGone = its time, never restarted by a later 404),
// gets a 404 again (LY4b: two quick reloads during an outage don't count). The hunter is told either way. Purge and
// ?styles=0 clear wiTopoGone. Revoked sets (index "revoked", layers.yml revoke): their saved packs are deleted on a fresh read and
// not drawn when the index read lists them (offline since before the revoke: drawn from the stored copy, <= LIX_DAYS). Why Topo isn't fresh (DEMWHY: offline, server, gone, old) names the tile error and the note under the
// picker (pickNote: also "from an older update"). Notes live only in #stylenote: a view note never touches #mstat (Save
// progress lives there); the fallback note goes to #mstat (during Save progress: added after the Save's final line,
// LY4c), and leaves once Topo loads again (this attempt) or is picked. A view note whose view starts no DEM requests is cleared on idle.
// LY7: "Topo covers Wisconsin only." (#stylecov) shows with the choice (true with or without contour lines).
// Tiles (wi://dem/z/x/y?g=DEMGEN, through wiTile): a saved county's pack first (z8-12, its box), else a range read of the
// statewide file. Per Topo attempt: if every tile has settled, none loaded and some failed, back to Map once with a note
// that names the cause (offline, no range reads, server); per map view (movestart starts one): failures after Topo has
// loaded show "Topo isn't available for (part of) this view: …". A tile the archive doesn't have counts neither way.
// Save (saveCounty) adds the county's pack: downloaded and checked (size + sha256), written, read back; a new DEM set
// keeps the old pack (still drawn) until the new one is saved ("Update Topo for …"). Remove deletes the county's packs.
// The choice is kept on this device (localStorage wiMapStyle). The only count here is the pick itself (map-style-topo /
// map-style-map, website only, only when a pick changes the style, never the restored choice); nothing else is counted or sent.
// LYS1: a pick whose restyle throws goes back (choice, stored choice and buttons as before), says why like demFail and
// counts nothing; the count follows a restyle that worked. Storage blocked (localStorage throws): STYLES is on unless this
// URL has ?styles=0 (nothing can be kept). While off, #styleoff says "Topo is off for this browser · turn on" (?styles=1).
const STYLES_Q=(()=>{try{return new URLSearchParams(location.search).get('styles')}catch(e){return null}})();
const STYLES=(()=>{try{localStorage.removeItem('wiStyles');if(STYLES_Q==='1')localStorage.removeItem('wiStylesOff');
  else if(STYLES_Q==='0'){localStorage.setItem('wiStylesOff','1');localStorage.removeItem('wiTopoGone');localStorage.removeItem('wiTopoStart')}
  return localStorage.getItem('wiStylesOff')!=='1'}catch(e){return STYLES_Q!=='0'}})();
const LYR=new URL('../layers/',DATA).href,LIXK='layers/index.json',HEX64=/^[0-9a-f]{64}$/,LIX_DAYS=30,GONE_MIN=10*6e4,DSET=/^dem-[0-9a-f]{12}$/,
  PACKK=/^layers\/dem-[0-9a-f]{12}\/pack-(\d{3})-([0-9a-f]{12})\.pmtiles$/;
// DEMMSG: what demPurge removed, shown by demShow after start() has written its own status line (which would wipe it).
let DEMMSG='',DEM=null,DEMFRESH=false,DEMR=null,DEMGEN=0,AGOOD=0,ABAD=0,APEND=0,AK='',VE=0,VGOOD=0,VBAD=0,VPEND=0,VN=0,VK='',DEMNOTE='',DEMNK='',DEMSAID='',DEMSB='',DEMLATE=false,DEMWHY='',TOPO='map';
// fips -> {pm, file, size} of the saved pack drawn for that county (the index's pack, or an older set's until updated).
let DEMP=new Map();
if(STYLES)try{if(localStorage.getItem('wiMapStyle')==='topo')TOPO='topo'}catch(e){}
// LY6: TOPO is the picked style's key: map, topo, satellite or hybrid (any other stored value is Map). The attempt and view
// counts, the notes and the start mark below are shared by Topo and the photo styles: only one of them shows at a time.
// inStyle: a Topo sentence with the style's own name in it.
const STN={map:'Map',topo:'Topo',satellite:'Satellite',hybrid:'Hybrid'},isPh=k=>k==='satellite'||k==='hybrid',inStyle=(t,k)=>t.replace(/Topo/g,STN[k]);
if(STYLES)try{const k=localStorage.getItem('wiMapStyle');if(isPh(k))TOPO=k}catch(e){}
const TOPOWAS=TOPO==='map'?'topo':TOPO;
// LY7 crash-loop guard: iOS can kill the page's process (memory) with no event. wiTopoStart is set just before Topo is
// applied (the restored choice at start, a Topo pick) and cleared on the first map idle with Topo showing, or when Topo
// goes (a Map pick, a fallback). Still set at the next open: Topo didn't finish loading last time, so this open is Map,
// the stored choice becomes Map, the mark goes, and demShow says so (TOPOHUNG). Storage blocked: skipped quietly.
let TOPOHUNG=false;
if(STYLES)try{if(localStorage.getItem('wiTopoStart')){localStorage.removeItem('wiTopoStart');localStorage.setItem('wiMapStyle','map');TOPO='map';TOPOHUNG=true}}catch(e){}
const TOPO_HUNG=inStyle('Topo didn’t finish loading last time on this device. Showing Map; pick Topo to try again.',TOPOWAS);
// TOPOARM: Topo's first idle on this page is still due. Leaving the page (pagehide, hidden) takes the stored mark off, so
// a reload, a closed tab or an app backgrounded and later reclaimed by iOS doesn't read as a crash; back to visible with
// Topo showing and the idle still due puts it on again. A kill in the foreground fires neither, so it is still caught.
let TOPOARM=false;
const topoKey=on=>{try{if(on)localStorage.setItem('wiTopoStart',String(Date.now()));else localStorage.removeItem('wiTopoStart')}catch(e){}};
const topoMark=on=>{TOPOARM=on;topoKey(on)};
function topoAway(){if(TOPOARM)topoKey(false)}
function topoVis(){if(document.visibilityState==='hidden')topoAway();else if(TOPOARM&&styleOn())topoKey(true)}
// Topo can draw: range reads from a fresh index, or at least one saved pack.
const demAvail=()=>!!DEM&&(RANGE&&DEMFRESH||DEMP.size>0);
const topoOn=()=>STYLES&&TOPO==='topo'&&demAvail();
// LY6: a style other than Map shows (Topo, or the photos: photoOn).
const styleOn=()=>topoOn()||photoOn();
// One file reference of the index entry: inside the entry's own set folder, named <...>-<sha12>.pmtiles like layers_s3.
const demRef=(f,set,re)=>!!f&&typeof f==='object'&&typeof f.file==='string'&&re.test(f.file)&&f.file.startsWith(set+'/')&&Number.isInteger(f.size)&&f.size>0
  &&typeof f.sha256==='string'&&HEX64.test(f.sha256)&&f.file.endsWith('-'+f.sha256.slice(0,12)+'.pmtiles');
function demOf(ix){const d=ix&&typeof ix==='object'&&ix.v===1?ix.dem:null;
  if(!d||typeof d!=='object'||d.stub!==false||d.area!=='all'||d.encoding!=='terrarium'||d.tile!==512||d.credit!=='Elevation: USGS 3DEP'
    ||typeof d.set!=='string'||!/^dem-[0-9a-f]{12}$/.test(d.set)||!Number.isInteger(d.min)||!Number.isInteger(d.max)||d.min<0||d.min>d.max||d.max>14
    ||!demRef(d,d.set,/^dem-[0-9a-f]{12}\/dem-[0-9a-f]{12}\.pmtiles$/))return null;
  const packs={};if(d.packs&&typeof d.packs==='object')for(const [k,v] of Object.entries(d.packs))
    if(/^\d{3}$/.test(k)&&demRef(v,d.set,/^dem-[0-9a-f]{12}\/pack-\d{3}-[0-9a-f]{12}\.pmtiles$/)&&v.file.includes('/pack-'+k+'-'))packs[k]={file:v.file,size:v.size,sha256:v.sha256};
  return {set:d.set,file:d.file,size:d.size,sha256:d.sha256,min:d.min,max:d.max,packs}}
const demOpen=(file,blob)=>new pmtiles.PMTiles(new pmtiles.FileSource(new File([blob],file.split('/').pop())));
// A stored pack record is good when its version is the sha256 its name ends with and the blob is there.
const demRec=(k,rec)=>{const m=PACKK.exec(k);return !!m&&!!rec&&typeof rec.version==='string'&&HEX64.test(rec.version)&&rec.version.startsWith(m[2])&&!!rec.blob&&rec.blob.size>0};
// Every saved Topo file and (LY6) aerial photo off this device (?styles=0, or the kill switch), said when packs went. keep:
// only Topo is off, so the photos and the stored index copy (which lists them) stay.
async function demPurge(why,keep){DEM=null;DEMFRESH=false;DEMR=null;DEMP=new Map();demForget();try{localStorage.removeItem('wiTopoGone')}catch(e){}if(!DB)return;const T=[],P=[];
  for(const k of await tx(DB,'readonly',s=>s.getAllKeys()))if(/^layers\//.test(k)){const t=PACKK.exec(k),p=NPACKK.exec(k);if(keep&&(p||k===LIXK))continue;if(t)T.push(t[1]);if(p)P.push(p[1]);await tx(DB,'readwrite',s=>s.delete(k))}
  if(T.length+P.length)DEMMSG=goneMsg(T,P,why==='off'?'off for this browser':'switched off on this site')}
// T, P: the counties whose Topo files / aerial photos went.
function goneMsg(T,P,how){const n=new Set([...T,...P]).size,two=P.length>0;
  return `${[T.length&&'Topo',P.length&&(T.length?'aerial photos':'Aerial photos')].filter(Boolean).join(' and ')} ${how==='off for this browser'?two?'are':'is':two?'were':'was'} ${how}: removed ${two?'their':'its'} saved files for ${n} ${n===1?'county':'counties'} from this device.`}
// listed false: the phone couldn't say which counties are saved, so no pack is known to be left over and none is swept. DEMLOST: saved counties whose pack it was too slow to
// hand over: not swept, not offered again, and a tile of theirs says so (as an unreadable pack does).
const DEMLOST=new Set();
async function demSetup(sv,listed=true){
  if(!STYLES){if(STYLES_Q==='0')try{await demPurge('off')}catch(e){console.warn('Topo: saved files not removed:',e&&e.name)
    DEMMSG='Topo and aerial photos are off for this browser, but their saved files couldn’t all be removed from this device.'}return}
  SAT=null;SATFRESH=false;DEMWHY='';DEMLOST.clear();SATLOST.clear();try{let ix=null,fresh=false,gone=false,why='';
    try{const ctl=new AbortController(),to=setTimeout(()=>ctl.abort(),8000);
      const r=await fetch(LYR+'index.json',{cache:'no-cache',signal:ctl.signal}).finally(()=>clearTimeout(to));
      if(r.status===404)gone=true;
      else if(r.ok){const text=await r.text();fresh=true;try{ix=JSON.parse(text)}catch(e){ix=null}
        if(ix&&typeof ix==='object'&&ix.v===1&&DB)await tx(DB,'readwrite',s=>s.put({file:LIXK,version:'',blob:new Blob([text]),fetched:Date.now()})).catch(async e=>{console.warn('Topo: index copy not kept:',e&&e.name);
          // LY4c: a copy still marked gone (or unreadable) would show Map offline although the index is back: it goes.
          const old=await tx(DB,'readonly',s=>s.get(LIXK)).then(r=>r||{},e=>slowDb(e)?{}:{gone:1});
          if(old.gone)await tx(DB,'readwrite',s=>s.delete(LIXK)).catch(e=>console.warn('Topo: old index copy not removed:',e&&e.name))})}
      else{why='server';console.warn('Topo: layers index HTTP',r.status)}}
    catch(e){why=demOff()?'offline':'server';console.warn('Topo: layers index not read:',e&&e.name)}
    // The off index (what=off, LY3d) is deliberate: act on it at once. A 404 needs a second open at least GONE_MIN
    // after the first (a one-off access fault or quick reloads must not wipe saved packs; LY4c: no upper limit, so a device
    // opened less often than every 14 days still purges); a first 404 sooner keeps its time, a missing one (or a clock
    // that went back, or the old count format) starts it now. LY4c: a 404 that doesn't purge marks the stored index copy
    // gone (packs kept): offline and 5xx opens then show Map until a fresh 200 replaces it; if the mark can't be written
    // the copy goes instead (Map offline either way; never the stale copy).
    const offd=fresh&&!!ix&&typeof ix==='object'&&ix.v===1&&Array.isArray(ix.off)&&ix.off.includes('dem');
    let purge=offd,g0=Date.now();try{const t0=+localStorage.getItem('wiTopoGone')||0,d=g0-t0;
      if(gone){if(t0>1e12&&d>=GONE_MIN)purge=true;else if(t0>1e12&&d>=0)g0=t0;else localStorage.setItem('wiTopoGone',String(g0))}
      else if(fresh)localStorage.removeItem('wiTopoGone')}catch(e){}
    if(gone&&!purge&&DB)try{const have=await tx(DB,'readonly',s=>s.get(LIXK));if(have&&!have.gone)await tx(DB,'readwrite',s=>s.put({...have,gone:g0}))}
      catch(e){console.warn('Topo: index copy not marked gone; removing it:',e&&e.name);await tx(DB,'readwrite',s=>s.delete(LIXK)).catch(e=>console.warn('Topo: index copy not removed:',e&&e.name))}
    // LY6: the photos have their own switch: an off index that still lists them keeps them.
    if(gone||offd){if(purge)await demPurge('gone',offd&&!!ix.naip&&!ix.off.includes('naip'));else{DEM=null;DEMFRESH=false;DEMR=null;DEMP=new Map();DEMWHY='gone'}await satSetup(sv,offd?ix:null,offd,'gone');return}
    // Offline or a server error: the copy from the last good read, if it isn't too old (it only opens saved packs);
    // a copy marked gone, or any 404 since the last fresh 200 (wiTopoGone: also when the mark and the delete both failed,
    // or a copy from before LY4c), opens nothing (LY4c).
    if(!fresh){if(!DB&&DBSLOW)why='slow';const have=DB&&await tx(DB,'readonly',s=>s.get(LIXK)).catch(e=>{if(slowDb(e))why='slow';return null});
      let tg=0;try{tg=+localStorage.getItem('wiTopoGone')||0}catch(e){}
      if(have&&(have.gone||tg>1e12))why='gone';
      else if(have&&Date.now()-(have.fetched||0)<=LIX_DAYS*864e5)try{ix=JSON.parse(await have.blob.text())}catch(e){ix=null}
      else if(have)why='old'}
    // Revoked sets (LY4b): not drawn when listed; their saved packs go on a fresh read, and the hunter is told.
    const rev=new Set(ix&&typeof ix==='object'&&ix.v===1&&Array.isArray(ix.revoked)?ix.revoked.filter(x=>typeof x==='string'&&DSET.test(x)):[]);
    let keys=DB?await tx(DB,'readonly',s=>s.getAllKeys()):[],dem=demOf(ix);if(dem&&rev.has(dem.set))dem=null;
    // Only with a fresh, usable index (a rejected one never removes anything; it has nothing to save again either).
    if(DB&&fresh&&dem&&rev.size){const gone=new Set();for(const k of keys)if(PACKK.test(k)&&rev.has(k.split('/')[1]))try{await tx(DB,'readwrite',s=>s.delete(k));gone.add(PACKK.exec(k)[1])}catch(e){console.warn('Topo: revoked pack not removed (never drawn):',e&&e.name)}
      if(gone.size){const n=gone.size;keys=await tx(DB,'readonly',s=>s.getAllKeys());DEMMSG=`Topo was replaced on this site: removed its old saved files for ${n} ${n===1?'county':'counties'} from this device. Save them again from the menu.`}}
    const open=new Map(),rd=(f,k)=>tx(DB,'readonly',s=>s.get(k)).catch(e=>{if(!slowDb(e))throw e;DEMLOST.add(f);return null});
    // Saved counties' packs: this set's, else the newest older set's (kept and drawn until "Update Topo" replaces it).
    if(dem&&DB)for(const f of sv){const p=dem.packs[f],cur=p&&'layers/'+p.file;let rec=cur&&keys.includes(cur)?await rd(f,cur):null;
      if(rec&&rec.version===p.sha256&&rec.blob&&rec.blob.size===p.size){open.set(f,{pm:demOpen(p.file,rec.blob),file:p.file,size:p.size});continue}
      if(DEMLOST.has(f))continue;let best=null;for(const k of keys){const m=PACKK.exec(k);if(!m||m[1]!==f||k===cur||rev.has(k.split('/')[1]))continue;const r=await rd(f,k);
        if(demRec(k,r)&&(!best||(r.fetched||0)>(best[1].fetched||0)))best=[k,r]}
      if(best&&!DEMLOST.has(f))open.set(f,{pm:demOpen(best[0].slice(7),best[1].blob),file:best[0].slice(7),size:best[1].blob.size})}
    // Only on a fresh, usable index: packs no saved county draws (unsaved counties, replaced or broken copies) go.
    if(DB&&fresh&&dem&&listed){const keep=new Set([...open.values()].map(o=>'layers/'+o.file));
      for(const k of keys)if(PACKK.test(k)&&!keep.has(k)&&!DEMLOST.has(PACKK.exec(k)[1]))await tx(DB,'readwrite',s=>s.delete(k)).catch(e=>console.warn('Topo: old pack not removed:',e&&e.name))}
    DEM=dem;DEMFRESH=fresh&&!!dem;DEMR=null;DEMP=open;DEMWHY=fresh?'':why;demForget();await satSetup(sv,ix,fresh,why,listed)}
  catch(e){console.warn('Topo: the layers index could not be used:',e&&e.name,e&&e.message);DEM=null;DEMFRESH=false;DEMP=new Map();if(slowDb(e))DEMWHY=SATWHY='slow';else if(!SATWHY)SATWHY='server'}}
// After the map exists (start, after its last status line): a removal message first (Topo on or off), then the choice,
// the Save size, and Topo if it was picked before; views start on movestart.
function demShow(){if(DEMMSG){say(withNeed(DEMMSG));DEMMSG=''}$('styleoff').hidden=STYLES;if(!STYLES){$('stybtn').hidden=false;return}if(map&&!demShow.on){demShow.on=1;map.on('movestart',demMove);map.on('idle',demIdle);
    if(typeof window!=='undefined'&&window.addEventListener){for(const e of ['online','offline'])window.addEventListener(e,drawNote);window.addEventListener('online',satAgain)}
    if(typeof window!=='undefined'&&window.addEventListener){window.addEventListener('pagehide',topoAway);document.addEventListener('visibilitychange',topoVis)}}drawStyles();drawSave();if(TOPOHUNG){TOPOHUNG=false;const b=$('mstat').textContent;demNote(TOPO_HUNG,'fail');if(b&&DEMSAID&&DEMSAID===DEMNOTE){const t=b+' '+DEMNOTE;say(t);DEMSAID=t;DEMSB=b}}if(map&&styleOn()){topoMark(true);demRestyle()}
  // Topo picked but it can't draw now (index timeout, offline, gone): said on the map too, not only under the picker.
  // Added to start's own status line (DEMSB keeps it, as demLate does), not in its place.
  else if(TOPO!=='map'&&!styleOn()&&pickNote()){const b=$('mstat').textContent;demNote(pickNote(),'fail');
    if(b&&DEMSAID&&DEMSAID===DEMNOTE){const t=b+' '+DEMNOTE;say(t);DEMSAID=t;DEMSB=b}}if(DEMP.size)ctrWarm()}
// LY7: Topo's restyle where a throw would leave Topo pressed on a Map style (the restored choice at start, demFail): the
// error is logged, TOPO goes to Map, DEMGEN++ (so tiles of the attempt that couldn't be shown no longer count toward a
// fallback or a view note), Map is applied again in its own try, and the note says so ('fail': also in #mstat).
// If Map can't be applied either, the note says the map couldn't switch back (BACK_FAIL, as demFail).
const BACK_FAIL='The map couldn’t switch back; reload the page.';
function demRestyle(){if(!map)return true;try{map.setStyle(style());return true}catch(x){console.warn('Map style not changed:',x)
  const was=TOPO;TOPO='map';DEMGEN++;topoMark(false);let back=true;try{map.setStyle(style())}catch(y){back=false;console.warn('Map style not restored:',y)}
  demNote(was!=='map'?`${STN[was]} couldn’t be shown right now${back?'; try again. Showing Map.':'. '+BACK_FAIL}`:'The map couldn’t redraw right now; reload the page.','fail');drawStyles();return false}}
// LY7: the map's WebGL context lost (on a phone: often GPU memory). With Topo showing: back to Map with a note, and the
// stored choice becomes Map (wiMapStyle; if that write fails the key is removed, which also means Map), so the next open
// doesn't restore Topo into the same loss (the hunter can pick it again). Without Topo: "The map stopped drawing; reload
// the page." Restored: style() applied again and that line goes. The hours, menus and tap-sheet text are HTML and keep
// working; while the context is lost map.style is null, so highlight() and retile() skip the map until it's back.
const GL_LOST='The map stopped drawing; reload the page.',GL_TOPO='Topo stopped drawing on this device. Showing Map; reload the page if the map stays blank.';
function glLost(){console.warn('Map: WebGL context lost');if(styleOn()){const was=TOPO;TOPO='map';DEMGEN++;topoMark(false);
    try{localStorage.setItem('wiMapStyle','map')}catch(e){try{localStorage.removeItem('wiMapStyle')}catch(x){console.warn('Map: stored style not reset:',x)}}demNote(inStyle(GL_TOPO,was),'fail');drawStyles()}
  else say(GL_LOST)}
function glBack(){console.warn('Map: WebGL context restored');if($('mstat').textContent===GL_LOST)say('');demRestyle()}
// LY7m: MapLibre keeps tiles that left the view, per source, five zoom levels' worth of screens (30 on a phone, over 100
// on a desktop). Each kept DEM tile is 1 MB of main-thread memory (its decoded elevations) plus its hillshade texture:
// in QA's 2 min pan (Dec 9) they were most of what Topo holds over Map (docs/layers.md, Memory). Topo keeps one screen of them (demKeepN; a
// tile that comes back into view is decoded again from its bytes in DEMC, with no read, while it is among the last
// DEMC_N; past that it is read again). MapLibre has
// no per-source option, so demCap sets the dem tile manager's own limit (a private field: check.py pins the vendored
// file's use of it) on every movestart, before a tile can leave the view, and on idle (a style applied during a move). If
// the manager or the field is gone (a MapLibre update), that is logged once and MapLibre's default stays.
const demKeepN=(w,h)=>(Math.ceil(w/512)+1)*(Math.ceil(h/512)+1);
function demCap(){if(!map||!topoOn()||!map.style)return;let why='';
  try{const tm=map.style.tileManagers,m=tm&&tm.dem,el=map.getContainer(),w=el.clientWidth,h=el.clientHeight;
    if(!tm||m&&!('_maxTileCacheSize' in m))why='MapLibre has no such limit';
    else if(m){if(w>0&&h>0)m._maxTileCacheSize=demKeepN(w,h);else why='the map has no size'}
    // LY7n: Topo is on and the style has loaded, but it has no dem source to limit (while a style loads that is normal).
    else if(typeof map.isStyleLoaded==='function'&&map.isStyleLoaded())why='the style has no dem tiles'}
  catch(e){why=e&&(e.message||e.name)||'error'}
  // LY7n: once per cause (a zero-size map at start no longer hides a missing limit later).
  const sd=demCap.said||(demCap.said=new Set());if(why&&!sd.has(why)){sd.add(why);console.warn('Topo: kept DEM tiles not limited:',why)}}
const demMove=()=>{VE++;VPEND=VGOOD=VBAD=VN=0;VK='';demCap()};
// A view note from an earlier view, when this view asked for no DEM tile (cached, zoomed out, Map): gone (DOM only).
// LY7: the first idle with Topo showing and contours not still loading (CTR 1: their restyle comes next) clears the
// crash-loop mark (Topo finished loading).
const demIdle=()=>{demCap();if(topoOn()?CTR!==1:photoOn())topoMark(false);if(DEMNK==='view'&&!VN&&!VPEND)demNote('')};
const demSrc=()=>topoOn()?{dem:{type:'raster-dem',tiles:[`wi://dem/{z}/{x}/{y}?g=${DEMGEN}`],tileSize:512,encoding:'terrarium',
  minzoom:RANGE&&DEMFRESH?DEM.min:Math.max(DEM.min,8),maxzoom:DEM.max,...(BOUNDS?{bounds:BOUNDS}:{})}}:{};
const demLayer=C=>topoOn()?[{id:'hillshade',type:'hillshade',source:'dem',paint:{'hillshade-shadow-color':C.hsShadow,'hillshade-highlight-color':C.hsHigh,
  'hillshade-accent-color':C.hsAccent,'hillshade-exaggeration':night()?.6:.7}}]:[];
// k: offline (no signal), norange (this connection can't stream it), server (a read failed), absent (the archive has no tile),
// pack (the county's saved Topo is on the device but can't be read, and nothing else has the tile).
const demErr=k=>Object.assign(new Error('dem-'+k),{k});
// LY7n (as OFF1c's reopen): the pmtiles library keeps a failed header or directory read for the life of its object, so
// after a read that failed for any reason but an abort the statewide file (pm is DEMR) is opened again by the next
// read, and a saved pack (o: its DEMP entry) gets a new object over the same blob.
function demReopen(o,e){if(e&&e.name==='AbortError')return;if(o===DEMR)DEMR=null;else if(o&&o.pm&&o.pm.source)o.pm=new pmtiles.PMTiles(o.pm.source)}
const demOff=()=>typeof navigator!=='undefined'&&navigator.onLine===false;
const lostAt=(L,z,x,y)=>L.size>0&&MAN.counties.some(c=>L.has(c.fips)&&c.bbox&&meets(c.bbox,tileBox(z,x,y)));
async function demTile(z,x,y,sig){if(!DEM||!MAN)throw demErr('server');let lost=z>=8&&lostAt(DEMLOST,z,x,y);
  if(z>=8){const bb=tileBox(z,x,y);for(const [f,o] of DEMP){const c=MAN.counties.find(q=>q.fips===f);if(!c||!c.bbox||!meets(c.bbox,bb))continue;
    try{const r=await o.pm.getZxy(z,x,y,sig);if(r&&r.data)return r.data}catch(e){demReopen(o,e);if(sig&&sig.aborted)throw e;lost=true;console.warn('Topo: saved pack read failed:',e&&e.name)}}}
  if(RANGE&&DEMFRESH){if(!DEMR)DEMR=streamed(LYR+DEM.file);const pm=DEMR;let r;
    try{r=await pm.getZxy(z,x,y,sig)}catch(e){demReopen(pm,e);if(sig&&sig.aborted)throw e;throw demErr(demOff()?lost?'pack':'offline':'server')}
    if(r&&r.data)return r.data;throw demErr('absent')}
  throw demErr(lost?'pack':demOff()?'offline':RANGE&&!DEMFRESH&&DEMWHY?'server':'norange')}
const DEM_WHY={offline:'you’re offline and Topo for this area isn’t saved on this device',norange:'this connection can’t stream Topo; save the county offline to keep it',
  pack:'the Topo saved on this device couldn’t be read; reload the page to try again',server:'the Topo files couldn’t be read right now; try again later'};
// UX-L1: the fallback to Map has its own sentences (what happened, what you see, what to do); DEM_FAILED is the
// first part alone, for when the map couldn't switch back either (BACK_FAIL follows it).
const DEM_FAIL={offline:'Topo didn’t load: you’re offline and this area isn’t saved on this device. Showing Map.',
  norange:'Topo didn’t load on this connection. Showing Map. Save the county offline to use Topo here.',
  pack:'Topo didn’t load: the copy saved on this device couldn’t be read. Showing Map. Reload the page to try again.',
  server:'Topo didn’t load, so you’re seeing Map. Try again later.'},
  DEM_FAILED={offline:'Topo didn’t load: you’re offline and this area isn’t saved on this device.',norange:'Topo didn’t load on this connection.',pack:'Topo didn’t load: the copy saved on this device couldn’t be read.',server:'Topo didn’t load.'};
// k: 'view' (this view's tiles) or 'fail' (the attempt fell back to Map). Notes go to #stylenote; only the fallback also
// goes to #mstat; while Save progress is showing there it waits (DEMLATE, LY4c) and saveCounty's demLate adds it after
// the Save's final status line. It leaves #mstat (back to that line, DEMSB) on any later note or once Topo loads again.
function demNote(t,k){DEMNOTE=t;DEMNK=t?k||'view':'';DEMLATE=false;
  if(DEMSAID&&$('mstat').textContent===DEMSAID)say(DEMSB);DEMSAID=DEMSB='';
  if(t&&k==='fail'){if(SAVING||$('mstat').textContent.startsWith('Downloading '))DEMLATE=true;else{say(t);DEMSAID=t}}
  drawNote()}
// After a Save's final status line (saveCounty, Topo on or off): a fallback that waited during the Save is added to it.
function demLate(){if(!DEMLATE)return;DEMLATE=false;if(DEMNK!=='fail'||!DEMNOTE)return;
  const b=$('mstat').textContent,t=b?b+' '+DEMNOTE:DEMNOTE;say(t);DEMSAID=t;DEMSB=b}
// Why Topo isn't fresh, under the picker (or alone, when Topo was picked but can't draw); and counties on an older set.
const STALE={offline:'You’re offline: Topo shows only for counties saved on this device.',
  server:'Topo’s file list couldn’t be read right now: Topo shows only for counties saved on this device.'};
const GONEWHY={gone:'Topo isn’t on the site right now; showing Map. Try again later.',old:'Topo needs a signal: this device last checked it over 30 days ago.',
  offline:'You’re offline and no Topo is saved on this device; showing Map.',server:'Topo couldn’t be checked right now; showing Map. Try again later.',
  slow:'This device was too slow to open what is saved for Topo; showing Map. Reload the page to try again.'};
function pickNote(){if(!STYLES)return '';if(isPh(TOPO))return satNote();if(!demAvail())return TOPO==='topo'&&GONEWHY[DEMLOST.size?'slow':DEMWHY==='offline'&&!demOff()?'server':DEMWHY]||'';
  const old=DEM?[...DEMP].filter(([,o])=>!o.file.startsWith(DEM.set+'/')).map(([f])=>(MAN&&MAN.counties.find(q=>q.fips===f)||{}).name).filter(Boolean):[];
  return [!DEMFRESH&&STALE[DEMWHY==='offline'&&!demOff()?'server':DEMWHY]||'',old.length===1?`Topo for ${old[0]} County is from an older update; update it from Save offline in Tools.`
    :old.length?`Topo for ${old.length} saved counties is from an older update; update them from Save offline in Tools.`:''].filter(Boolean).join(' ')}
// UX-L1: a 'fail' note (Topo fell back to Map, or the map couldn't switch) is ink with a blaze rule (.fail), and the
// coverage line is hidden while it shows (one line under the picker, not two). The coverage line's second sentence says
// why Topo has no contour lines on a browser without OffscreenCanvas (ctrNeed: not on CTR 3 alone, which a failed
// load in the app sets too). Never in #mstat, not counted. The note is a status region: its text is written only when it changes.
// iPhone / iPad: the iOS app (capacitor:), an iPhone / iPad user agent, or an iPad that says it is a Mac (touch points).
const ctrIos=()=>location.protocol==='capacitor:'||typeof navigator!=='undefined'&&(/iPhone|iPad|iPod/.test(navigator.userAgent||'')||/Macintosh/.test(navigator.userAgent||'')&&navigator.maxTouchPoints>1);
const ctrNeed=()=>typeof OffscreenCanvas!=='undefined'?'':ctrIos()?' Contour lines need iOS 16.4 or later.':' Contour lines aren’t supported in this browser.';
function drawNote(){const t=STYLES&&(DEMNOTE||pickNote())||'',fail=!!DEMNOTE&&t===DEMNOTE&&DEMNK==='fail',n=$('stylenote'),cv=$('stylecov'),ct=(satAvail()?satCov():'Topo covers Wisconsin only.')+(demAvail()?ctrNeed():'');if(n.textContent!==t)n.textContent=t;n.hidden=!t;$('stybtn').hidden=$('stylepick').hidden&&$('styleoff').hidden&&!t;
  n.className=fail?'fine fail':'fine';if(cv.textContent!==ct)cv.textContent=ct;cv.hidden=!(STYLES&&(demAvail()||satAvail()))||fail}
// Counts this attempt's tiles (DEMGEN in the URL) and this view's (VE when asked). Aborted reads (the map moved) and absent
// tiles count neither way; answers from an older attempt or view don't count there.
async function demFetch(p,ac){if(/\?c=1$/.test(p.url))return demCont(p,ac);
  const m=/^wi:\/\/dem\/(\d+)\/(\d+)\/(\d+)\?g=(\d+)$/.exec(p.url),g=m?+m[4]:-1,v=VE,sig=ac&&ac.signal,
    mine=()=>g===DEMGEN,view=()=>mine()&&v===VE;let res='',hit=false;
  if(mine()){APEND++;VPEND++;VN++}
  try{if(!m)throw demErr('server');
    // LY7n: a tile the map dropped before this ran (its signal is already aborted) is not read, answered or counted.
    if(sig&&sig.aborted)throw demErr('aborted');
    const k=m[1]+'/'+m[2]+'/'+m[3],h=DEMC.get(k)||DEMN.get(k);
    // LY7m: a tile read before and still kept (its bytes not handed to a worker) is answered from DEMC (or from the
    // contour reads, DEMN) with no read, so a tile MapLibre no longer keeps (demCap) comes back without a download, also
    // offline. LY7n: such an answer (hit) draws and counts for its view, but not as this attempt's proof that Topo can
    // be read (AGOOD): Topo picked again with no signal draws what is kept, and the first view that needs a read and
    // can't get one falls back to Map with the note in the status line (demFail), not a note only in the Layers sheet.
    hit=!!(h&&h.done&&h.done.byteLength);
    const d=hit?(demKeep(k,h),h.done):await demKeep(k,demTile(+m[1],+m[2],+m[3],sig));res='good';return {data:new Uint8Array(d)}}
  catch(e){if(!(sig&&sig.aborted))res=e&&e.k==='absent'?'':e&&e.k||'server';throw e}
  finally{if(res==='good'&&mine()&&DEMSAID&&$('mstat').textContent===DEMSAID){say(DEMSB);DEMSAID=DEMSB=''}
    // OFF1d: what this answer counted as (DEMOK, the last DEMOK_N tiles), so demBadTile can take it back. A kept
    // answer (hit) after this attempt's own read of the tile keeps that read on record.
    if(m&&mine()){const k=m[1]+'/'+m[2]+'/'+m[3],was=DEMOK.get(k);DEMOK.delete(k);if(res==='good'){DEMOK.set(k,{g,v:view()?v:-1,hit:hit&&!(was&&was.g===g&&!was.hit)});while(DEMOK.size>DEMOK_N)DEMOK.delete(DEMOK.keys().next().value)}}
    if(mine()){APEND--;if(res==='good'){if(!hit)AGOOD++}else if(res){ABAD++;AK=res}
    if(view()){VPEND--;if(res==='good')VGOOD++;else if(res){VBAD++;VK=res}}
    if(!APEND&&ABAD&&!AGOOD)demFail(AK);else if(view()&&!VPEND&&AGOOD&&(VBAD||DEMNK==='view'))demNote(VBAD?`Topo isn’t available for ${VGOOD?'part of ':''}this view: ${DEM_WHY[VK]||DEM_WHY.server}.`:'')}}}
// LY10: the hillshade's DEM reads (in flight, or among the last DEMC_N done), so the contour worker's read of the same
// tile (wi://dem/z/x/y?c=1, demCont) doesn't fetch it again. A failed or aborted read leaves at once. LY7m: 32 (was 16),
// about 130 KB each, since the hillshade's own second read of a tile is answered from here too (p.done, demFetch).
// LY7p: the contour worker's own reads (the ring of neighbour tiles round each contour tile: about 14 more DEM tiles for
// one z12 phone view) are kept apart in DEMN (the last DEMN_N), so they no longer push the hillshade's tiles out of
// DEMC: its 32 are hillshade tiles only (five z12 phone views of 6). Both are looked up by both kinds of read.
// demForget: nothing kept answers after the set of files that can be read has changed (the index read at start, a pack
// saved or removed: LY7n) or MapLibre couldn't use a tile (demBadTile).
const DEMC=new Map(),DEMC_N=32,DEMN=new Map(),DEMN_N=32;
function demKeep(k,p,M=DEMC,n=DEMC_N){M.delete(k);M.set(k,p);if(!('done' in p))p.then(d=>{p.done=d},()=>{p.done=null;for(const X of [DEMC,DEMN])if(X.get(k)===p)X.delete(k)});
  while(M.size>n)M.delete(M.keys().next().value);return p}
function demForget(){DEMC.clear();DEMN.clear()}
// LY7n: MapLibre's error for a DEM tile (bytes that aren't an image, e.g. a sign-in page a hotspot answered with, or a
// failed read): what is kept for that tile goes, so the next ask reads it again instead of the same bytes.
// OFF1d: and an answer demFetch counted as read (DEMOK) is counted as failed instead, for this attempt and, when it is
// still this view's, this view: a Topo whose every tile can't be drawn falls back to Map (demFail), and a view with
// such a tile gets the view note, instead of holes with only a console error. A failed read was counted by demFetch
// and has no DEMOK entry.
const DEMOK=new Map(),DEMOK_N=256;
function demBadTile(e){const id=e&&e.sourceId==='dem'&&e.tile&&e.tile.tileID&&e.tile.tileID.canonical;if(!id||!Number.isInteger(id.z))return;
  const k=id.z+'/'+id.x+'/'+id.y;DEMC.delete(k);DEMN.delete(k);const o=DEMOK.get(k);DEMOK.delete(k);if(!o||o.g!==DEMGEN||!topoOn())return;
  if(!o.hit)AGOOD--;ABAD++;AK='server';const vw=o.v===VE;if(vw){VGOOD--;VBAD++;VK='server'}
  if(!APEND&&!AGOOD)demFail(AK);else if(vw&&!VPEND&&AGOOD)demNote(`Topo isn’t available for ${VGOOD?'part of ':''}this view: ${DEM_WHY.server}.`)}
// A contour DEM read: the hillshade's answer for that tile when there is one (a copy: MapLibre hands the buffer to its
// worker), else its own read through demTile (a saved pack first, else a range read; offline from a saved pack). Not
// counted: the hillshade reads the same tiles, and its counts carry the notes and the fallback. Only while Topo shows.
async function demCont(p,ac){const m=/^wi:\/\/dem\/(\d+)\/(\d+)\/(\d+)\?c=1$/.exec(p.url),sig=ac&&ac.signal;
  if(!m||!topoOn())throw demErr('server');const z=+m[1],x=+m[2],y=+m[3],h=DEMC.get(z+'/'+x+'/'+y)||DEMN.get(z+'/'+x+'/'+y);let absent=false;
  // Its own abort still ends the wait; a read error of the shared read (offline, server) is the answer too (no second
  // download); an aborted hillshade read (or a buffer MapLibre already moved) means read it here.
  if(h)try{const b=await (sig?Promise.race([h,new Promise((_,no)=>{if(sig.aborted)no(demErr('aborted'));else sig.addEventListener('abort',()=>no(demErr('aborted')),{once:true})})]):h);
    return {data:new Uint8Array(b).slice()}}catch(e){if(sig&&sig.aborted)throw e;if(e&&e.k==='absent')absent=true;else if(e&&e.k)throw e}
  // Its own reads are shared too (MapLibre's workers ask for the same neighbours), in DEMN (LY7p).
  if(!absent)try{return {data:new Uint8Array(await demKeep(z+'/'+x+'/'+y,demTile(z,x,y,sig),DEMN,DEMN_N)).slice()}}catch(e){if(sig&&sig.aborted||!e||e.k!=='absent')throw e}
  // The archive has no such tile (outside the statewide rectangle: past the state line or out on the lake). The worker asks
  // for it only as a neighbour of a contour tile inside the data's bounds, and a failed neighbour fails that whole tile (the
  // library's sparse mode needs a 404 status, which MapLibre's worker forwarding doesn't carry). LY10b: it gets DEM_BLANK,
  // every pixel Terrarium -32768 m, which the library reads as no data (NaN), so no line is drawn into it; the nearest real
  // tile it got before drew false lines along the rectangle's edge (IL / MN / UP / lakes at z11). A read that failed
  // (offline, server, not saved) still fails: H1's reload asks again.
  // LY10b: one inside the data's bounds would be a hole in our DEM, not the state's edge: logged once a session.
  if(!demCont.hole&&BOUNDS){const b=tileBox(z,x,y),cx=(b[0]+b[2])/2,cy=(b[1]+b[3])/2;
    if(cx>=BOUNDS[0]&&cx<=BOUNDS[2]&&cy>=BOUNDS[1]&&cy<=BOUNDS[3]){demCont.hole=1;console.warn('Topo: no DEM tile inside the data bounds (a hole in the DEM?):',z+'/'+x+'/'+y)}}
  return {data:DEM_BLANK.slice()}}
// A 512 px 1-bit black PNG (111 bytes): Terrarium 0,0,0 = -32768 m, below the library's -12000 m floor, so all no data.
const DEM_BLANK=Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAgAAAAIAAQAAAADcA+lXAAAANklEQVR42u3BAQEAAACCIP+vbkhAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAB8G4IAAAFjdVCkAAAAAElFTkSuQmCC'),c=>c.charCodeAt(0));
// Every tile of this attempt failed: back to Map once (the stored choice stays Topo, so the next open tries again).
// LY7: if the restyle to Map throws, the note says the map couldn't switch back (it may still show Topo), logged.
function demFail(k){if(!styleOn())return;const was=TOPO,ph=photoOn();if(ph)SATFELL=was;TOPO='map';DEMGEN++;APEND=0;topoMark(false);demNote(ph?satFail(k,was):DEM_FAIL[k]||DEM_FAIL.server,'fail');
  drawStyles();try{if(map)map.setStyle(style())}catch(x){console.warn('Map style not changed:',x);
    demNote(`${inStyle(DEM_FAILED[k]||DEM_FAILED.server,was)} ${BACK_FAIL}`,'fail')}}
// Save: the county's pack when a fresh index lists one this device doesn't draw yet (missing, or an older set's).
const demNeed=c=>STYLES&&DEM&&DEMFRESH&&c&&!DEMLOST.has(c.fips)&&DEM.packs[c.fips]&&(!DEMP.has(c.fips)||DEMP.get(c.fips).file!==DEM.packs[c.fips].file)?DEM.packs[c.fips]:null;
const demHave=c=>DEMP.has(c.fips)?DEMP.get(c.fips).size:0;
// Downloaded and checked (getFile: size + sha256, not stored there), written here (a failed write throws, e.g.
// QuotaExceededError) and read back before it counts as saved; then the older set's pack for that county goes.
async function demSave(c,p,onp){if(!DB)throw new Error('nodb');const key='layers/'+p.file;
  const blob=await getFile(null,key,{bytes:p.size,sha256:p.sha256},onp,LYR+p.file,SAVE_STALL);
  await tx(DB,'readwrite',s=>s.put({file:key,version:p.sha256,blob,fetched:Date.now()}),'files',true);
  const back=await tx(DB,'readonly',s=>s.get(key));if(!back||back.version!==p.sha256||!back.blob||back.blob.size!==p.size)throw new Error('readback');
  const on=topoOn(),old=DEMP.get(c.fips);DEMP.set(c.fips,{pm:demOpen(p.file,back.blob),file:p.file,size:p.size});demForget();
  if(old&&old.file!==p.file)await tx(DB,'readwrite',s=>s.delete('layers/'+old.file)).catch(e=>console.warn('Topo: old pack not removed:',e&&e.name));
  // The first pack Topo can draw from, with Topo the stored choice (demDrop took it off the map, or the map opened with
  // none): a new attempt, as a pick starts one, and the style. Not before the map exists (start()'s own first Save:
  // start() applies the stored choice itself). The picker shows again either way (drawStyles).
  const cw=await ctrWarm();if(STYLES&&map&&!on&&topoOn()){DEMGEN++;AGOOD=ABAD=APEND=0;AK='';demMove();DEMR=null;demNote('');topoMark(true);drawStyles();demRestyle()}else drawStyles();return cw}
// Why a pack didn't save, for the status line.
const demWhy=(e,p)=>e&&e.name==='QuotaExceededError'?`there isn’t enough room on this device (${MB(p.size)})`:e&&e.message==='nodb'?DBSLOW?SLOWDB:'this browser won’t let the map keep it offline'
  :e&&(e.message==='readback'||e.message==='idb stuck'||/^(Unknown|InvalidState|Abort|TransactionInactive|DataClone)Error$/.test(e.name))?'this device didn’t keep the file; try Save again':e&&/ (size|checksum|404|410)$/.test(e.message||'')?'its file is being updated; try Save again later'
  :'check your signal and press Save again';
// Remove: every saved Topo file of that county (this set's and older ones). LY7n: nothing read from it is kept
// (demForget). When that was the last pack Topo could draw from (no range reads), Topo can't show any more: the map goes
// back to Map (its own try: the choice stays Topo whatever happens), the picker goes (drawStyles) and the note under
// it says why: pickNote's reason when it has one (offline, index not read), else NOPACK; an older view note goes. The
// stored choice stays Topo, and demSave brings Topo back when a pack is saved again.
const NOPACK='No Topo is saved on this device now, and this connection can’t stream it; showing Map.';
// hung: the phone already failed to finish a delete, so none is tried; returns whether one didn't finish.
async function demDrop(f,hung){const on=topoOn();DEMLOST.delete(f);DEMP.delete(f);demForget();if(STYLES){const off=on&&!topoOn();if(off){DEMGEN++;APEND=0;topoMark(false);demNote(pickNote()?'':NOPACK,'pick')}drawStyles();
    if(off)try{if(map)map.setStyle(style())}catch(x){console.warn('Map style not changed after Remove:',x);demNote('Topo was removed from this device. '+BACK_FAIL,'fail')}}if(!DB||hung)return !!hung;
  for(const k of await tx(DB,'readonly',s=>s.getAllKeys()).catch(e=>{console.warn('Topo: packs not listed for removal (the next fresh open removes them):',e&&e.name);return []})){const m=PACKK.exec(k);if(m&&m[1]===f&&!hung)await tx(DB,'readwrite',s=>s.delete(k)).catch(e=>{hung=slowDb(e);console.warn('Topo: pack not removed:',e&&e.name)})}return !!hung}
// The style button on the map shows the style on it now (a small drawing, stypic) and opens the choice; with nothing to choose it is hidden.
// Told that they are off for this browser (?styles=0) it stays, so the way back on is there.
function drawStyles(){const dm=STYLES&&demAvail(),ph=STYLES&&satAvail(),ok=dm||ph,now=styleOn()?TOPO:'map';$('stylepick').hidden=!ok;
  $('stybtn').setAttribute('aria-label','Map style: '+STN[now]);$('stylbl').textContent=STN[now];$('stypic').setAttribute('href','#sp-'+now);$('demcr').hidden=!topoOn();$('satcr').hidden=!photoOn();drawNote();
  for(const b of $('stylepick').querySelectorAll('[data-style]')){const k=b.dataset.style;b.hidden=k==='topo'?!dm:isPh(k)?!ph:false;b.setAttribute('aria-pressed',String(k===now))}
  // The legend's squares follow the colors on the map (pal).
  const k=photoOn()?'photo':now;if(k!==(drawStyles.k||'map')){drawStyles.k=k;drawToggles();zoomHint()}}
// A pick restyles the map (night mode keeps working: style() reads both); focus stays on the pressed button.
// A pick that changes the style counts map-style-<t> once the switch is done (AN-topo); a re-pick does nothing.
// LYS1: style() or setStyle throwing: the pick goes back (TOPO, the buttons; wiMapStyle is written only after the
// restyle worked), the note says so (Topo: a 'fail' note like demFail, "Showing Map.", also in #mstat; Map: under the
// picker only), logged, nothing counted. Only a throw is caught: an error MapLibre reports later through its 'error' event
// isn't (the style is ours and built the same way for both picks). The previous style is applied again in its own try, and
// a failed Topo pick's DEMGEN++ drops that attempt's late tiles (they can't count toward a fallback). The Map-pick note is
// kind 'pick': under the picker until the next pick (no idle or view clears it).
// LY6: Satellite and Hybrid read the same tiles, so going from one to the other keeps them and the attempt. A pick from or to a photo style is not
// counted: the counts stay "switching the map style between Map and Topo", as privacy.html says.
$('stylepick').addEventListener('click',e=>{const b=e.target.closest('[data-style]');if(!b||!STYLES)return;const k=b.dataset.style,t=k==='topo'||isPh(k)?k:'map';SATFELL='';
  if(t===TOPO||!(t==='topo'?demAvail():isPh(t)?satAvail():demAvail()||satAvail()))return;const was=TOPO,pic=isPh(t);TOPO=t;
  if(t==='topo'||pic&&!isPh(was)){SBARE=false;DEMGEN++;AGOOD=ABAD=APEND=0;AK='';demMove();DEMR=null}
  demNote('');drawStyles();topoMark(t!=='map');
  try{if(map)map.setStyle(style())}catch(x){console.warn('Map style not changed:',x);TOPO=was;if(t!=='map')DEMGEN++;topoMark(false);
    let back=true;try{if(map)map.setStyle(style())}catch(y){back=false;console.warn('Map style not restored:',y)}
    if(t!=='map')demNote(`${STN[t]} couldn’t be shown right now${back?`; try again. Showing ${STN[styleOn()?was:'map']}.`:'. '+BACK_FAIL}`,'fail');
    else demNote(back?'The map style couldn’t change right now; try again.':'The map style couldn’t change right now. '+BACK_FAIL,'pick');drawStyles();return}
  try{localStorage.setItem('wiMapStyle',t)}catch(e){}
  if(pic||isPh(was))return;
  if(t==='topo')countEv('map-style-topo','Map style: Topo');else countEv('map-style-map','Map style: Map')});

