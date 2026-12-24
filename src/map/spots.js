// ---- FT1: My spots (field tools, PR 1; docs/land-map.md "Page: My spots") ----
// A spot the hunter marks (a kind, an optional name, a place) lives in its own IndexedDB, wiMarks, apart from wiMap: the
// start-up sweep, the names kill switch, Remove (saved maps) and ?styles=0 all work on wiMap only and never touch it.
// Nothing here sends, counts or logs a spot: no fetch, no countEv; a log line holds an error's name only. A typed name is
// drawn with textContent or as canvas pixels, never as HTML, never as map text (a text layer would ask our host for the
// glyph range of an unusual letter), never in a link (Send puts it in the message's text only: send.js). check.py check_ft1.
// marksDb v1 also makes the store walks (empty until Record a walk ships), so that card needs no version change and an
// older cached copy of this page can still open the database.
const MK_MAX=500,MK_NAME=24,MK_WAIT=6e3,MK_FRESH=1e4,MK_WEAK=30,MK_ROUGH=110,FIX_MAX=6e5,YD=1.0936133;
const MKK={stand:'Stand',truck:'Truck',camera:'Camera',camp:'Camp',other:'Other'};
const MKP={stand:'M5 8h14M8 8V4.5h8V8M9 8v13M15 8v13M9 12h6M9 16.5h6',
  truck:'M8.7 17h6.2M4.7 17H3V8.5h9.5V17M12.5 11h4.2l3.8 3.2V17h-1.6M4.7 17a2 2 0 1 0 4 0a2 2 0 1 0-4 0M14.9 17a2 2 0 1 0 4 0a2 2 0 1 0-4 0',
  camera:'M7 3.5h10v15H7zM9.8 8.4a2.2 2.2 0 1 0 4.4 0a2.2 2.2 0 1 0-4.4 0M10 14h4M10 18.5V21M14 18.5V21',
  camp:'M12 4.5 3 19.5h18zM12 11.5l-4 8M12 11.5l4 8',other:'M6 21V3.5M6 4.5h12l-3 4 3 4H6'};
const mkSvg=d=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
const plate=k=>`<span class="plate" aria-hidden="true">${mkSvg(MKP[k])}</span>`;
const kindsHtml=on=>Object.keys(MKK).map(k=>`<button type="button" data-kind="${k}"${on===undefined?'':` aria-pressed="${k===on}"`}>${MKK[k]}</button>`).join('');
// MARKS: the spots on this phone (kept: false = the phone didn't store it, so it lasts only while the page is open).
// MKREAD: '' not read yet, 'ok', or 'err' (the list then says so, never "No spots yet"). MKBAD: stored rows this page can't read.
// MKV: bumped by every change made here, so a read that overlapped one is done again. MKSEL: the id of the selected spot.
let MARKS=[],MKREAD='',MKBAD=0,MKV=0,MKSEL='',MKDB=null,MKBUSY=false,MKASKED=false;
const markBy=id=>MARKS.find(m=>m.id===id)||null;
// Added, or put in the place of the same spot (a read may have brought it in between the write and its read-back).
const markIn=m=>{const i=MARKS.findIndex(x=>x.id===m.id);if(i>=0)MARKS[i]=m;else MARKS.push(m)};
// A name as typed, made safe to store: one line, no control or direction-changing characters, at most 24 letters.
const markName=v=>[...String(v==null?'':v).replace(/[\u0000-\u001f\u007f-\u009f\u200b\u200e\u200f\u2028-\u202e\u2060-\u2069\ufeff]/g,' ').replace(/\s+/g,' ').trim()].slice(0,MK_NAME).join('').trim();
// The one shape a spot is stored in: these fields and no others (check.py pins the list), each checked; null = not a spot.
// gps: true unless it is exactly false, so a damaged record is never looked up by itself. ring: its distance ring in yards (FT4), or null.
function markRec(o){const n5=v=>Math.round(v*1e5)/1e5,ok=o&&typeof o.id==='string'&&/^[a-z0-9-]{6,40}$/i.test(o.id)&&Object.prototype.hasOwnProperty.call(MKK,o.kind)
    &&Number.isFinite(o.lat)&&Number.isFinite(o.lon)&&Math.abs(o.lat)<=90&&Math.abs(o.lon)<=180;
  return ok?{id:o.id,kind:o.kind,label:markName(o.label)||MKK[o.kind],lat:n5(o.lat),lon:n5(o.lon),t:Number.isFinite(o.t)?o.t:0,gps:o.gps!==false,acc:Number.isFinite(o.acc)&&o.acc>=0?Math.round(o.acc):null,ring:Number.isInteger(o.ring)&&o.ring>=25&&o.ring<=1000&&o.ring%25===0?o.ring:null}:null}
const markId=()=>Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,10)+'0';
const mkErr=n=>Object.assign(new Error(n),{name:n});
const mkTimed=p=>{let to;return Promise.race([p,new Promise((_,no)=>{to=setTimeout(()=>no(mkErr('timeout')),MK_WAIT)})]).finally(()=>clearTimeout(to))};
const marksDb=v=>new Promise((ok,no)=>{const r=v?indexedDB.open('wiMarks',v):indexedDB.open('wiMarks');
  r.onupgradeneeded=()=>{const d=r.result;for(const s of ['spots','walks'])if(!d.objectStoreNames.contains(s))d.createObjectStore(s,{keyPath:'id'})};
  r.onblocked=()=>no(mkErr('blocked'));r.onsuccess=()=>{const d=r.result;d.onversionchange=()=>{d.close();if(MKDB===d)MKDB=null};d.onclose=()=>{if(MKDB===d)MKDB=null};ok(d)};
  // A newer version of this page made the database newer: open it as it is.
  r.onerror=()=>{if(v&&r.error&&r.error.name==='VersionError')marksDb(0).then(ok,no);else no(r.error||mkErr('idb'))}});
// One transaction on the spots store: fn(store, out) sets out.v (the answer) or out.e (and aborts). It answers only once the
// transaction is complete. A lost connection (iPhone Safari drops it in the background) is opened again once.
async function marksTx(mode,fn){for(let i=0;;i++)try{
    if(!MKDB)MKDB=await mkTimed(marksDb(1));const db=MKDB;
    return await mkTimed(new Promise((ok,no)=>{const out={},t=db.transaction('spots',mode,{durability:'strict'}),s=t.objectStore('spots');
      t.oncomplete=()=>ok(out.v);t.onabort=()=>no(out.e||t.error||mkErr('abort'));t.onerror=e=>{if(!out.e)out.e=e&&e.target&&e.target.error||t.error};fn(s,out,t)}))}
  catch(e){const d=MKDB;MKDB=null;try{if(d)d.close()}catch(x){}
    if(i||/^(QuotaExceededError|limit|gone)$/.test(e&&e.name||''))throw e||mkErr('idb')}}
// The only write of a spot. A new one counts against MK_MAX (never an old one dropped to make room); a change (edit) needs
// the spot to be there still (another tab may have removed it). Then it is read back: anything else than the same record
// is a failed write.
async function markPut(m,edit){const rec=markRec(m);if(!rec)throw mkErr('shape');
  await marksTx('readwrite',(s,out,t)=>{const g=s.get(rec.id),stop=e=>{out.e=e;t.abort()},put=()=>{try{s.put(rec)}catch(e){stop(e)}};g.onsuccess=()=>{if(g.result){put();return}if(edit){stop(mkErr('gone'));return}
    const c=s.count();c.onsuccess=()=>{if(c.result>=MK_MAX)stop(mkErr('limit'));else put()}}});
  const back=await marksTx('readonly',(s,out)=>{const g=s.get(rec.id);g.onsuccess=()=>{out.v=g.result}});
  if(JSON.stringify(markRec(back))!==JSON.stringify(rec))throw mkErr('readback');return rec}
// Asked once, at the first spot kept: the phone then deletes the spots less readily.
function markPersist(){if(!MKASKED){MKASKED=true;try{if(navigator.storage&&navigator.storage.persist)navigator.storage.persist().catch(()=>{})}catch(e){}}}
async function markDel(id){await marksTx('readwrite',s=>{s.delete(id)});
  if(await marksTx('readonly',(s,out)=>{const g=s.getKey?s.getKey(id):s.get(id);g.onsuccess=()=>{out.v=g.result!==undefined}}))throw mkErr('readback')}
// Every stored row, damaged ones included (null or whatever is there): when the phone can't hand them over together, one by
// one. A damaged row never hides the others: it is counted (MKBAD, said in the list), never shown and never deleted. A row
// that can't be handed over keeps the copy already on the map, if any; when none can be, the read failed (tried again, then
// MKREAD 'err'), so a moment's trouble never empties the list.
const markSafe=o=>{try{return markRec(o)}catch(e){return null}};
function markRows(s,out,t){const skip=e=>{e.preventDefault();e.stopPropagation()},g=s.getAll();g.onsuccess=()=>{out.v=g.result};
  g.onerror=e=>{skip(e);const k=s.getAllKeys(),no=()=>{out.e=g.error||mkErr('idb');t.abort()};k.onsuccess=()=>{const n=k.result.length;let left=n,got=0;if(!n){no();return}
    const end=()=>{if(!--left&&!got)no()};out.v=k.result.map(id=>markBy(id));k.result.forEach((id,i)=>{const q=s.get(id);q.onsuccess=()=>{got++;out.v[i]=q.result;end()};q.onerror=x=>{skip(x);end()}})}}}
// The answer: true when they were read.
async function marksLoad(){let ok=false;for(let i=0;i<4;i++){const v=MKV;let rows;
    try{rows=await marksTx('readonly',markRows)}
    catch(e){console.warn('My spots: not read:',e&&e.name);if(MKREAD!=='ok')MKREAD='err';break}
    if(v!==MKV)continue;const good=rows.map(markSafe).filter(Boolean);MKBAD=rows.length-good.length;if(MKBAD)console.warn('My spots: stored spots that can’t be read:',MKBAD);
    MARKS=good.concat(MARKS.filter(m=>m.kept===false&&!good.some(g=>g.id===m.id)));MKREAD='ok';ok=true;break}
  if(MKSEL&&!markBy(MKSEL)&&!$('spot').hidden)clearSpot();marksDraw();marksList();return ok}
const mkHere=()=>location.protocol==='capacitor:'?'this phone':wiApp?'this app':'this browser';
const markWhy=e=>/quota/i.test(e&&e.name||'')?'there isn’t enough room on this phone':`${mkHere()} won’t keep it`;

// ---- the markers: pictures drawn on a canvas (plates, and names as pixels), one source, two symbol layers ----
const MKN=new Map();   // a name -> its picture's number: the picture's id never holds the name
const nameNo=t=>{if(!MKN.has(t))MKN.set(t,MKN.size+1);return MKN.get(t)};
const marksGeo=()=>({type:'FeatureCollection',features:MARKS.map((m,i)=>{const nt=night()?'n':'d',s=m.id===MKSEL?1:0;
  return {type:'Feature',properties:{i:`mk-${m.kind}-${nt}${s?'-s':''}`,n:`mkn-${nameNo(m.label)}-${nt}`,k:s?-1:i},geometry:{type:'Point',coordinates:[m.lon,m.lat]}}})});
const markSrc=()=>({spots:{type:'geojson',data:marksGeo()}});
// Names from z12, dropped where they would cover something; plates always.
const markLayers=()=>[{id:'spot-name',type:'symbol',source:'spots',minzoom:12,layout:{'icon-image':['get','n'],'icon-anchor':'top','icon-offset':[0,3],'icon-padding':0,'symbol-sort-key':['get','k']}},
  {id:'spot-pt',type:'symbol',source:'spots',layout:{'icon-image':['get','i'],'icon-anchor':'bottom','icon-allow-overlap':true,'icon-padding':0,'symbol-sort-key':['*',-1,['get','k']]}}];
function marksDraw(){const s=map&&map.style&&map.getSource&&map.getSource('spots');if(s&&s.setData)s.setData(marksGeo());meaDraw()}
const mkCanvas=(w,h)=>{const r=Math.max(2,Math.min(4,Math.ceil(window.devicePixelRatio||1))),c=document.createElement('canvas');c.width=Math.ceil(w*r);c.height=Math.ceil(h*r);const x=c.getContext('2d');x.scale(r,r);return [x,()=>[x.getImageData(0,0,c.width,c.height),{pixelRatio:r}]]};
// Day: white on dark green. Night: pale red on black, so no green or blue light. Selected: a 4 px blaze edge.
function plateImg(k,n,sel){const [x,out]=mkCanvas(46,52),e=sel?4:1.5,b=5,w=36,ink=n?'#e8553f':'#ffffff',edge=sel?(n?'#d8402f':'#ff5f00'):ink;x.lineJoin='round';x.lineCap='round';
  const shape=()=>{const R=8,l=b,t=b,r=b+w,o=b+w;x.beginPath();x.moveTo(l+R,t);x.arcTo(r,t,r,o,R);x.arcTo(r,o,l,o,R);x.lineTo(29,o);x.lineTo(23,51);x.lineTo(17,o);x.arcTo(l,o,l,t,R);x.arcTo(l,t,r,t,R);x.closePath()};
  shape();x.strokeStyle=edge;x.lineWidth=e*2;x.save();x.beginPath();x.rect(0,0,46,52);x.clip();shape();x.stroke();x.restore();shape();x.fillStyle=n?'#000000':'#13201b';x.fill();
  x.translate(b+5,b+5);x.scale(26/24,26/24);x.strokeStyle=ink;x.lineWidth=2;x.stroke(new Path2D(MKP[k]));return out()}
function nameImg(t,n){const f='700 14px system-ui,-apple-system,"Segoe UI",Roboto,sans-serif',[m]=mkCanvas(1,1);m.font=f;const w=Math.min(260,Math.ceil(m.measureText(t).width)+8),[x,out]=mkCanvas(w,22);
  x.font=f;x.textBaseline='middle';x.textAlign='center';x.lineJoin='round';x.strokeStyle=n?'#000000':'#f4f2ec';x.lineWidth=4;x.strokeText(t,w/2,11);x.fillStyle=n?'#e8553f':'#18211d';x.fillText(t,w/2,11);return out()}
function markImage(e){let m=/^mk-([a-z]+)-(d|n)(-s)?$/.exec(e.id),im=null;
  if(m&&MKP[m[1]])im=plateImg(m[1],m[2]==='n',!!m[3]);else if((m=/^mkn-(\d+)-(d|n)$/.exec(e.id))){const t=[...MKN].find(x=>x[1]===+m[1]);if(t)im=nameImg(t[0],m[2]==='n')}
  if(im&&map&&!map.hasImage(e.id))map.addImage(e.id,im[0],im[1])}
// The spots whose marker is at a tapped pixel (48 px across, the pointer included), the nearest plate first.
function markHits(p){return MARKS.map(m=>{const q=map.project([m.lon,m.lat]),dx=q.x-p.x,dy=q.y-24-p.y;return [m,Math.hypot(dx,dy),Math.abs(dx)<=24&&dy>=-30&&dy<=24]}).filter(x=>x[2]).sort((a,b)=>a[1]-b[1]).map(x=>x[0].id)}
// What a tap opens (FT2): a spot's id, 'me' (the live dot) or '' (the land). A marker comes before the dot, the dot before
// the land; a second tap in the same place takes the next one, so neither ever blocks the parcel under it.
function tapNext(p){const h=markHits(p);if(meAt(p))h.push('me');h.push('');if(h.length===1||$('spot').hidden||!lastShow)return h[0];
  const w=lastShow[2],q=map.project([lastShow[1],lastShow[0]]),cur=MKSEL||(Math.hypot(q.x-p.x,q.y-p.y)>24?null:w==='your location'?'me':w===''?'':null);
  return h[(h.indexOf(cur)+1)%h.length]}
// A tap on the map. While a spot is being placed the tapped point goes under the cross-hair.
// MKAIM: that point while the map is still gliding to it, so a kind (or Put it here) tapped meanwhile uses it and not a
// place part of the way there (aimAt).
let MKAIM=null;
const aimAt=()=>MKAIM||map.getCenter();
function aimTo(a){map.easeTo({center:a},{lm1:true});MKAIM=map.isMoving()?a:null;if(MKAIM)map.once('moveend',()=>{if(MKAIM===a)MKAIM=null})}
function mapTap(e){if(BAR==='measure'){meaTap(e);return}if(BAR==='cross'||BAR==='move'){aimTo(e.lngLat);return}
  const h=tapNext(e.point),m=markBy(h);if(m)markShow(m);else if(h==='me')meShow();else show(e.lngLat.lat,e.lngLat.lng,'')}

// ---- a saved spot in the tap sheet ----
// show() asks with every spot it draws: the saved spot it is (selected on the map), or null (and nothing is selected). Opening
// any place but "You are here" ends following (FT2); a spot a link brought (SENT_ID, FT3) has its panel, not a marker or a selection; clearSpot() asks with null, which ends nothing.
// same: the open card drawn again ("Zoom in here", "Try again"): the spot just saved from it stays saved there, with its Undo.
function markOpen(why,acc,same){const kp=same&&!/^saved/.test(why)?markBy(SVID):null;SVID=kp?kp.id:'';if(why!==null&&why!=='your location')folEnd(true);meMark();const s=why==='saved spot'||why==='saved GPS spot',l=s&&acc===SENT_ID?sentMark():null,m=l||(s?markBy(acc):null),o=kp||(l?null:m),id=o?o.id:'';pinAt=o?{lng:o.lon,lat:o.lat}:null;
  document.documentElement.classList.toggle('mk-open',!!id);if(id!==MKSEL){MKSEL=id;marksDraw()}return m}
// A camera move of ours to a spot is never counted, nor is its county later on (as for "your location").
function markGo(lat,lon,far,gps){const n=countyAt(lat,lon),c=n&&MAN&&MAN.counties.find(x=>x.name===n);if(c)CSEEN.add(c.fips);
  if(!map)return;const q=map.project([lon,lat]),b=map.getContainer();if(far||q.x<0||q.y<0||q.x>b.clientWidth||q.y>b.clientHeight){if(map.isMoving())map.stop();VGPS=!!gps;map.jumpTo({center:[lon,lat],zoom:Math.max(map.getZoom(),far===2?14:13)},{lm1:true})}}
// The place panPin eases into view is the phone's: "You are here", or a spot marked from GPS (its sheet, or just marked).
const pinGps=()=>$('spot').hidden?!!(markBy(MKSEL)||{}).gps:!!lastShow&&(lastShow[2]==='your location'||lastShow[2]==='saved GPS spot'||lastShow[2]===TYPED);
// Opened from its marker or the list. Marked from the phone's location: held (gpsHold) before the map moves, so the label
// tile it is in is not asked for by that move either.
function markShow(m,go){folEnd(true);if(BAR)barHide();if(checking)setChecking(false);if(m.gps)gpsHold(m.lon,m.lat,m.acc);markGo(m.lat,m.lon,go?2:0,m.gps);show(m.lat,m.lon,m.gps?'saved GPS spot':'saved spot',m.id)}
// "0.63 mi N" from the last position (at most 10 minutes old, and a real one: 110 yd or better), or ''.
const fixOk=()=>!!FIX&&Date.now()-FIX.t<FIX_MAX&&FIX.acc*YD<=MK_ROUGH;
const ydOf=m=>cwdKm(FIX.lat,FIX.lng,m.lat,m.lon)*1000*YD;
const distTxt=yd=>yd<5?'under 5 yd':yd<880?`${Math.round(yd/5)*5} yd`:`${(yd/1760).toFixed(yd<17600?2:1)} mi`;
const markDist=(m,long)=>{if(!fixOk())return '';const yd=ydOf(m);return distTxt(yd)+(yd<5?'':' '+cwdDir(FIX.lat,FIX.lng,m.lat,m.lon,!long))};
function markPanel(m,town,ll,zn){const d=markDist(m);spotHead('',`${d||town}${zn?` · Zone ${zn}`:''}<span class="ll"><br>${ll}</span>`);
  $('sph').querySelector('h2').textContent=m.label;$('sph').insertAdjacentHTML('afterbegin',plate(m.kind));const s=$('mksr');if(s)s.textContent=m.label;
  {const g=$('panel').querySelector('.go1'),b=m.sent?'<button type="button" class="btn go" data-snd="save">'+mkSvg(ICN.spot)+'Save spot</button>':'<button type="button" class="btn go" data-mk="go">'+mkSvg(GOP)+'Go</button>';if(g)g.insertAdjacentHTML('afterbegin',b);else $('mkbox').insertAdjacentHTML('afterend','<div class="go1">'+b+'</div>')}
  $('mkbox').innerHTML=(m.sent?'':(m.kept===false?'<p class="mkbad"><b>Not saved.</b> '+mkStay(m)+' <button type="button" class="qbtn" data-mk="again">Try again</button></p>':'')+
    '<div class="mkacts"><button type="button" class="btn" data-mk="name">Rename</button><button type="button" class="btn" data-mk="move">Move</button><button type="button" class="btn" data-mk="kind">Change kind</button><button type="button" class="btn" data-mk="del">Remove</button></div>'+ringHtml)+
    `<p class="mkll" id="mkll">${m.lat.toFixed(5)}, ${m.lon.toFixed(5)}</p><button type="button" class="btn" data-mk="copy">Copy numbers</button>`;if(!m.sent)ringSync(m)}
$('panel').addEventListener('click',e=>{const go=e.target.closest('a[data-hrs]'),b=e.target.closest('[data-mk]'),m=markBy(MKSEL);
  if(go){go.href=go.getAttribute('href').replace(/([?&]type=)\w+/,(x,q)=>q+kindNow());hoursName(m);return}
  if(e.target.closest('#savespot')){spotSave();return}
  if(b&&b.dataset.mk==='copy'){markCopy(b);return}if(!b||!m)return;const k=b.dataset.mk;
  if(k==='go')goStart(m);else if(k==='name')nameSheet(m,b);else if(k==='kind')markSheet('kind',b,m);else if(k==='move')markMove(m);else if(k==='del')markRemove(m);else if(k==='again')markAgain(m)});
async function markCopy(b){let ok=false;try{await navigator.clipboard.writeText($('mkll').textContent);ok=true}catch(e){
    try{const r=document.createRange();r.selectNodeContents($('mkll'));const s=getSelection();s.removeAllRanges();s.addRange(r);ok=document.execCommand('copy')}catch(x){}}
  b.textContent=ok?'Copied':'Press and hold the numbers to copy';mkSay(b.textContent)}
// ---- MP1: Save spot in the tap card: one tap keeps the place on this phone, as Mark does (markSave: the same storage, limit and words when it fails), and the card
// stays. Then its box over the buttons has the kinds, Name it and Undo. The button says Saved; a tap on it goes to the box and never takes the spot away.
// SVID: the spot saved from the open card; markOpen (every new place, and none) forgets it.
let SVID='';
async function spotSave(){if(SVID&&markBy(SVID)){svDraw(true);return}if(!lastShow)return;const [lat,lng,why,acc]=lastShow,me=why==='your location';
  await markSave('other',{lat,lon:lng,gps:me||why===TYPED,acc:me?acc:null,card:lastShow})}
// focus: the keyboard goes to the box (a tap on Saved).
// A spot saved in one tap has no name of its own yet: "Spot saved", not "Other saved".
const savedAs=m=>/^Other( \d+)?$/.test(m.label)?'Spot':m.label;
// SVB: where the card stood when the box opened (top), whether the box opened it in full, and where it left it (at): Undo puts it back, unless the hunter
// has moved the card since. Kept when the same spot is drawn again (Try again, Zoom in here), where a shorter card can't be scrolled as far.
function svDraw(focus,err){const x=$('svbox'),b=$('savespot'),m=markBy(SVID);if(!x||!b)return;const on=!x.hidden,p=$('panel'),s0=p.scrollTop,t0=b.getBoundingClientRect().top;if(SVB&&(on||SVB.id===SVID)&&Math.abs(s0-SVB.at)>2&&(on||s0<p.scrollHeight-p.clientHeight-2)){SVB.top=s0;SVB.full=false}if(!on)b.style.minWidth=m?Math.floor(b.getBoundingClientRect().width)+'px':'';else if(!m)b.style.minWidth='';x.hidden=!m;b.querySelector('span').textContent=m?'Saved':'Save spot';b.classList.toggle('on',!!m);if(!m){x.innerHTML='';const B=SVB;SVB=null;if(on&&B){if(B.full&&$('spot').classList.contains('full'))spotFull(false);p.scrollTop=B.top}return}
  const y=m.acc==null?0:Math.round(m.acc*YD);x.innerHTML=`<div class="svt"><p id="svnm" tabindex="-1"><b></b><small>Kept on this phone</small></p><span><button type="button" class="qbtn" data-sv="name">Name it</button><button type="button" class="qbtn" data-sv="undo">Undo</button></span></div>`+
    (y>MK_WEAK?`<p class="mkacc weak">GPS was only good to ±${y.toLocaleString('en-US')} yd. You can move it.</p>`:'')+`<div class="kinds" role="group" aria-label="What it is">${kindsHtml(m.kind)}</div><p class="mkacc weak" id="sverr" role="alert"></p>`;
  x.querySelector('b').textContent=`${savedAs(m)} saved`;if(err)$('sverr').textContent=err;if(!on){SVW=y>MK_WEAK&&!(($('land')||{}).classList||{contains:()=>false}).contains('led');if(!SVB||SVB.id!==SVID)SVB={id:SVID,top:s0,full:false,at:s0};svPlace(true);
    // The buttons at the card's end: the box goes in over them, and they stay under the finger.
    if(s0&&$('spot').classList.contains('golow'))p.scrollTop+=b.getBoundingClientRect().top-t0}if(!focus){svAt();return}$('svnm').focus({preventScroll:true});
  // Up with it when Saved is tapped or a keyboard is used; a weak place's warning always.
  svShow(on||VIRT);svAt()}
$('panel').addEventListener('click',async e=>{const b=e.target.closest('#svbox button'),m=b&&markBy(SVID),k=b&&b.dataset.kind;if(!m||MKBUSY)return;
  if(b.dataset.sv==='name'){nameSheet(m,b);return}if(b.dataset.sv==='undo'){MKBUSY=true;try{await markRemove(m,true,true)}finally{MKBUSY=false}return}if(!k||k===m.kind)return;
  MKBUSY=true;let err='';try{await markEdit(m,kindEdit(m,k))}catch(x){err=notChanged(m,x)}finally{MKBUSY=false}
  if(SVID!==m.id)return;svDraw(false,err);const q=$('svbox').querySelector(`[data-kind="${k}"]`);if(q)q.focus({preventScroll:true});if(!err)mkSay(`Changed to ${MKK[k]}`)});
const mkSay=t=>{$('mksay').textContent='';setTimeout(()=>{$('mksay').textContent=t},60)};
// "Use for hours": the link carries what it always did (area, zone, hunt, "Near <town>"); the spot's name goes to the hours
// page through this phone's localStorage only (wiSpotName, with the link's own words, so an older name is ignored there).
const hoursTo=(lat,lng)=>{const lon=-lng,rg=inNorth(lat,lon)?'N':'S',zn=zoneFor(lon),p='Near '+PLACES[nearest(lat,lon)][0];return {rg,zn,p,href:`../?area=${rg}&zone=${zn}&type=${kindNow()}&place=${encodeURIComponent(p)}`}};
function hoursName(m){try{if(!m){localStorage.removeItem('wiSpotName');return}const h=hoursTo(m.lat,m.lon);localStorage.setItem('wiSpotName',JSON.stringify({i:m.id,n:m.label,p:h.p,a:h.rg,z:h.zn}))}catch(e){}}
// The spot the hours page names was renamed (its new name there too), or removed or moved (m null: no name there any more).
function hoursKeep(id,m){try{const v=JSON.parse(localStorage.getItem('wiSpotName'));if(!v||v.i!==id)return;if(m)localStorage.setItem('wiSpotName',JSON.stringify({...v,n:m.label}));else localStorage.removeItem('wiSpotName')}catch(e){}}

// ---- the bar after a change: what happened, Undo, Name it ----
// o: {k kind, h title, s line, undo, name, again, send, bad}. send: its buttons get a row of their own. It closes after 10 s or on the next tap on the map; not while the
// keyboard or a screen reader is in it (virt: opened without a finger or mouse, which also gets a Close), nor when it says a
// spot wasn't saved.
let barTm=0,VIRT=false,PTR=0;
addEventListener('pointerdown',e=>{PTR=e.pointerType&&!(e.width===0&&e.height===0)?Date.now():0;if(PTR)document.documentElement.classList.add('fing')},true);
// fing (page.css): the last thing used was a finger or the mouse. Typing in a box, or Return there, doesn't end it: a phone's keyboard is no sign of one.
addEventListener('keydown',e=>{if(/^(?:Tab|Escape)$/.test(e.key)||!/^(?:INPUT|TEXTAREA)$/.test(e.target.tagName))document.documentElement.classList.remove('fing')},true);
addEventListener('click',e=>{VIRT=e.detail===0||Date.now()-PTR>3000},true);
function saidBar(o){if(BAR)barHide();clearTimeout(barTm);const el=$('tbar'),row=o.send?'</div><div class="acts"><button type="button" class="btn" data-tb="send">Share</button>':'';
  el.innerHTML=`<div class="tbr">${plate(o.k)}<div class="tbt" id="tbt" tabindex="-1"><b></b><small></small></div>${row}${o.undo?'<button type="button" class="btn" data-tb="undo">Undo</button>':''}${o.name?'<button type="button" class="btn" data-tb="name">Name it</button>':''}${o.again?'<button type="button" class="btn" data-tb="again">Try again</button>':''}${VIRT||o.bad?'<button type="button" class="btn" data-tb="x">Close</button>':''}</div>`;
  el.querySelector('b').textContent=o.h;el.querySelector('small').textContent=o.s||'';
  barShow('said',()=>{clearTimeout(barTm);el.onclick=null;if(!$('spot').hidden)return;if(MKSEL){MKSEL='';marksDraw()}pinAt=null});
  el.onclick=e=>{const b=e.target.closest('[data-tb]');if(!b)return;const k=b.dataset.tb;if(k==='x'){barHide();$('mark').focus()}else if(k==='name')o.name(b);else{barHide();o[k]()}};
  $('tbt').focus({preventScroll:true});
  if(!o.bad&&!VIRT){const tick=()=>{const a=document.activeElement;if(dlg||a!==$('tbt')&&el.contains(a)){barTm=setTimeout(tick,1000);return}const had=el.contains(a);barHide();if(had&&$('mark').getClientRects().length)$('mark').focus({preventScroll:true})};barTm=setTimeout(tick,10000)}}
// Said of a spot the phone didn't keep. Send only where a link opens (Wisconsin).
const mkStay=m=>'It stays on the map until you close it.'+(linkIn(m.lat,m.lon)?' Share it with yourself to keep it.':'');
const unsaved=(m,e)=>saidBar({k:m.kind,h:`${m.label} isn’t saved`,s:`${markWhy(e).replace(/^./,c=>c.toUpperCase())}. ${mkStay(m)}`,again:()=>markAgain(m),...(linkIn(m.lat,m.lon)?{send:()=>sendSpot(m,$('mark'))}:{}),bad:true});
// A bar still open is closed first (its end drops its own spot's selection).
const markSelect=m=>{if(BAR)barHide();MKSEL=m.id;pinAt={lng:m.lon,lat:m.lat};pinDue=Date.now();marksDraw()};
// The kind, or "Stand 2" when there is one already (one past the highest number in use).
const autoName=(k,skip)=>{const b=MKK[k],re=new RegExp('^'+b+'(?: (\\d{1,4}))?$'),n=MARKS.filter(m=>m.id!==skip).map(m=>re.exec(m.label)).filter(Boolean).map(x=>+(x[1]||1));return n.length?`${b} ${Math.max(...n)+1}`:b};
// Save a new spot (the answer: true once it is on the map, kept or not), then show what happened: marked, or on the map but not kept (never "marked" before it was read back).
const samePlace=(a,b)=>!!a&&!!b&&a[0]===b[0]&&a[1]===b[1];
async function markSave(k,p){if(MKBUSY)return;MKBUSY=true;
  try{const m=markRec({id:markId(),kind:k,label:autoName(k),lat:p.lat,lon:p.lon,t:Date.now(),gps:p.gps,acc:p.acc});
    if(!m){markNote('That spot couldn’t be read. Try again.',true);return}
    markPersist();
    let err=null;try{await markPut(m)}catch(e){err=e||mkErr('idb');console.warn('My spots: not saved:',err.name)}
    // Another place was opened since: its card stays, whatever became of the save.
    const other=!!p.card&&!!lastShow&&!$('spot').hidden&&!samePlace(p.card,lastShow);
    if(err&&err.name==='limit'){mkClose();if(!other)clearSpot();saidBar({k,h:`${MKK[k]} isn’t saved`,s:`You have ${MK_MAX} spots, the most this phone keeps. Remove one first.`,bad:true});return}
    // Saved from the tap card, and that is still open: it stays, with the spot selected on the map. No new land read, so what was looked up is still there.
    if(!err&&samePlace(p.card,lastShow)&&!$('spot').hidden){MKV++;markIn(m);SVID=MKSEL=m.id;pinAt={lng:m.lon,lat:m.lat};document.documentElement.classList.add('mk-open');marksDraw();marksList();svDraw(true);mkSay(`${savedAs(m)} saved. Kept on this phone.`);return true}
    if(other){MKV++;markIn(err?{...m,kept:false}:m);marksDraw();marksList();if(err)unsaved(m,err);else mkSay(`${savedAs(m)} saved. Kept on this phone.`);return true}
    MKV++;markIn(err?{...m,kept:false}:m);mkClose();clearSpot();markGo(m.lat,m.lon,0,m.gps);markSelect(m);marksList();
    if(err){unsaved(m,err);return true}
    const y=m.acc==null?0:Math.round(m.acc*YD);
    saidBar({k,h:`${m.label} marked`,s:y>MK_WEAK?`GPS was only good to ±${y.toLocaleString('en-US')} yd. You can move it.`:'Kept on this phone',undo:()=>{if(p.back)p.back();return markRemove(m,true)},name:b=>nameSheet(m,b)});return true}
  finally{MKBUSY=false}}
async function markAgain(m){const x=markBy(m.id);if(!x)return;let err=null;try{await markPut(x)}catch(e){err=e||mkErr('idb');console.warn('My spots: not saved:',err.name)}
  // With another place's card open it stays: only the message changes.
  const card=!$('spot').hidden&&MKSEL!==m.id,on=()=>{if(card)marksDraw();else{clearSpot();markSelect(x)}};if(err){on();unsaved(x,err);return}
  MKV++;delete x.kept;on();marksList();saidBar({k:x.kind,h:`${x.label} marked`,s:'Kept on this phone'})}
// A change to a spot (name, kind, place): on the phone first, then here. A spot that was never kept changes here only.
async function markEdit(m,ch){const n={...markRec({...m,...ch})};if(m.kept===false)n.kept=false;else await markPut(n,true);
  MKV++;markIn(n);hoursKeep(m.id,ch.lat===undefined?n:null);marksDraw();marksList();return n}
const notChanged=(m,e)=>{console.warn('My spots: not changed:',e&&e.name);if(e&&e.name==='gone')marksLoad();
  return e&&e.name==='gone'?`${m.label} was removed in another tab.`:`The change isn’t saved: ${markWhy(e)}. ${m.label} is as it was.`};
// A spot shown as not kept is deleted too: a write that timed out may still have landed.
// card: Undo in the tap card, which stays open, and so does another place's card opened since.
async function markRemove(m,undo,card){try{await markDel(m.id)}catch(e){console.warn('My spots: not removed:',e&&e.name);if(m.kept!==false){if(!card||SVID===m.id)clearSpot();saidBar({k:m.kind,h:`${m.label} isn’t removed`,s:'This phone didn’t take the change. Try again.',again:()=>markRemove(m,undo),bad:true});return}}
  MKV++;MARKS=MARKS.filter(x=>x.id!==m.id);const g=GOID===m.id;if(g)goStop(true);hoursKeep(m.id,null);if(card&&(SVID===m.id||MKSEL!==m.id)){const on=SVID===m.id;if(on){SVID=MKSEL='';pinAt=null;document.documentElement.classList.remove('mk-open')}marksDraw();marksList();mkSay(`${savedAs(m)} removed`);if(on){svDraw();$('savespot').focus({preventScroll:true})}return}
  clearSpot();MKSEL='';marksDraw();marksList();
  if(undo){mkSay(`${m.label} removed`);if($('mark').getClientRects().length)$('mark').focus({preventScroll:true});return}
  saidBar({k:m.kind,h:`${m.label} removed`,s:g?'The way back to it stopped.':'',undo:async()=>{let err=null;try{if(m.kept!==false)await markPut(m)}catch(e){err=e||mkErr('idb');console.warn('My spots: not put back:',err.name)}
    MKV++;const b=err?{...m,kept:false}:m;markIn(b);markSelect(b);marksList();if(err)unsaved(b,err);else saidBar({k:m.kind,h:`${m.label} is back`,s:m.kept===false?'':'Kept on this phone'})}})}

// ---- the Mark sheet: where (the phone's location, or the cross-hair), then what ----
// MKM: 'here' (one location fix), 'kind' (Change kind). MKG drops an answer that
// comes after the sheet closed. MKW: the tile tapped before the fix came; it is marked when it comes. A fix over MK_FRESH old
// is asked again before it is used (the hunter may have walked on); one worse than 110 yd is never used without its warning
// showing first (MKR). MKA: a request is running. One request per mark, unless the live dot is on (FT2): then its fix is used,
// while it is at most MK_FRESH old and 110 yd or better (liveNow), as it is at the moment the kind is tapped.
let MKM='here',MKG=0,MKW='',MKF=null,MKR=false,MKA=false,MKT=null,mkSlow=0;
const mkClose=()=>{if(dlg&&dlg.id==='marksheet')closeDlg(false);if(BAR)barHide()};
const markNote=(t,weak,acts)=>{const a=$('markacc');a.textContent=t;a.classList.toggle('weak',!!weak);$('markacts').innerHTML=(acts||[]).map(([k,l,go])=>`<button type="button" class="btn${go?' go':''}" data-ma="${k}">${l}</button>`).join('');$('markacts').hidden=!acts};
const markTiles=w=>{for(const b of $('markkinds').querySelectorAll('[data-kind]'))b.setAttribute('aria-pressed',String(b.dataset.kind===w))};
function markSheet(mode,btn,at){MKM=mode;MKT=at||null;MKW='';MKF=null;MKR=false;const kind=mode==='kind';
  $('markh').textContent=kind?'Change kind':'Mark a spot';$('marksub').textContent=kind?at.label:'Tap what it is. It saves right away.';
  $('markseg').hidden=mode!=='here';$('markkinds').hidden=false;$('markkinds').innerHTML=kindsHtml(kind?at.kind:'');markNote('');
  dlgEnd=null;openDlg('marksheet',btn);dlgEnd=()=>{MKG++;MKA=false;MKW='';clearTimeout(mkSlow)};if(mode==='here')markAsk()}
const ACT_X=['cross','Use the cross-hair',1],ACT_R=['again','Try again'];
const mkGeoOff=()=>location.protocol==='capacitor:'||wiApp?'Location is off for WI Shooting Hours: turn it on in your phone’s Settings. You can still mark a spot: put the cross-hair on it.':'Location is off for this site. You can still mark a spot: put the cross-hair on it.';
const mkWeak=y=>`GPS is only good to ±${y} yd here. Wait in the open for a better fix, or mark it now and move it later.`;
// How good the fix is, said before anything is marked from it.
// live: the dot's next fix while the sheet is open: only a real change is written (it is read aloud), and the buttons stay.
let MKL='',MKY=0;
function markAcc(acc,live){const y=Math.round(acc*YD),k=y>MK_ROUGH?'rough':y>MK_WEAK?'weak':'good';if(live&&k===MKL&&(k==='good'||Math.abs(y-MKY)<10))return;
  const keep=live&&k===MKL;MKL=k;MKY=y;if(keep&&k==='weak'){$('markacc').textContent=mkWeak(y);return}
  if(y>MK_ROUGH)markNote(`Your location is rough (±${y.toLocaleString('en-US')} yd). Turn on Precise Location or use the cross-hair.`,true,[ACT_X,ACT_R]);
  else if(y>MK_WEAK)markNote(mkWeak(y),true,[ACT_R]);
  else markNote(`GPS ±${y} yd`)}
const mkWait=()=>MKW?`Finding you. ${MKK[MKW]} will be marked as soon as GPS is ready.`:'Finding you.';
function markAsk(){const g=++MKG,l=liveNow();MKF=null;MKL='';MKA=false;clearTimeout(mkSlow);if(l&&!MKW){MKF=l;markAcc(l.acc);return}
  if(!navigator.geolocation){MKW='';markTiles('');$('markkinds').hidden=true;markNote((wiApp?'Location isn’t available in this app.':'This browser can’t share your location.')+' You can still mark a spot: put the cross-hair on it.',false,[ACT_X]);return}
  MKA=true;markNote(mkWait(),false,MKW?[['stop','Cancel']]:null);
  mkSlow=setTimeout(()=>{if(g===MKG)markNote('GPS is slow here. Keep waiting, or use the cross-hair.',false,[ACT_X,...(MKW?[['stop','Cancel']]:[])])},15000);
  navigator.geolocation.getCurrentPosition(p=>{if(g!==MKG)return;MKA=false;clearTimeout(mkSlow);const {latitude:lat,longitude:lng}=p.coords;
      if(!Number.isFinite(lat)||!Number.isFinite(lng)){MKW='';markTiles('');markNote('Your location isn’t available right now.',false,[ACT_X,ACT_R]);return}
      const f=fixOf(p),acc=f.acc;fixIn(f);MKF=f;const rough=!goodFix(f),w=MKW;
      if(w&&(!rough||MKR)){markSave(w,{lat,lon:lng,gps:true,acc});return}
      MKW='';markTiles('');MKR=rough;
      markAcc(acc)},
    e=>{if(g!==MKG)return;MKA=false;clearTimeout(mkSlow);const c=e&&e.code;
      if(c===3&&MKW){markAsk();markNote('GPS is slow here. Keep waiting, or use the cross-hair.',false,[ACT_X,['stop','Cancel']]);return}
      MKW='';markTiles('');if(c===1){$('markkinds').hidden=true;markNote(mkGeoOff(),false,[ACT_X]);return}
      markNote(c===3?'GPS is slow here. Try again, or use the cross-hair.':'Your location isn’t available right now. Try again, or use the cross-hair.',false,[ACT_X,ACT_R])},
    {enableHighAccuracy:true,timeout:45000,maximumAge:5000})}
$('markbody').addEventListener('click',e=>{const k=e.target.closest('[data-kind]'),a=e.target.closest('[data-ma]'),s=e.target.closest('[data-at]');
  if(s&&s.dataset.at==='cross'||a&&a.dataset.ma==='cross'){closeDlg(false);markCross();return}
  if(a){if(a.dataset.ma==='stop'){MKG++;MKA=false;clearTimeout(mkSlow);MKW='';markTiles('');markNote('Not marked.',false,[ACT_R]);return}$('markkinds').hidden=false;markAsk();return}
  if(!k||MKBUSY)return;const kd=k.dataset.kind;
  if(MKM==='kind'){const m=markBy(MKT.id)||MKT;markKind(m,kd);return}
  {const l=liveNow();if(l){markSave(kd,{lat:l.lat,lon:l.lng,gps:true,acc:l.acc});return}}
  if(MKF&&Date.now()-MKF.t<=MK_FRESH){markSave(kd,{lat:MKF.lat,lon:MKF.lng,gps:true,acc:MKF.acc});return}
  MKW=kd;markTiles(kd);if(MKA)markNote(mkWait(),false,[['stop','Cancel']]);else markAsk()});
// A new kind, and its name with it where the hunter hasn't given one.
const kindEdit=(m,k)=>({kind:k,...(new RegExp(`^${MKK[m.kind]}( \\d+)?$`).test(m.label)?{label:autoName(k,m.id)}:{})});
async function markKind(m,k){if(k===m.kind){closeDlg();return}
  try{const n=await markEdit(m,kindEdit(m,k));closeDlg(false);markRefresh(n);mkSay(`Changed to ${MKK[k]}`)}
  catch(e){markNote(notChanged(m,e),true)}}
// The open sheet of a spot whose name or kind changed: its title only (no new land read, so no new owner lookup).
function markRefresh(m){if(MKSEL!==m.id||$('spot').hidden)return;if(SVID===m.id){svDraw(true);return}const h=$('sph').querySelector('h2'),p=$('sph').querySelector('.plate'),s=$('mksr');if(h)h.textContent=m.label;if(p)p.outerHTML=plate(m.kind);if(s)s.textContent=m.label;$('spotx').focus({preventScroll:true})}
// Cross-hair and Move: the bar under the check cross-hair; the map moves under it (drag, arrow keys, a tap), then a tile or
// "Put it here". Esc or Cancel ends it with nothing changed.
function markPlace(k,html,name){folEnd(true);if(BAR)barHide();if(checking)setChecking(false);clearSpot();if(!map){mkSay('The map isn’t open, so the cross-hair can’t be used.');return false}
  $('tbar').innerHTML=html;if(name)$('tbar').querySelector('b').textContent=name;document.documentElement.classList.add('bar-place');barShow(k,()=>{document.documentElement.classList.remove('bar-place');$('tbar').onclick=null});map.getCanvas().focus({preventScroll:true});return true}
function markCross(){if(!markPlace('cross','<div class="tbr"><p class="mksub" style="flex:1">Put the cross-hair on the spot, then tap what it is.</p><button type="button" class="btn" data-tb="x" style="min-height:48px">Cancel</button></div>'+
    `<div class="seg two" role="group" aria-label="Where to mark"><button type="button" class="btn" data-tb="here" aria-pressed="false">Where I am</button><button type="button" class="btn" data-tb="cross" aria-pressed="true">Cross-hair</button></div><div class="kinds" role="group" aria-label="What it is">${kindsHtml()}</div>`)){
    saidBar({k:'other',h:'The map isn’t open',s:'The cross-hair needs the map. Use Where I am instead.',bad:true});return}
  mkSay('Cross-hair on. Move the map to put it on the spot, then choose what it is.');
  $('tbar').onclick=e=>{const b=e.target.closest('[data-kind]'),x=e.target.closest('[data-tb]');
    if(b){const c=aimAt();markSave(b.dataset.kind,{lat:c.lat,lon:c.lng,gps:false,acc:null})}
    else if(x&&x.dataset.tb==='x'){barHide();$('mark').focus()}else if(x&&x.dataset.tb==='here'){barHide();markSheet('here',$('mark'))}}}
function markMove(m){if(!markPlace('move',`<div class="tbr">${plate(m.kind)}<div class="tbt" id="tbt"><b></b><small>Put the cross-hair where it belongs.</small></div></div><div class="acts"><button type="button" class="btn" data-tb="x">Cancel</button><button type="button" class="btn go" data-tb="put">Put it here</button></div>`,'Move '+m.label))return;
  // Once the sheet has made way for the bar (spotSync, just queued): the clear part's middle is then where the cross-hair is.
  queueMicrotask(()=>{if(BAR==='move'){fitSheet();markGo(m.lat,m.lon,1,m.gps)}});mkSay(`Moving ${m.label}. Move the map to put the cross-hair where it belongs, then choose Put it here.`);
  $('tbar').onclick=async e=>{const x=e.target.closest('[data-tb]');if(!x||MKBUSY)return;if(x.dataset.tb==='x'){barHide();markShow(m);return}
    const c=aimAt();MKBUSY=true;let n=null,err=null;try{n=await markEdit(m,{lat:c.lat,lon:c.lng,acc:null})}catch(q){err=q||mkErr('idb')}finally{MKBUSY=false}barHide();
    if(err){saidBar({k:m.kind,h:`${m.label} isn’t moved`,s:notChanged(m,err),bad:true});return}
    markSelect(n);saidBar({k:n.kind,h:`${n.label} moved`,s:n.kept===false?'':'Kept on this phone',undo:async()=>{try{const b=await markEdit(n,{lat:m.lat,lon:m.lon,acc:m.acc});markSelect(b);saidBar({k:b.kind,h:`${b.label} is back where it was`})}catch(q){saidBar({k:n.kind,h:`${n.label} isn’t moved back`,s:notChanged(n,q),bad:true})}}})}}
$('mapwrap').addEventListener('keydown',e=>{if(BAR==='move'&&e.key==='Enter'&&map&&e.target===map.getCanvas()){e.preventDefault();$('tbar').querySelector('[data-tb="put"]').click()}});
$('mark').addEventListener('click',e=>{if(BAR)barHide();markSheet('here',e.currentTarget)});

// ---- naming ----
let NAMING=null;
function nameSheet(m,btn){NAMING=m;const i=$('namein');i.value=m.label;$('nameerr').textContent='';openDlg('namesheet',btn);i.focus();i.select()}
async function nameSave(){const m=NAMING&&markBy(NAMING.id);if(!m||MKBUSY)return;MKBUSY=true;const v=markName($('namein').value)||autoName(m.kind,m.id);
  try{const n=await markEdit(m,{label:v}),bar=BAR==='said';closeDlg(false);if(bar){markSelect(n);saidBar({k:n.kind,h:`Named ${n.label}`,s:n.kept===false?'':'Kept on this phone'})}else{markRefresh(n);mkSay(`Named ${n.label}`)}}
  catch(e){$('nameerr').textContent=notChanged(m,e)}finally{MKBUSY=false}}
$('namesave').addEventListener('click',nameSave);$('namein').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();nameSave()}});

// ---- the My spots panel: nearest first with a position, else the newest first ----
const mkKeep=()=>'Kept only on this phone. Nobody else can see them unless you share one or a backup. '+(location.protocol==='capacitor:'?'Deleting the app deletes them.':wiApp?'Clearing the app’s data deletes them.':'Clearing this browser’s data deletes them. A private window forgets them when it closes.');
const iosWeb=()=>/iPhone|iPad/.test(navigator.userAgent)&&!wiApp&&!navigator.standalone;
function marksList(){goCheck();bkList();const box=$('mklist');box.textContent='';const p=t=>{const e=document.createElement('p');e.className='fine';e.style.margin='8px 0 0';e.textContent=t;box.append(e);return e};sentRow(box);
  if(MKREAD==='err'){const e=p('Your spots couldn’t be read right now. They aren’t deleted. ');e.insertAdjacentHTML('beforeend','<button type="button" class="qbtn" data-mkread>Try again</button>')}
  if(MKBAD)p(`${MKBAD===1?'1 spot':MKBAD+' spots'} on this phone couldn’t be read and ${MKBAD===1?'isn’t':'aren’t'} shown.`);
  if(!MARKS.length){if(MKREAD==='ok'&&!MKBAD)p('No spots yet. When you park, tap Mark, then Truck. It works with no signal.');return}
  const fx=fixOk(),l=[...MARKS].sort(fx?(a,b)=>ydOf(a)-ydOf(b):(a,b)=>b.t-a.t),ul=document.createElement('ul');ul.className='mklist';
  if(fx&&Date.now()-FIX.t>12e4)p(`Distances are from where you were ${Math.round((Date.now()-FIX.t)/6e4)} min ago.`);
  for(const m of l){const li=document.createElement('li'),tn=PLACES[nearest(m.lat,-m.lon)][0],at=m.label.toLowerCase().includes(tn.toLowerCase())?m.label:`${m.label} near ${tn}`;li.innerHTML=`<button type="button" data-id="${esc(m.id)}">${plate(m.kind)}<span><b></b><small></small></span></button>`;
    {const g=document.createElement('button');g.type='button';g.className='mg';g.dataset.go=m.id;g.setAttribute('aria-label','Go to '+at);g.textContent='Go';li.append(g)}
    li.querySelector('b').textContent=m.label;li.querySelector('small').textContent=m.kept===false?'Not saved on this phone':markDist(m)||'Near '+tn;
    if(inLand(m.lat,-m.lon)||countyAt(m.lat,m.lon)){const a=document.createElement('a');a.href=hoursTo(m.lat,m.lon).href;a.dataset.id=m.id;a.setAttribute('aria-label','Hours for '+at);a.textContent='Hours';li.append(a)}ul.append(li)}
  box.append(ul);p(mkKeep());if(iosWeb())p('Safari can delete these if you don’t open this page for 7 days. Add WI Shooting Hours to your Home Screen to keep them.')}
$('mklist').addEventListener('click',e=>{const a=e.target.closest('a[data-id]'),b=e.target.closest('button[data-id]');if(a){const m=markBy(a.dataset.id);if(m)a.href=hoursTo(m.lat,m.lon).href;hoursName(m);return}
  if(e.target.closest('[data-mkread]')){marksLoad();return}const g=e.target.closest('button[data-go]'),t=g&&markBy(g.dataset.go);if(t){goStart(t);return}const m=b&&markBy(b.dataset.id);if(m){closeDlg(false);markShow(m,true);$('panel').focus({preventScroll:true})}});
$('spotsbtn').addEventListener('click',marksList);$('menubtn').addEventListener('click',liveBox);
marksLoad();document.addEventListener('visibilitychange',()=>{if(!document.hidden)marksLoad()});

