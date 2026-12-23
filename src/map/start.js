// ---- the map with no map data: opened with no signal and nothing saved, spots still show and can be marked ----
const PLAINLAND='<h3>Land here</h3><div class="lc"><p><b>This part of the map isn’t saved on your phone.</b></p><p class="sub">The map can’t tell what land this is or who owns it. With a signal again, tap Try again.</p></div>';
// ... or it is saved, or may be, and the phone was too slow to hand it over.
function plainLand(lat,lng){const n=countyAt(lat,lng),c=MAN&&(MAN.counties||[]).find(x=>x.name===n);if(!(c?slowC(c):SLOWALL))return PLAINLAND;
  return `<h3>Land here</h3><div class="lc"><p><b>${n?slowLead(esc(n),!c||SLOWALL):'Any map saved on this device couldn’t be opened'}.</b></p><p class="sub">The map can’t tell what land this is or who owns it. ${SLOWLOAD}</p></div>`}
function plainStyle(){const C=COLORS[night()?'night':'day'],ln=(k,color,w,x)=>({id:k+'-line',type:'line',source:'lines',filter:['==',['get','k'],k],paint:{'line-color':color,'line-width':w,...x}});
  return {version:8,sources:{lines:{type:'geojson',data:LINES},...markSrc()},layers:[{id:'bg',type:'background',paint:{'background-color':C.bg}},ln('county',C.county,1.2),ln('area',C.text,2.5,{'line-opacity':.8}),ln('zone',C.mute,1.5,{'line-dasharray':[6,4]}),...markLayers()]}}
function plainMap(){if(map||typeof maplibregl==='undefined'||!maplibregl.Map)return;PLAIN=true;let v=null;if(HASHV===undefined)HASHV=hashView();
  try{if(HASHV)VGPS=true;v=HASHV||JSON.parse(localStorage.getItem('wiMapView')||'null');if(!Array.isArray(v)||v.length!==3||!v.every(Number.isFinite))v=null}catch(e){}
  if(location.hash)try{history.replaceState(null,'',location.pathname+location.search)}catch(e){}
  try{map=new maplibregl.Map({container:'map',style:style(),center:v?[v[0],v[1]]:[-89.8,44.6],zoom:v?v[2]:7.5,maxBounds:[-93.2,42.2,-86.4,47.4],...MAPZ,attributionControl:false,dragRotate:false,pitchWithRotate:false,touchPitch:false,
    locale:{'Map.Title':'Land map. Arrow keys move it; with Check a spot on, Enter checks the spot under the cross-hair.'}})}catch(e){console.warn('Plain map not drawn:',e&&e.name);map=null;PLAIN=false;sentAuto();return}
  map.touchZoomRotate.disableRotation();map.keyboard.disableRotation();map.addControl(new maplibregl.NavigationControl({showCompass:false}),'top-right');
  map.on('click',mapTap);map.on('styleimagemissing',markImage);map.on('style.load',marksDraw);map.once('style.load',sentAuto);map.on('error',e=>console.error(e&&e.error||e));
  map.on('moveend',viewSave);liveHooks();credMap();
  padNow=null;fitSheet();map.on('resize',mapResized);map.on('movestart',e=>{if(e.originalEvent)pinDue=0});liveDraw()}
// Try again (start) replaces it with the real map.
function plainEnd(){if(SPOTIN&&lastShow&&lastShow[3]===SENT_ID)SPOTIN.shown=false;if(!PLAIN)return;clearSpot();barHide();meGone();folQuiet();FOLE=false;if(map)map.remove();map=null;PLAIN=false;padNow=null}

async function start(){plainEnd();
  $('retry').hidden=true;say('Opening the land map…');NEEDUP.clear();SLOWC.clear();OLDF.clear();OLDW.clear();NEEDSAID='';OVOK.clear();OVBAD.clear();OVW.clear();OVF.clear();OVG=-1;OFFLEAD='';OFFCN=null;BASEW.clear();BADSAID.clear();RANGEBACK=false;PROBEN=0;PROBET=0;PROBEW.clear();
  DBSLOW=false;if(!DB)DB=await openDb();
  try{MAN=await manifest(DB)}catch(e){SLOWALL=DBSLOW;say('Couldn’t load the land map. '+(SLOWALL?slowMsg([]):'Check your signal and try again.'));$('retry').hidden=false;plainMap();return}
  // Names API path (NA5): set up from this manifest and sweep saved map areas (expired / names off) before anything is drawn.
  NAPI.note=on=>{$('lblnote').textContent=on?LBL_PAUSED:''};NAPI.ui=drawSave;await napiSetup(MAN,DB);
  // Names API memory rules (once per page): answers expire after an hour (checked every minute), are dropped after 10 min in
  // the background, and names on / off is re-checked when the tab comes back and every 30 min (kill switch in an open tab).
  if(!start.w){start.w=1;napiWatch(document,recheckNames);setInterval(napiAge,6e4);setInterval(()=>{if(!document.hidden)recheckNames()},NAPI_RECHECK);}
  const have=(MAN.counties||[]).filter(hasData);
  if(!have.length){say('No land map data right now. Try again later.');$('retry').hidden=false;plainMap();return}
  // Saved counties. Never set before: the old map saved every county it opened, so keep the ones still on this device.
  let sv=savedSet(),first=false,listed=true;try{first=localStorage.getItem('wiMapSaved')===null}catch(e){}
  if(DB&&first)try{const keys=new Set(await tx(DB,'readonly',s=>s.getAllKeys()));sv=new Set(have.filter(c=>keys.has(c.base)).map(c=>c.fips));setSaved(sv)}catch(e){listed=false}
  SLOWALL=first&&(!listed||!DB&&DBSLOW);
  // Drop saved files the manifest no longer lists, and map files of counties that aren't saved (not when that first list couldn't be made: nothing says which are saved).
  // Names files too: one stays only while its county is saved (QC2).
  const keep=new Set(have.filter(c=>sv.has(c.fips)).flatMap(c=>[c.base,c.overlays,c.own,c.names])),nm=new Set(MAN.counties.map(c=>c.names).filter(Boolean));
  // LY4: saved Topo files (layers/…) are never swept here, Topo on or off; demSetup keeps or removes them (docs/land-map.md).
  if(DB&&listed)try{for(const k of await tx(DB,'readonly',s=>s.getAllKeys()))if(k!=='manifest.json'&&!/^layers\//.test(k)&&(!MAN.files[k]||((/\.pmtiles$/.test(k)||nm.has(k))&&!keep.has(k))))await tx(DB,'readwrite',s=>s.delete(k)).catch(e=>console.warn('Start-up sweep: a file not removed:',e&&e.name))}catch(e){console.warn('Start-up sweep: saved files not listed:',e&&e.name)}
  // No names file is kept (NA7bc: names come only from lookups and saved map areas); one saved before is deleted.
  await namesFilesDrop();
  COVER=new Set(have.map(x=>x.name));
  CWD=cwdOf(MAN);drawToggles();
  OWNF=new Set(have.filter(c=>apiOn(c)&&c.own&&MAN.files[c.own]).map(c=>c.fips));OWN=OWNF.size?'own':'';
  MFLO=new Set(have.filter(c=>!c.mfla).map(c=>c.fips));
  const bb=have.map(c=>c.bbox).filter(Boolean),w=Math.min(...bb.map(b=>b[0])),s=Math.min(...bb.map(b=>b[1])),e=Math.max(...bb.map(b=>b[2])),n=Math.max(...bb.map(b=>b[3]));
  BOUNDS=[w,s,e,n];
  $('cov').textContent=have.length<=3?'Land data: '+have.map(c=>c.name).join(', ')+(have.length>1?' counties':' County'):`Land data for ${have.length} counties`;
  $('asofd').textContent=asofLine(have);$('covm').textContent=$('cov').textContent+'.';
  findHave(have);
  // LY4: the layers index is read in the background (not after ?styles=0); the map never waits for it.
  const demReady=demSetup(sv,listed);
  // SV1: saved counties are refreshed with a keep check; a file the device didn't keep, an older copy used offline (keep.stale)
  // or one that couldn't be opened marks the county not up to date (NEEDUP: #saved, #mstat, the Save button updates it).
  // A saved county the phone doesn't hand over in time is named, not downloaded again (SLOWC); part: only its property lines didn't open.
  // The updates have a limit (OPEN); then the copies that are here are shown.
  const late=[],part=[],until=Date.now()+OPEN.all;let up=false;const upd=()=>{if(!up){up=true;say('Updating your saved county maps…')}};
  for(const c of have)if(sv.has(c.fips)){if(!DB&&DBSLOW){late.push(c.name);SLOWC.add(c.fips);continue}const kp={stale:true,open:true,until};try{await openPacks(c,upd,OPEN.file,kp)}catch(e){if(e&&e.message==='idb unread'){if(PACKS.has(c.base)&&PACKS.has(c.overlays))part.push(c.name);else{late.push(c.name);SLOWC.add(c.fips)}console.warn('Saved county map not opened: this device was slow to answer');continue}if(!kp.err)kp.err=e||new Error('open')}
    if(kp.oldf)for(const f of kp.oldf)OLDF.set(f,c.fips);
    if(kp.err||kp.old){NEEDUP.add(c.fips);console.warn('Saved county map not up to date on this device:',kp.err?kp.err.name:'an older copy')}}
  RANGE=await probeRange();
  const shown=()=>{const n=have.filter(c=>PACKS.has(c.base)&&!SLOWC.has(c.fips)).map(c=>c.name);return n.length?savedMsg(n,MAN.fresh):''};
  let view=null;try{const v=JSON.parse(localStorage.getItem('wiMapView')||'null');if(Array.isArray(v)&&v.length===3&&v.every(Number.isFinite))view=v}catch(e){}
  // IN6 / W1: a link from the hours page (map/#lat,lon[,zoom]) opens there instead of the last view (hashView); the
  // fragment is then cleared from the address bar. Like the saved view, its county is never counted (below).
  // Read once per page (HASHV), so Retry after a failed first load still opens there.
  {if(HASHV===undefined)HASHV=hashView();if(HASHV){view=HASHV;VGPS=true}if(location.hash)try{history.replaceState(null,'',location.pathname+location.search)}catch(e){}}
  // AN2: the opening view's county is never counted on this load (the saved view can be where My location left the map).
  if(view){const n=countyAt(view[1],view[0]),c=n&&MAN.counties.find(x=>x.name===n);if(c)CSEEN.add(c.fips)}
  // QA AN2 (2026-12-06): with no saved view the map opens on the first county's outline; that county (and the county at
  // its outline's center) is never counted either, so zooming in place on a first visit sends nothing.
  else{const b=have[0].bbox,n=b&&countyAt((b[1]+b[3])/2,(b[0]+b[2])/2),c=n&&MAN.counties.find(x=>x.name===n);CSEEN.add(have[0].fips);if(c)CSEEN.add(c.fips)}
  // No range requests here (or offline): whole files, like the first land map. The county in view is downloaded if none is saved.
  if(!RANGE&&!PACKS.size){if(late.length||SLOWALL){say(slowMsg(late));$('retry').hidden=false;plainMap();return}
    if(!MAN.fresh){say('You’re offline and no county map is saved on this device. Connect and try again.');$('retry').hidden=false;plainMap();return}
    const c0=(view&&have.find(c=>c.name===countyAt(view[1],view[0])))||have[0];
    if(!await saveCounty(c0,true)){$('retry').hidden=false;plainMap();return}}
  else if(RANGE)say('');
  else say(shown());
  // OFF1: the saved line is this page's to replace (offNote) only when it is what the status line says now.
  {const m=shown();OFFLEAD=!RANGE&&PACKS.size&&m&&$('mstat').textContent===m?m:''}
  for(const t of [late.length||SLOWALL?slowMsg(late):'',part.length?slowMsg(part,true):''])if(t)say(($('mstat').textContent?$('mstat').textContent+' ':'')+t);
  if(NEEDUP.size){NEEDSAID=needMsg(have.filter(c=>NEEDUP.has(c.fips)).map(c=>c.name));say(($('mstat').textContent?$('mstat').textContent+' ':'')+NEEDSAID)}
  maplibregl.addProtocol('wi',lostTile);
  try{map=new maplibregl.Map({container:'map',style:style(),...(view?{center:[view[0],view[1]],zoom:view[2]}:{bounds:have[0].bbox,fitBoundsOptions:{padding:10}}),
    maxBounds:[w-.25,s-.2,e+.25,n+.2],...MAPZ,attributionControl:false,dragRotate:false,pitchWithRotate:false,touchPitch:false,
    locale:{'Map.Title':'Land map. Arrow keys move it; with Check a spot on, Enter checks the spot under the cross-hair.'}})}
  catch(err){say('This device can’t draw the map (WebGL is off or not supported).');sentAuto();return}
  if(!view){
    // Open at least at PZ-0.95 (county center kept), so one press of + shows property lines (QA M9).
    if(map.getZoom()<PZ-.95)map.jumpTo({zoom:PZ-.95});
  }
  map.touchZoomRotate.disableRotation();map.keyboard.disableRotation();
  map.addControl(new maplibregl.NavigationControl({showCompass:false}),'top-right');
  map.on('click',mapTap);map.on('styleimagemissing',markImage);map.on('style.load',marksDraw);map.once('style.load',sentAuto);
  map.on('styleimagemissing',e=>{const m=/^hatch-(day|night|photo)$/.exec(e.id);if(m&&!map.hasImage(e.id))map.addImage(e.id,hatch(m[1]==='photo'?PHOTO.day.closed:COLORS[m[1]].closed))});
  // The last view the hunter chose by hand stays on this device only (viewSave), so the map opens there. A move that follows
  // the hunter (folMove) resets nothing, counts nothing and uses up none of reprobe's tries.
  map.on('moveend',e=>{if(!folMove(e))SECN=4;viewSave(e);drawSave();if(!e.lm1&&!e.town&&!VGPS)countCounty()});
  map.on('moveend',offNote);offNote();map.on('moveend',e=>{if(!folMove(e))reprobe()});lostHooks();liveHooks();credMap();
  // OFF1: a land tile MapLibre couldn't use is no answer (ovErr). With a listener MapLibre no longer logs errors itself:
  // logged here until the contour hook (ctrErr, which logs them too) is on.
  map.on('error',e=>{ovErr(e);demBadTile(e);if(!ctrHook.on)console.error(e&&e.error||e)});
  fitSheet();map.on('resize',mapResized);map.on('movestart',e=>{if(e.originalEvent)pinDue=0});
  map.on('zoomend',zoomHint);map.on('load',zoomHint);map.on('idle',()=>{namesInView();refreshLabels()});map.on('sourcedata',ownTile);
  map.on('render',landLabels);map.on('moveend',()=>{LBLDUE=true});
  map.on('sourcedata',e=>{if(e.sourceId==='base'&&e.tile)RIVG++});map.on('idle',rivDraw);map.on('moveend',e=>{if(!folMove(e))rivDraw(e)});map.on('idle',forestLook);
  liveDraw();drawSave();secRefreshAll().catch(()=>{});
  map.on('webglcontextlost',glLost);map.on('webglcontextrestored',glBack);
  demReady.then(demShow).catch(e=>console.warn('Topo: not shown:',e&&(e.message||e.name)));
  $('iosnote').hidden=!iosWeb();
  countEv('map-open','Map opened');
}
// AN2: which county the map is showing, as a county total: once per county per page load, only after the map is moved
// and settles at zoom 10+ on a county with land data (not the opening view, which can be where "My location" left it, and
// never the county of "My location"). The path holds only that county's 3-digit FIPS code from the manifest's county list.
const CSEEN=new Set();
let HASHV;
// #lat,lon[,zoom[,kind]] (lat 42.4-47.4, lon -93 to -86.7, zoom 7.5-17, default 13) inside Wisconsin (outline or a county),
// as [lon, lat, zoom]; anything else is ignored (null). The hours page's "Land map here" (zoom 14) can be the phone's own
// location, and nothing in the link says which or how exact it is: its label squares are held (gpsHold, FT2b) before there is
// a map. Its "Land map at <town>" (zoom 12) is a town's center, so that one isn't. A kind (one of MKK's, FT3) makes it a spot
// someone sent: held at any zoom, and shown once there is a map (SPOTIN, sentShow). A copy of the page from before FT3 ignores
// such a link.
const linkIn=(lat,lng)=>lat>=42.4&&lat<=47.4&&lng>=-93&&lng<=-86.7&&!!(inLand(lat,-lng)||countyAt(lat,lng));
function hashView(){const m=/^#(-?\d{1,2}(?:\.\d{1,7})?),(-?\d{1,3}(?:\.\d{1,7})?)(?:,(\d{1,2}(?:\.\d{1,2})?)(?:,([a-z]{1,12}))?)?$/.exec(location.hash||'');if(!m)return null;
  const lat=+m[1],lng=+m[2],z=m[3]===undefined?13:+m[3],k=m[4];
  if(!(z>=7.5&&z<=17)||!linkIn(lat,lng)||k!==undefined&&!ownKind(k))return null;
  if(z>12||k)gpsHold(lng,lat,HOLD_M);if(k)SPOTIN={kind:k,lat,lon:lng};
  return [lng,lat,z]}
function countCounty(){if(!map||!MAN||map.getZoom()<10)return;const m=map.getCenter(),n=countyAt(m.lat,m.lng),
  c=n&&MAN.counties.find(x=>x.name===n&&hasData(x));if(!c||!/^\d{3}$/.test(c.fips)||CSEEN.has(c.fips))return;
  CSEEN.add(c.fips);countEv('map-county-'+c.fips,'Map county '+c.fips)}
// MP2: a start that takes long says so, and one that breaks before there is a map ends in words and Try again, never in a blank page.
async function startMap(){const off=limit(()=>{if($('mstat').textContent==='Opening the land map…')say('Still opening the land map. Your signal may be weak.')},OPEN.say);
  try{await start()}catch(e){console.error('Land map not opened:',e);if(!map||PLAIN){say('Couldn’t open the land map. Try again, or reload the page.');$('retry').hidden=false;try{plainMap()}catch(x){console.warn('Plain map not drawn:',x)}}}
  finally{off()}}
$('retry').addEventListener('click',startMap);
if(typeof maplibregl==='undefined'||typeof pmtiles==='undefined')$('mstat').textContent='The map code didn’t load. Reload the page to try again.';else startMap();
// FT1b: a first visit loads this page and MapLibre before the service worker has it, so nothing of them would be there with no
// signal. Once a worker runs (and again when a new one takes over) it is asked to keep them (sw.js keepMap; no request of its
// own when it has them; keep-map-new: this visit's address isn't the plain one, so the browser's copy of that may be old). The fonts are asked for apart, on the website only. Not in the iPhone app: its page is in the app, not on https.
if('serviceWorker' in navigator&&location.protocol==='https:'){const sw=navigator.serviceWorker,keep=()=>sw.ready.then(r=>{r.active.postMessage(location.pathname.endsWith('/map/')&&!location.search?'keep-map':'keep-map-new');if(!wiApp)r.active.postMessage('keep-fonts')}).catch(()=>{});
  sw.addEventListener('controllerchange',keep);sw.register('../sw.js').then(keep,()=>{})}
