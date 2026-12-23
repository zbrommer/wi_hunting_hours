// ---- LY6: Satellite and Hybrid (aerial photos; docs/layers.md, docs/land-map.md) ----
// USDA NAIP 2024 photos from our own /map/layers/ (the index's naip entry, read with Topo's by demSetup): 256 px WebP tiles,
// one statewide file for z5-14 (low), one per z9 square for z15-16 (chunks), another per square for z17 where the index
// lists it (LY5c, close), a z8-14 pack per county for Save. Satellite is
// the photos under the same land layers, property lines, owner labels and taps as Map; Hybrid adds thin see-through roads
// and the road, water and place names. Both sit over the base map's ground, which shows where there is no photo.
// Raster sources on top of each other: photo (z5-14), photo-hi (z15-16) and, when the index has close-up files, photo-close
// (z17), so close in the coarser photo is there at once, enlarged, and stays where the sharp one is missing or can't be
// read; past the last one MapLibre enlarges. A tile is in one file only, a chunk is opened
// only when a tile in it is in view, and no tile is read twice while it is among the last SATC_N (SATC: about 2 MB; a big
// window up close shows some 180 tiles of all three).
// Zoomed out, below PHZ[1], the photos fade into the normal map and below PHZ[0] none is drawn or asked for: from far off
// they show patches of haze and color between flights (LY5 statewide note), and the map is easier to find your way on.
// The zoom button then says "Zoom in for photos ..." (zoomHint), and Satellite keeps the roads and names until they are in.
// Night: every tile is multiplied by PH_RED on a canvas before MapLibre gets it, so a photo is never drawn bright: one that
// can't be recolored isn't drawn at all (the dark base map shows).
// SBARE: every photo of the view failed (the signal went): Satellite draws the base roads and names again, so the map isn't
// bare ground, until a view has a photo (satBare); the reason goes in the status line too.
// Counts, notes, fallback and start mark: Topo's (LY4 above), only for the photo source: a sharper tile that can't be read
// is a less sharp spot, not a hole. SMISS: some read failed, so when the signal comes back both sources ask again (satAgain).
const NPACKK=/^layers\/naip2024-[0-9a-f]{12}\/pack-(\d{3})-([0-9a-f]{12})\.pmtiles$/,NSET=/^naip2024-[0-9a-f]{12}$/,SATC_N=192,PH_RED='#6e1006',PHZ=[9,PZ];
// Property lines over the photos: from PHPL on, faint there and full from z14.5, or a city's lots cover the photo (LY6c). None is
// drawn below PHPL (LY6e): a condo's parcels are up to 174 shapes on top of each other, and however faint each line is, together
// they are a solid one. s: 1, or less for the black edge.
// lotDim: open MFL parcels' own lines are fainter here too (mflDim), but never under .2 where the others are over it, or
// two open tracts side by side read as one.
const PHPL=13,lotDim=o=>off.has('mfl')?o:['case',['==',['get','cls'],'mfl-open'],Math.max(o/5,Math.min(o,.2)),o];
const phOp=(s,f=lotDim)=>['interpolate',['linear'],['zoom'],PHPL,f(.25*s),14.5,f(s)],PH_EDGE=.55;
let SAT=null,SATFRESH=false,SATWHY='',SMISS=false,SREL=0,SBARE=false,SATFELL='';
// SATP: fips -> {pm, file, size} of its saved photo pack; SATR: the open streamed files; SATC: 'z/x/y' -> its bytes (a promise, .ok once read).
let SATP=new Map();const SATR=new Map(),SATC=new Map();
const satAvail=()=>!!SAT&&(RANGE&&SATFRESH||SATP.size>0);
const photoOn=()=>STYLES&&isPh(TOPO)&&satAvail();
// The index entry, or null when any part isn't as layers_s3.py writes it. A bad chunk or pack is left out on its own, and
// close-up files (close: {max: 17, chunk_z, chunks}) that aren't as expected are none: the rest shows as without them. max
// stays 16 beside them, because pages from before LY5c turn down an entry with more. An area
// other than 'all' covers only part of the state (satCov says so); 'test' is never shown.
function satOf(ix){const d=ix&&typeof ix==='object'&&ix.v===1?ix.naip:null;
  if(!d||typeof d!=='object'||d.stub!==false||typeof d.area!=='string'||!d.area||d.area==='test'||d.tile!==256||d.credit!=='Imagery: USDA NAIP 2024'||typeof d.set!=='string'||!NSET.test(d.set)
    ||![d.min,d.max,d.chunk_z,d.low&&d.low.max].every(Number.isInteger)||!(d.min>=0&&d.chunk_z<=d.low.max&&d.min<=d.low.max&&d.low.max<=d.max&&d.max<=16)
    ||!demRef(d.low,d.set,/^naip2024-[0-9a-f]{12}\/low-[0-9a-f]{12}\.pmtiles$/))return null;
  const packs={},pp=d.packs&&typeof d.packs==='object'?d.packs:{},c=d.close,sq=(o,cz,pre)=>{const out={};
    for(const [k,v] of Object.entries(o&&typeof o==='object'?o:{})){const m=/^(\d+)\/(\d+)\/(\d+)$/.exec(k);if(m&&+m[1]===cz&&demRef(v,d.set,/^naip2024-[0-9a-f]{12}\/(c|z17-)\d+-\d+-\d+-[0-9a-f]{12}\.pmtiles$/)&&v.file.includes(`/${pre}${m[1]}-${m[2]}-${m[3]}-`))out[k]=v.file}return out},
    cc=c&&typeof c==='object'&&d.max===16&&c.max===17&&Number.isInteger(c.chunk_z)&&c.chunk_z>=0&&c.chunk_z<=17?sq(c.chunks,c.chunk_z,'z17-'):{};
  for(const [k,v] of Object.entries(pp))if(/^\d{3}$/.test(k)&&demRef(v,d.set,/^naip2024-[0-9a-f]{12}\/pack-\d{3}-[0-9a-f]{12}\.pmtiles$/)&&v.file.includes('/pack-'+k+'-'))packs[k]={file:v.file,size:v.size,sha256:v.sha256};
  return {set:d.set,area:d.area,min:d.min,max:d.max,lo:d.low.max,low:d.low.file,cz:d.chunk_z,chunks:sq(d.chunks,d.chunk_z,'c'),close:Object.keys(cc).length?{z:17,cz:c.chunk_z,chunks:cc}:null,packs}}
const satRec=(k,rec)=>{const m=NPACKK.exec(k);return !!m&&!!rec&&typeof rec.version==='string'&&HEX64.test(rec.version)&&rec.version.startsWith(m[2])&&!!rec.blob&&rec.blob.size>0};
// From the index demSetup read (ix; fresh: just now, not the stored copy). Switched off ("off" lists naip, layers.yml
// naip-off) or replaced ("revoked"): the saved packs go on a fresh read, said as Topo's are. No photos in a fresh index: not
// offered, nothing removed. A saved county keeps an older set's pack until the new one is saved.
const SATLOST=new Set();
async function satSetup(sv,ix,fresh,why,listed=true){SAT=null;SATFRESH=false;SATP=new Map();SATR.clear();SATC.clear();SATWHY=why||'gone';
  try{const o=ix&&typeof ix==='object'&&ix.v===1?ix:{},list=x=>Array.isArray(x)?x:[],offd=list(o.off).includes('naip'),rev=new Set(list(o.revoked).filter(x=>typeof x==='string'&&NSET.test(x)));
    let sat=offd?null:satOf(o);if(sat&&rev.has(sat.set))sat=null;
    let keys=DB?(await tx(DB,'readonly',s=>s.getAllKeys())).filter(k=>NPACKK.test(k)):[];const del=async ks=>{const P=[];for(const k of ks)try{await tx(DB,'readwrite',s=>s.delete(k));P.push(NPACKK.exec(k)[1])}
      catch(e){console.warn('Photos: a saved pack not removed (not drawn):',e&&e.name)}keys=keys.filter(k=>!ks.includes(k));return P},msg=t=>{DEMMSG=[DEMMSG,t].filter(Boolean).join(' ')};
    if(fresh&&offd){const P=await del(keys);if(P.length)msg(goneMsg([],P,'switched off on this site'))}
    if(!sat)return;
    if(rev.size){const old=keys.filter(k=>rev.has(k.split('/')[1]));if(fresh){const n=new Set(await del(old)).size;if(n)msg(`Aerial photos were replaced on this site: removed their old saved files for ${n} ${n===1?'county':'counties'} from this device. Save them again from the menu.`)}
      else keys=keys.filter(k=>!old.includes(k))}
    const open=new Map();
    for(const f of sv){const p=sat.packs[f],mine=[];for(const k of keys)if(NPACKK.exec(k)[1]===f){const r=await tx(DB,'readonly',s=>s.get(k)).catch(e=>{if(!slowDb(e))throw e;SATLOST.add(f);return null});if(satRec(k,r))mine.push([k,r])}
      if(SATLOST.has(f))continue;
      const cur=p&&mine.find(([k,r])=>k==='layers/'+p.file&&r.version===p.sha256&&r.blob.size===p.size),b=cur||mine.sort((a,b)=>(b[1].fetched||0)-(a[1].fetched||0))[0];
      if(b)open.set(f,{pm:demOpen(b[0].slice(7),b[1].blob),file:b[0].slice(7),size:b[1].blob.size})}
    if(fresh&&listed){const keep=new Set([...open.values()].map(x=>'layers/'+x.file));await del(keys.filter(k=>!keep.has(k)&&!SATLOST.has(NPACKK.exec(k)[1])))}
    SAT=sat;SATFRESH=fresh;SATP=open;SATWHY=fresh?'':why}
  catch(e){console.warn('Photos: the layers index could not be used:',e&&e.name,e&&e.message);SAT=null;SATFRESH=false;SATP=new Map();SATWHY=slowDb(e)?'slow':'server'}}
// The notes (under the picker, and in the status line when the photos were picked but can't show), as Topo's.
const PH_GONE={gone:'Aerial photos aren’t on the site right now; showing Map. Try again later.',old:'Aerial photos need a signal: this device last checked them over 30 days ago. Showing Map.',
  offline:'You’re offline and no aerial photos are saved on this device; showing Map.',server:'Aerial photos couldn’t be checked right now; showing Map. Try again later.',
  slow:'This device was too slow to open what is saved for aerial photos; showing Map. Reload the page to try again.',
  norange:'This connection can’t stream aerial photos; showing Map. Save the county offline to use them here.'};
const PH_WHY={offline:'you’re offline and they aren’t saved on this device',norange:'this connection can’t stream them; save the county offline to keep them',pack:'the photos saved on this device couldn’t be read; reload the page to try again',server:'the photos couldn’t be read right now; try again later'};
const satLive=()=>SATWHY==='offline'&&!demOff()?'server':SATWHY;
const satNote=()=>!satAvail()?PH_GONE[SATLOST.size?'slow':SAT&&SATFRESH?'norange':satLive()]||PH_GONE.server:SATFRESH?'':satLive()==='offline'?'You’re offline: aerial photos show only for counties saved on this device.'
  :'The list of aerial photos couldn’t be read right now: they show only for counties saved on this device.';
const satFail=(k,was)=>`${STN[was]} didn’t load${k==='offline'?': you’re offline and this area’s photos aren’t saved on this device. Showing Map.':k==='pack'?': the copy saved on this device couldn’t be read. Showing Map. Reload the page to try again.':k==='norange'?' on this connection. Showing Map. Save the county offline to use its photos here.':', so you’re seeing Map. Try again later.'}`;
const satCov=()=>(SAT.area==='all'?'Wisconsin only.':(demAvail()?'Topo covers Wisconsin only. ':'')+'Aerial photos cover only part of Wisconsin so far.')
  +' Photos from August 19 to October 10, 2024.';
// n: night (the recolored tile is another tile to MapLibre); r: asked again after the signal came back.
const satUrl=id=>`wi://${id}/{z}/{x}/{y}?g=${DEMGEN}&n=${night()?1:0}&r=${SREL}`;
const satStream=()=>RANGE&&SATFRESH;
const satSrc=()=>{const S=(id,a,b)=>({type:'raster',tiles:[satUrl(id)],tileSize:256,minzoom:a,maxzoom:b,...(BOUNDS?{bounds:BOUNDS}:{})});
  return {photo:S('photo',satStream()?SAT.min:Math.max(SAT.min,8),SAT.lo),...(satStream()&&SAT.max>SAT.lo?{'photo-hi':S('photo-hi',SAT.lo+1,SAT.max)}:{}),
    ...(satStream()&&SAT.close?{'photo-close':S('photo-close',SAT.close.z,SAT.close.z)}:{})}};
// LY6c: Topo's property lines come second to the terrain (owner, Dec 22: too bold over the topo features): about as thin as
// the light contours, see-through, and slate blue (lot in COLORS) so they never read as a brown contour or a white road.
// They get stronger with zoom, so a town's small lots stay a light pattern until its lots are big enough to use.
// Only paint changes: what a tap answers comes from the hit layers, and the tapped property's own outline stays as strong.
const tpOp=(f=lotDim)=>['interpolate',['linear'],['zoom'],PZ,f(.2),13,f(.5),14.5,f(.65),16,f(.8)];
function topoLots(st){const zi=(...a)=>['interpolate',['linear'],['zoom'],...a],w=zi(PZ,.4,13,.7,16,1.2),
    P={'parcel-line':{'line-opacity':parcelOp(),'line-width':w},'own-line':{'line-opacity':tpOp(x=>x),'line-width':w},
      'parcel-tax-line':{'line-opacity':zi(TAXZ,0,16,.3),'line-width':zi(TAXZ,.4,17,.8)}};
  return {...st,layers:st.layers.map(l=>P[l.id]?{...l,paint:{...l.paint,...P[l.id]}}:l)}}
// The style of Map, turned into Satellite or Hybrid: the photos over the base map's ground; the base roads and names go
// (Satellite) or are drawn thin and see-through (Hybrid: a road line can be 5-15 m off the photo's road); stronger land
// fills; a black edge under every line (the tapped block's outline has its own light one). Colors come from pal(). Everything else (hit layers, owner labels, switches,
// highlights, spots) is style()'s own, untouched.
const PH_BASE=['roads-case','roads-minor','roads-path','roads','boundaries','road-label','river-label','river-side','water-label','places'];
const PH_CASED=['roads-minor','roads-path','parcel-line','own-line','county-line','area-line','zone-line','dmu-line'];
function satStyle(st,C){if(!photoOn())return topoOn()?topoLots(st):st;const hy=TOPO==='hybrid'||SBARE,n=night(),zi=(...a)=>['interpolate',['linear'],['zoom'],...a],
    wide=(w,d)=>Array.isArray(w)?w.map((v,i)=>i>3&&i%2===0?v+d:v):w+d,
    road={'roads-case':{'line-opacity':n?.6:.35,'line-width':zi(9,1.8,15,4.2,17,5.5)},roads:{'line-opacity':.75,'line-width':zi(9,.8,15,2.6,17,3.4)},
      'roads-minor':{'line-opacity':.7,'line-width':zi(11,.6,15,1.9,17,2.6)},'roads-path':{'line-opacity':.65,'line-width':1}};
  const pic=(id)=>({id,type:'raster',source:id,minzoom:PHZ[0],paint:{'raster-fade-duration':150,'raster-opacity':zi(PHZ[0],0,PHZ[1],1)}}),gone=o=>zi(PHZ[0],o,PHZ[1],0);
  const out=[],pics=satSrc();for(const l of st.layers){const far=!hy&&PH_BASE.includes(l.id);if(l.id==='boundaries'||far&&(l.minzoom||0)>=PHZ[1])continue;
    if(l.id==='dnr-fill')out.push(...Object.keys(pics).map(pic));
    const p={...l.paint,...road[l.id]};
    // Where the photos stop on the Great Lakes, the map's water is near the photo's, so the edge isn't glaring.
    if(l.id==='water')p['fill-color']=zi(PHZ[0],C.water,PHZ[1],n?'#120200':'#2b6a80');
    if(l.type==='fill'&&/-fill/.test(l.id)&&l.id!=='closed-fill')p['fill-opacity']=n?.12:.22;
    const lots=l.id==='parcel-line'||l.id==='own-line',lo=s=>l.id==='own-line'?phOp(s,x=>x):phOp(s),from=lots?{minzoom:PHPL}:{};
    if(lots){p['line-opacity']=lo(1);p['line-width']=zi(PHPL,.8,16,2)}
    if(l.id==='closed-fill'&&!n)p['fill-pattern']='hatch-photo';
    if(far){const k=l.type==='symbol'?'text-opacity':'line-opacity';p[k]=gone(p[k]===undefined?1:p[k]);out.push({...l,maxzoom:PHZ[1],paint:p});continue}
    if(PH_CASED.includes(l.id)){const lay={...l.layout};
      out.push({...l,...from,id:l.id+'-case',layout:lay,paint:{'line-color':'#000000','line-opacity':lots?lo(PH_EDGE):/^roads-/.test(l.id)?.3:.55,
        'line-width':lots?zi(PHPL,1.8,16,4.2):wide(p['line-width'],/^roads-/.test(l.id)?1.2:2.4)}})}
    out.push({...l,...from,paint:p})}
  return {...st,sources:{...st.sources,...pics},layers:out}}
// One file of the set, kept open; dropped after a failed read (as OFF1c), so the next read opens it again.
async function satRead(f,z,x,y,sig){let pm=SATR.get(f);if(!pm)SATR.set(f,pm=new pmtiles.PMTiles(LYR+f));let r;
  try{await inTime(pm);r=await pm.getZxy(z,x,y,sig)}catch(e){if(!(e&&e.name==='AbortError')&&SATR.get(f)===pm)SATR.delete(f);if(sig&&sig.aborted)throw e;throw demErr(demOff()?'offline':'server')}
  if(r&&r.data)return r.data;throw demErr('absent')}
async function satTile(z,x,y,sig){if(!SAT||!MAN)throw demErr('server');let lost=z>=8&&lostAt(SATLOST,z,x,y);
  if(z>SAT.lo){const q=z>SAT.max?SAT.close:SAT,n=q?z-q.cz:0,f=q&&q.chunks[q.cz+'/'+(x>>n)+'/'+(y>>n)];if(!f)throw demErr('absent');if(satStream())return satRead(f,z,x,y,sig);throw demErr(demOff()?'offline':'norange')}
  if(z>=8){const bb=tileBox(z,x,y);for(const [f,o] of SATP){const c=MAN.counties.find(q=>q.fips===f);if(!c||!c.bbox||!meets(c.bbox,bb))continue;
    try{const r=await o.pm.getZxy(z,x,y,sig);if(r&&r.data)return r.data}catch(e){demReopen(o,e);if(sig&&sig.aborted)throw e;lost=true;console.warn('Photos: saved pack read failed:',e&&e.name)}}}
  if(satStream())try{return await satRead(SAT.low,z,x,y,sig)}catch(e){throw lost&&e&&e.k==='offline'?demErr('pack'):e}
  throw demErr(lost?'pack':demOff()?'offline':RANGE&&SATWHY?'server':'norange')}
function satKeep(k,p){SATC.delete(k);SATC.set(k,p);p.then(()=>{p.ok=true},()=>{if(SATC.get(k)===p)SATC.delete(k)});while(SATC.size>SATC_N)SATC.delete(SATC.keys().next().value);return p}
// The picture MapLibre draws. Night: the photo times PH_RED (its own light, red only, never brighter than PH_RED), clear
// where the photo is clear. A throw here is a tile that isn't drawn.
let SATCV=null;
async function satImg(d,n){const im=await createImageBitmap(new Blob([d]));if(!n)return im;const c=SATCV||(SATCV=document.createElement('canvas'));c.width=im.width;c.height=im.height;
  const x=c.getContext('2d');x.drawImage(im,0,0);x.globalCompositeOperation='multiply';x.fillStyle=PH_RED;x.fillRect(0,0,c.width,c.height);
  x.globalCompositeOperation='destination-in';x.drawImage(im,0,0);if(im.close)im.close();return createImageBitmap(c)}
// A photo tile for MapLibre. No photo there: an empty (clear) tile, so what is under it shows. Counted like Topo's
// (demFetch), the photo source only. A tile kept in SATC counts as good: with one in view the photos stay and the note says what's missing.
async function satFetch(p,ac){const m=/^wi:\/\/photo(-hi|-close)?\/(\d+)\/(\d+)\/(\d+)\?g=(\d+)&n=([01])&/.exec(p.url),v=VE,sig=ac&&ac.signal,
    mine=()=>!!m&&!m[1]&&+m[5]===DEMGEN,view=()=>mine()&&v===VE;let res='';
  if(mine()){APEND++;VPEND++;VN++}
  try{if(!m||!styleOn())throw demErr('server');if(sig&&sig.aborted)throw demErr('aborted');
    const k=m[2]+'/'+m[3]+'/'+m[4],h=SATC.get(k),d=await satKeep(k,h&&h.ok?h:satTile(+m[2],+m[3],+m[4],sig));
    let img;try{img=await satImg(d,m[6]==='1')}catch(e){SATC.delete(k);console.warn('Photos: a tile that can’t be drawn:',e&&e.name);throw e}
    res='good';return {data:img}}
  catch(e){if(sig&&sig.aborted)throw e;const k=e&&e.k||'server';if(k==='absent')return {data:new Uint8Array(0)};
    res=k;SMISS=true;if(m&&m[1]&&k!=='server')return {data:new Uint8Array(0)};throw e}
  finally{if(mine()){APEND--;if(res==='good')AGOOD++;else if(res){ABAD++;AK=res}
    if(view()){VPEND--;if(res==='good')VGOOD++;else if(res){VBAD++;VK=res}}
    if(!APEND&&ABAD&&!AGOOD)demFail(AK);else if(view()&&!VPEND){const t=VBAD?`Aerial photos aren’t available for ${VGOOD?'part of ':''}this view: ${PH_WHY[VK]||PH_WHY.server}.`:'';
      if(t?DEMNOTE!==t:DEMNK==='view')demNote(t);satBare(VBAD>0&&!VGOOD,t)}}}}
function satBare(on,t){if(on&&!DEMSAID&&!SAVING){const b=$('mstat').textContent;say(b?b+' '+t:t);DEMSAID=$('mstat').textContent;DEMSB=b}
  if(on!==SBARE&&(on||VGOOD)){SBARE=on;demRestyle()}}
// The signal is back: tiles that failed are asked again (the good ones come from SATC). Only while the photos stream. A restyle
// (new addresses, so new sources), never setTiles: that reloads failed tiles as 'expired', which MapLibre 5.24 draws without
// a picture and throws on every frame, and the land layers above are gone until all are in. SATFELL: the photo style that
// fell back to Map in this open (demFail); it comes back with the signal, unless the hunter picked a style since.
function satAgain(){if(!satStream()||!map||!map.style)return;const t=SATFELL;SATFELL='';
  if(t&&TOPO==='map'){TOPO=t;SBARE=false;DEMGEN++;AGOOD=ABAD=APEND=0;AK='';topoMark(true)}else if(!SMISS||!photoOn())return;
  SMISS=false;SREL++;demMove();demNote('');drawStyles();demRestyle()}
// Save, sizes and Remove, as Topo's packs.
const satNeed=c=>STYLES&&SAT&&SATFRESH&&c&&!SATLOST.has(c.fips)&&SAT.packs[c.fips]&&(!SATP.has(c.fips)||SATP.get(c.fips).file!==SAT.packs[c.fips].file)?SAT.packs[c.fips]:null;
const satHave=c=>SATP.has(c.fips)?SATP.get(c.fips).size:0;
async function satSave(c,p,onp){if(!DB)throw new Error('nodb');const key='layers/'+p.file;
  const blob=await getFile(null,key,{bytes:p.size,sha256:p.sha256},onp,LYR+p.file,SAVE_STALL);
  await tx(DB,'readwrite',s=>s.put({file:key,version:p.sha256,blob,fetched:Date.now()}),'files',true);
  const back=await tx(DB,'readonly',s=>s.get(key));if(!back||back.version!==p.sha256||!back.blob||back.blob.size!==p.size)throw new Error('readback');
  const on=photoOn(),old=SATP.get(c.fips);SATP.set(c.fips,{pm:demOpen(p.file,back.blob),file:p.file,size:p.size});
  if(old&&old.file!==p.file)await tx(DB,'readwrite',s=>s.delete('layers/'+old.file)).catch(e=>console.warn('Photos: old pack not removed:',e&&e.name));
  if(STYLES&&map&&!on&&photoOn()){DEMGEN++;AGOOD=ABAD=APEND=0;AK='';demMove();demNote('');topoMark(true);drawStyles();demRestyle()}else drawStyles()}
// The last pack gone and no streaming: back to Map, and satNote says why under the picker (the choice stays, as Topo's does).
async function satDrop(f,hung){const on=photoOn();SATP.delete(f);SATLOST.delete(f);SATC.clear();if(STYLES){const off=on&&!photoOn();if(off){DEMGEN++;APEND=0;topoMark(false);demNote('')}drawStyles();if(off)demRestyle()}if(!DB||hung)return !!hung;
  for(const k of await tx(DB,'readonly',s=>s.getAllKeys()).catch(e=>{console.warn('Photos: packs not listed for removal (the next fresh open removes them):',e&&e.name);return []})){const m=NPACKK.exec(k);if(m&&m[1]===f&&!hung)await tx(DB,'readwrite',s=>s.delete(k)).catch(e=>{hung=slowDb(e);console.warn('Photos: pack not removed:',e&&e.name)})}return !!hung}

