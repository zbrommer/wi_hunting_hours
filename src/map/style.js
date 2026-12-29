// Map colors. Night = the home page's :root.night tokens (dim red on black); tools/check.py checks the contrast of both.
const COLORS={
 day:{bg:'#f4f2ec',earth:'#f1eee6',forest:'#dbe6d0',water:'#9cc3d5',road:'#ffffff',roadCase:'#c9c2b2',path:'#8c8577',boundary:'#8c8577',
  text:'#18211d',mute:'#4d5650',own:'#18211d',street:'#4d5650',halo:'#f4f2ec',dnr:'#2e7d43',cfl:'#5f7f12',fed:'#6a4c9c',vpa:'#1c6fa3',mfl:'#9a6700',dmu:'#c24300',parcel:'#5f584a',county:'#4d5650',closed:'#b3261e',hl:'#18211d',hlc:'#ffffff',waterEdge:'#9cc3d5',cwd:'#8b1a4a',
  hsShadow:'#3b342a',hsHigh:'#ffffff',hsAccent:'#6f6656',ctr:'#8a6235',ctrText:'#6b4a22',lot:'#454a66',wtext:'#124f73'},
 night:{bg:'#000000',earth:'#0a0000',forest:'#140200',water:'#3a0800',road:'#c0381c',roadCase:'#000000',path:'#b03020',boundary:'#7a1e10',
  text:'#e8553f',mute:'#d04632',own:'#ff5a3c',street:'#b0321e',halo:'#000000',dnr:'#e8553f',cfl:'#d04632',fed:'#d44834',vpa:'#e0503a',mfl:'#b02a08',dmu:'#e8553f',parcel:'#b4250f',county:'#d04632',closed:'#ff3b1f',hl:'#ff5a3c',hlc:'#120100',waterEdge:'#b8321e',cwd:'#e8553f',
  hsShadow:'#000000',hsHigh:'#4a0c02',hsAccent:'#200300',ctr:'#b8341c',ctrText:'#d04632',lot:'#f27860',wtext:'#d06a5c'}};
// hl = the tapped property (solid: the ownership shape with ownership lines, else the tax parcel), hlp = the tapped public-land unit (dashed, another color). Night roads and water edges are >= 3:1
// on the night land (QA B5 retest: roads were 1.74:1); the night water fill stays dark, its edge carries the contrast.
// own / street (OL9): owner names and street names run along the same blocks since OL7, so at night they are told apart by
// brightness: owner names a full, still deep red (the hl red, 6.8:1 on black), street names a dim one (3.3:1; under the
// 4.5:1 the other labels keep, on purpose), 2:1 between them. The street names' halo is wider at night, so the brighter
// road line hardly shows between their letters (2.4 px: about the widest that 12 px text draws clean, MapLibre's glyphs
// carry no more border). By day both are as before (text, mute).
// Night cwd is a lighter red, so a CWD sampling dot reads apart from the darker MFL dots (mfl) at night (IN2c).
// hs*: the Topo hillshade (LY4): shadow / highlight / accent; at night near-black reds only, so the
// relief stays dim and the red lines and labels keep their contrast on the night land.
// LY6: over the aerial photos (Satellite, Hybrid) these replace the colors above (pal()): white and bright colors, each line
// on a black edge (satStyle), so they read on dark woods and on pale fields alike. Property lines are yellow, so they
// never read as Hybrid's white roads. Night: reds only, brighter than the red-dimmed photo (PH_RED).
const PHOTO={
 day:{text:'#ffffff',mute:'#f1eee2',wtext:'#9fdcff',own:'#ffffff',street:'#f1eee2',halo:'#000000',road:'#ffffff',roadCase:'#000000',path:'#ffffff',parcel:'#ffe45c',county:'#ffffff',
  dnr:'#35e06f',cfl:'#c8ea2e',fed:'#c08bff',vpa:'#4cc6ff',mfl:'#ffab2e',dmu:'#ffa04d',closed:'#ff3b30',cwd:'#ff7ab8'},
 night:{parcel:'#f27860',road:'#a03824',path:'#a03824',street:'#d04632',county:'#e8553f'}};
const pal=()=>{const n=night()?'night':'day';return photoOn()?{...COLORS[n],...PHOTO[n]}:topoOn()?{...COLORS[n],parcel:COLORS[n].lot}:COLORS[n]};
// Toggleable layers (localStorage wiMapLayers2 = the keys switched off; DMU starts off). Land layers are fills only, no
// outlines: outlines of the DNR / county forest 40-acre pieces and tile-clipped edges drew a grid over the map (owner, Dec 2).
// The only lines drawn by default are parcel (property) lines and county lines; a tapped property gets its hl- outline. MFL "likely open" = parcels whose AUXCLASS is
// W5/W7 (cls mfl-open), filled from the build's merged mfla areas (one shape per tract, MFL1), plus the DNR's open MFL/FCL points (one drawn per tract, h hides the rest). DNR land includes BCPL (state trust) land.
// The aerial photos are map styles (Satellite, Hybrid: LY6, satStyle), not a layer in this list: every switch here works the same over them.
// label: the count's title and the name in the docs, never changed; name and d: what the Layers panel says (g: its group). d never says more than the
// tap card does about who may hunt there.
const LAYERS=[
 {key:'dnr',label:'DNR land',g:'Public land and open land',name:'DNR land',d:'State land and easements; some closed',ids:['dnr-fill','bcpl-fill']},
 {key:'cfl',label:'County forest',g:'Public land and open land',name:'County forest',d:'Each county has its own rules',ids:['cfl-fill']},
 {key:'fed',label:'Federal',g:'Public land and open land',name:'Federal land',d:'Forests and more; federal rules apply',ids:['fed-fill']},
 {key:'mfl',label:'MFL likely open',g:'Public land and open land',name:'MFL land, likely open',d:'Private forest listed as open; on foot only',ids:['mfl-fill','mfl-fill-old','mfl-pt']},
 {key:'vpa',label:'VPA / THAP',g:'Public land and open land',name:'VPA and THAP land',d:'Private, by program; THAP is turkey only',ids:['vpa-fill']},
 {key:'closed',label:'Closed / restricted',g:'Limits and lines',name:'Closed or restricted areas',d:'Hunting or entry closed or limited',ids:['closed-fill']},
 {key:'parcel',label:'Property lines',g:'Limits and lines',name:'Property lines',d:'From county tax maps; not a survey',ids:['own-line','parcel-line','parcel-tax-line','own-label','own-label-axis']},
 {key:'dmu',label:'Deer units (DMU)',g:'Deer',name:'Deer units',d:'The DNR’s deer management units',ids:['dmu-line','dmu-label']},
 {key:'cwd',label:'CWD stations',g:'Deer',name:'CWD stations',d:'Sampling kiosks and carcass drop-off',ids:['cwd-pt']}];
// CWD sampling and carcass-disposal stations (card IN2): the DNR's station list, statewide, in the manifest's "cwd"
// {v: 1, asof, s: [{t, x, y, n?, c?, h?, don?}]} (tools/map_data.py cwd_layer; privacy review 2026-12-05). Shown only
// while the list is at most CWD_DAYS old by this device's date (else no layer, never a stale one; the build drops it
// too). No phone, address or contact is in the data; by-appointment stations have no name or hours. The nearest station
// to a tapped spot is worked out here on the device; nothing about the spot is sent anywhere.
// t: k self-service kiosk, s staffed, a by appointment (CWD sampling); d dumpster, l landfill, x transfer station (disposal).
const CWD_DAYS=7,CWD_T={k:['s','CWD sampling: self-service kiosk'],s:['s','CWD sampling: staffed station'],a:['s','CWD sampling by appointment'],
  d:['d','Deer carcass disposal: dumpster'],l:['d','Deer carcass disposal: landfill'],x:['d','Deer carcass disposal: transfer station']};
// cwdHit: the last cwdHtml() drew a station's own card (a tap on a station), read by show() for the cwd-card count.
let CWD=null,cwdHit=false;
function cwdOf(m){const e=m&&m.cwd,d=e&&/^(\d{4})-(\d{2})-(\d{2})$/.exec(String(e.asof||''));if(!d||e.v!==1||!Array.isArray(e.s))return null;
  const t=new Date(),age=Math.round((Date.UTC(t.getFullYear(),t.getMonth(),t.getDate())-Date.UTC(+d[1],d[2]-1,+d[3]))/864e5);
  if(!(age>=-1&&age<=CWD_DAYS))return null;
  const s=e.s.filter(q=>q&&CWD_T.hasOwnProperty(q.t)&&Number.isFinite(q.x)&&Number.isFinite(q.y)).map(q=>({t:q.t,x:q.x,y:q.y,
    n:q.t!=='a'&&typeof q.n==='string'?q.n:'',c:typeof q.c==='string'?q.c:'',h:q.t!=='a'&&typeof q.h==='string'?q.h:'',don:q.don===1}));
  return s.length?{asof:d[0],s}:null}
const cwdGeo=()=>({type:'FeatureCollection',features:(CWD?CWD.s:[]).map((q,i)=>({type:'Feature',properties:{i,d:CWD_T[q.t][0]==='d'?1:0},geometry:{type:'Point',coordinates:[q.x,q.y]}}))});
// By-appointment points are rounded to ~1 km by the build (a pin can't mark a home), so they read "near <city>".
const cwdLabel=q=>q.t==='a'?'by appointment'+(q.c?', near '+tcName(q.c):' (location approximate)'):[q.n,q.c].filter(Boolean).map(tcName).join(', ')||CWD_T[q.t][1];
function cwdCard(q){const T=CWD_T[q.t][1];
  if(q.t==='a')return card(esc(T),[(q.c?'Near '+esc(tcName(q.c))+' (location approximate). ':'Location approximate. ')+'Contact details are on the DNR’s station list.']);
  return card(esc(T),[[q.n,q.c].filter(Boolean).map(x=>esc(tcName(x))).join(', '),q.h?'Hours: '+esc(q.h):'',q.don?'Venison donation drop-off':''])}
const cwdKm=(la1,lo1,la2,lo2)=>{const r=Math.PI/180,a=Math.sin((la2-la1)*r/2)**2+Math.cos(la1*r)*Math.cos(la2*r)*Math.sin((lo2-lo1)*r/2)**2;return 12742*Math.asin(Math.sqrt(a))};
// 8-point direction from a spot to a station: the long word (screen readers) or the short one shown in the row (UX-TP2).
const cwdDir=(la1,lo1,la2,lo2,short)=>{const b=Math.atan2((lo2-lo1)*Math.cos(la1*Math.PI/180),la2-la1)*180/Math.PI,i=Math.round((b+360)/45)%8;
  return (short?['N','NE','E','SE','S','SW','W','NW']:['north','northeast','east','southeast','south','southwest','west','northwest'])[i]};
// Display only: a DNR name typed in capitals ("EAU CLAIRE DNR SERVICE CENTER") in title case, with the usual abbreviations
// kept; a name with any lowercase letter is shown as written. The data isn't changed.
const tcName=x=>{x=String(x||'');return /[a-z]/.test(x)?x:x.toLowerCase().replace(/(^|[\s\-\/(&.])([a-z])/g,(m,a,c)=>a+c.toUpperCase())
  .replace(/\b(dnr|cwd|wi|usa?|llc|vfw|atv|ii|iii)\b/gi,m=>m.toUpperCase())};
const cwdAsof=()=>{const d=/^(\d{4})-(\d{2})-(\d{2})$/.exec(CWD.asof);return MONTHS[d[2]-1]+' '+(+d[3])};
const MONTHS=['January','February','March','April','May','June','July','August','September','October','November','December'];
// The tap panel's CWD section: the stations under the tap (16 px), else the nearest sampling station and the nearest
// carcass-disposal site, then the as-of line and the DNR links. Only while the layer is switched on.
// A list that has gone past CWD_DAYS in an open tab: its layer, source and toggle go (checked on taps, focus and when
// the tab comes back to the front).
function cwdCheck(){if(!CWD||cwdOf(MAN))return;CWD=null;
  if(map)try{if(map.getLayer('cwd-pt'))map.removeLayer('cwd-pt');if(map.getSource('cwd'))map.removeSource('cwd')}
    catch(e){console.warn('CWD stations: could not remove the expired layer',e);try{map.setLayoutProperty('cwd-pt','visibility','none')}catch(e2){}}
  drawToggles()}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)cwdCheck()});window.addEventListener('focus',()=>cwdCheck());
function cwdHtml(lat,lng){cwdHit=false;cwdCheck();if(!CWD||off.has('cwd'))return '';
  const S=CWD.s,p=map?map.project([lng,lat]):null,
    hit=p?S.map((q,i)=>{const r=map.project([q.x,q.y]);return [i,Math.hypot(r.x-p.x,r.y-p.y)]}).filter(z=>z[1]<=16).sort((a,b)=>a[1]-b[1]).slice(0,3).map(z=>S[z[0]]):[];
  let body=hit.map(cwdCard).join('');cwdHit=hit.length>0;
  // UX-TP2: the nearest pair as compact rows; the whole row is its "Show it on the map" button (named in full for screen readers).
  if(!hit.length)body='<ul class="cwd">'+['s','d'].map(k=>{let b=-1,bd=Infinity;S.forEach((q,i)=>{if(CWD_T[q.t][0]!==k)return;const d=cwdKm(lat,lng,q.y,q.x);if(d<bd){bd=d;b=i}});
    if(b<0)return '';const q=S[b],mi=bd*.621371,n=mi<10?mi.toFixed(1):Math.round(mi),
      ty=k==='s'?'Nearest CWD sampling':'Nearest deer disposal',nm=esc(cwdLabel(q)),
      far=mi<.1?'less than 0.1 miles away':`about ${n} miles ${cwdDir(lat,lng,q.y,q.x)}`,sh=mi<.1?'here':`${n} mi ${cwdDir(lat,lng,q.y,q.x,true)}`;
    return `<li><button type="button" data-cwd="${b}"><span><span class="ty">${ty}<span class="vh">: </span></span><span class="nm">${nm}</span></span>`+
      `<span class="ds"><span aria-hidden="true">${sh}</span><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg></span><span class="vh">, ${far}. Show it on the map</span></button></li>`}).join('')+'</ul>';
  return `<h3>CWD stations</h3>${body}<p class="sub fine">DNR list, ${cwdAsof()}. Sites change, so check before you go. `+
    `<a href="https://apps.dnr.wi.gov/cwd/RegStation/Search" target="_blank" rel="noopener">DNR station list</a> · `+
    `<a href="https://dnr.wisconsin.gov/topic/WildlifeHabitat/registersample.html" target="_blank" rel="noopener">CWD sampling info</a></p>`}
// Parcel outlines ("property lines") start at PZ (the overlay tiles carry parcels from z10, PARCEL_ZOOMS in tools/map_data.py).
// The map opens at PZ-0.95 or closer, so one press of + shows them (QA M9).
// Ownership lines (mb16, own-<fips>.pmtiles, only while owner names are live): touching tax parcels with the same owner
// name merged into one shape, so a farm isn't a 40-acre grid. With them, the property lines are the ownership lines from
// PZ and the tax parcels show only faintly from TAXZ; taps still read the tax parcel (owner, removal link).
// Owner labels: one per ownership shape with room (the build's group_labels; tile / zoom copies within LBLD dropped) from OWNZ, text looked up in the verified names file (ownLabels).
// LOTZ: from here every parcel is in the tiles; below it the build may leave small lots out (tools/map_data.py LOW_KEEP), so no parcel there says nothing.
const PZ=10,TAXZ=15,OWNZ=13,LOTZ=13;
// Tap queries use invisible, always-on "hit" layers, so a spot's land, deer unit and parcel show whatever layers are switched on.
const HIT=['hit-parcel','hit-closed','hit-dnr','hit-bcpl','hit-cfl','hit-fed','hit-vpa','hit-dmu','hit-grant'];
// Highlight outline of the tapped parcel / property: [source-layer, tile property, value or null].
// Land is merged by property before tiling (map_data.py DISSOLVE), so a property outline is one shape, not a 40-acre grid;
// BCPL has no fields, so its merged pieces are numbered (n).
let HL={own:['own','o',null],parcel:['parcel','pid',null],closed:['closed','name',null],dnr:['dnr','code',null],bcpl:['bcpl','n',null],cfl:['cfl','name',null],fed:['fed','name',null],vpa:['vpa','rec',null]};
const hlPair=(l,C)=>[{...l,id:l.id+'-case',paint:{'line-color':C.hlc,'line-width':5.5,'line-opacity':.85}},l];
const hlFilter=h=>h[2]==null?['boolean',false]:['==',['get',h[1]],['literal',h[2]]];
let off=new Set(['dmu']);try{const s=localStorage.getItem('wiMapLayers2');if(s)off=new Set(JSON.parse(s));localStorage.removeItem('wiMapLayers')}catch(e){}
const night=()=>document.documentElement.classList.contains('night');
// County borders from data/wi-counties.json (milli-degrees, first point absolute then deltas) as [lon, lat] lines.
const ARCS=COUNTIES.a.map(a=>{let x=a[0],y=a[1];const p=[[x/1e3,y/1e3]];for(let i=2;i<a.length;i+=2){x+=a[i];y+=a[i+1];p.push([x/1e3,y/1e3])}return p});
// The county a spot is in (even-odd over its rings; ~100 m simplified borders), or '' outside every county. A tap outside
// the counties the manifest lists (COVER) has no land data, so it never reads as "No public land here" (QA MB1).
let CO=null,COVER=new Set();
function countyAt(lat,lng){if(!CO)CO=COUNTIES.c.map(([n,rings])=>{const R=rings.map(r=>r.flatMap((i,j)=>{const s=i<0?[...ARCS[~i]].reverse():ARCS[i];return j?s.slice(1):s})),P=R.flat();
    return [n,R,[Math.min(...P.map(q=>q[0])),Math.max(...P.map(q=>q[0])),Math.min(...P.map(q=>q[1])),Math.max(...P.map(q=>q[1]))]]});
  for(const [n,R,b] of CO){if(lng<b[0]||lng>b[1]||lat<b[2]||lat>b[3])continue;let c=false;
    for(const P of R)for(let i=0,j=P.length-1;i<P.length;j=i++){const [xi,yi]=P[i],[xj,yj]=P[j];if((yi>lat)!==(yj>lat)&&lng<(xj-xi)*(lat-yi)/(yj-yi)+xi)c=!c}
    if(c)return n}
  return ''}
// Tribal land (card TL1): Wisconsin's reservations ('r') and off-reservation trust land ('t') from data/wi-tribal.json
// (tools/make_tribal.py, Census TIGER/Line 2024 AIANNH; rings in 1e-5 degrees, first point absolute then deltas; even-odd
// over an area's rings). The area a spot is in ({n: nation, k}; a reservation wins over trust land), or null. The boundary
// alone never makes a parcel tribal land (tribalLand also needs its tax-roll class and no federal land layer there).
// TL2: a spot in a hole of an area (inside its outer boundary, not in it by even-odd) gets {n, k, h: true}, ranked below
// every real hit: tribalLand counts it for federal / TRIBAL / no-county-code parcels (trust land in a TIGER hole), but the
// "inside the reservation" note doesn't. Menominee's holes are filled in the data (tools/make_tribal.py FILL_HOLES).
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
// km from a spot to the nearest border of a covered county (Infinity if none). Below PZ a tap within EDGE_KM of that border
// gets "Zoom in closer", not "Outside": the ~100 m simplified border can put a spot just inside the county outside (QA MB4).
const EDGE_KM=.3;
// borderKm: the same for the counties a test picks (OFF1: the counties whose land data isn't loaded).
function borderKm(lat,lng,pick){countyAt(lat,lng);const kx=111.32*Math.cos(lat*Math.PI/180),ky=110.57,m=.01;let d=Infinity;
  for(const [n,R,b] of CO){if(!pick(n)||lng<b[0]-m||lng>b[1]+m||lat<b[2]-m||lat>b[3]+m)continue;
    for(const P of R)for(let i=1;i<P.length;i++){const ax=(P[i-1][0]-lng)*kx,ay=(P[i-1][1]-lat)*ky,dx=(P[i][0]-lng)*kx-ax,dy=(P[i][1]-lat)*ky-ay,L=dx*dx+dy*dy,
      t=L?Math.max(0,Math.min(1,-(ax*dx+ay*dy)/L)):0;d=Math.min(d,Math.hypot(ax+t*dx,ay+t*dy))}}
  return d}
const coverKm=(lat,lng)=>borderKm(lat,lng,n=>COVER.has(n));
// Area line (AREALINE is [lon, lat] west to east) and zone lines 88-92° W across Wisconsin, as one GeoJSON source.
const LINES={type:'FeatureCollection',features:[{type:'Feature',properties:{k:'area'},geometry:{type:'LineString',coordinates:AREALINE}},
  ...[88,89,90,91,92].map(w=>({type:'Feature',properties:{k:'zone'},geometry:{type:'LineString',coordinates:[[-w,42.4],[-w,47.2]]}})),
  // County lines: every shared county border once (the home mini map's arcs, data/wi-counties.json; milli-degrees, deltas).
  {type:'Feature',properties:{k:'county'},geometry:{type:'MultiLineString',coordinates:ARCS}}]};
// Diagonal hatch for closed / restricted areas (a fill pattern; added when the style asks for it).
function hatch(col){const n=8,d=new Uint8Array(n*n*4),r=parseInt(col.slice(1,3),16),g=parseInt(col.slice(3,5),16),b=parseInt(col.slice(5,7),16);
  for(let y=0;y<n;y++)for(let x=0;x<n;x++){const on=(x+y)%n<2,i=(y*n+x)*4;d[i]=r;d[i+1]=g;d[i+2]=b;d[i+3]=on?200:28}return {width:n,height:n,data:d}}
const GLYPHS=new URL('vendor/glyphs/',location.href).href+'{fontstack}/{range}.pbf';
// OWN: some county's ownership lines are published (only with its names); OWNF: those counties' FIPS; BOUNDS: the counties with land data.
let OWN='',OWNF=new Set(),BOUNDS=null;
// MFL1: counties whose overlays file has no merged mfla areas (built before MFL1, restored, or saved offline): their open
// MFL is filled per tax parcel as before (mfl-fill-old), so no county loses its MFL fill. From the manifest's "mfla".
let MFLO=new Set();
const mflOld=()=>['all',['==',['get','cls'],'mfl-open'],['in',['slice',['to-string',['get','pid']],0,3],['literal',[...MFLO]]]];
// A parcel in a county with ownership lines (its STATEID starts with the county FIPS).
// MFL1: tax lines of open MFL parcels are drawn at a fifth of their strength, so the lines between the 40s of one tract
// fade and the tract reads as one area; its edge still shows where a non-MFL neighbor's own line runs. Only while the
// "MFL likely open" layer is on (MFL2): with it off there is no fill, so those lines draw at full strength. style() reads
// the toggle on every restyle; the toggle click resets parcel-line's opacity (parcelOp).
const mflDim=o=>off.has('mfl')?o:['case',['==',['get','cls'],'mfl-open'],o/5,o];
const parcelOp=()=>photoOn()?phOp(1):topoOn()?tpOp():['interpolate',['linear'],['zoom'],PZ,mflDim(.7),13,mflDim(1)];
const ownIn=()=>['in',['slice',['to-string',['get','pid']],0,3],['literal',[...OWNF]]];
// Every layer says its zoom range, in every style: MapLibre 5.24's setStyle keeps a layer's old minzoom / maxzoom when the new
// style gives none, so Satellite's maxzoom 10 on the main roads and town names stayed on Map, Topo and Hybrid (QA, PR 203).
const zoomed=s=>({...s,layers:s.layers.map(l=>({minzoom:0,maxzoom:24,...l}))});
// Lake names put right: [in the base map (OpenStreetMap), what the USGS calls it, longitude, latitude of its label]. Devil's Lake was renamed there in 2026; the others are misspelled, or carry the lake's size or their name twice. The DNR has
// each name as the USGS does (Dec 28, 2026; both also say plain Sissabagama Lake for the big one). Not here: a lake the two call differently, or one with two names in use.
const LAKEFIX=[["Spirit Lake","Devil's Lake",-89.7325,43.4175],["Big Sissbagama Lake","Big Sissabagama Lake",-91.5141,45.7894],["Little Sissbagama Lake","Little Sissabagama Lake",-91.5183,45.7652],["Midred Lake","Mildred Lake",-89.5372,45.6756],
  ["Scatterd Rice Lake","Scattered Rice Lake",-88.6847,45.5721],["Upper Gesham Lake","Upper Gresham Lake",-89.7277,46.0689],["Auororaville Millpond","Auroraville Millpond",-89.0103,44.0552],["McClain Lake","McLain Lake",-91.9497,46.0484],
  ["Pesabic Lake","Lake Pesobic",-89.6801,45.2125],["Bucks Lake 7.7","Bucks Lake",-91.4488,45.577],["Mondeaux Flowage 24","Mondeaux Flowage",-90.4355,45.3064],["Potter Flowage 58","Potter Flowage",-90.5196,44.2919],["Lower Eau Claire Lake 55","Lower Eau Claire Lake",-91.567,46.26],["Marsh-Miller Lake;Marsh-Miller Lake 16","Marsh-Miller Lake",-91.387,45.1539]];
function style(){
  if(PLAIN)return plainStyle();
  const C=pal(),vis=k=>({visibility:off.has(k)?'none':'visible'}),
    name=['coalesce',['get','name:en'],['get','name']],
    // LM7, LM8: a lake whose name is wrong in the base map (LAKEFIX), by that exact name and its place.
    lake=['case',...LAKEFIX.flatMap(([a,b,x,y])=>[['all',['==',name,a],['within',{type:'Polygon',coordinates:[[[x-.0125,y-.0125],[x+.0125,y-.0125],[x+.0125,y+.0125],[x-.0125,y+.0125],[x-.0125,y-.0125]]]}]],b]),name],
    kindIs=(...k)=>['in',['get','kind'],['literal',k]],
    // Land = light fills with no outline at all (fill-antialias off): DNR, BCPL and county forest come as 40-acre pieces,
    // and any outline (line layer or the fill's own antialiased edge) draws their grid and the tile edges (QA M6, owner Dec 2).
    noEdge={'fill-antialias':false,'fill-outline-color':'rgba(0,0,0,0)'},
    land=(id,src,key,col)=>[{id:id+'-fill',type:'fill',source:'ov','source-layer':src,layout:vis(key),paint:{'fill-color':col,'fill-opacity':night()?.16:.24,...noEdge}}],
    lbl=(size)=>({'text-font':['noto-regular'],'text-size':size}),
    // WL1: how early a water is named (the base map's own min_zoom: 7 the Great Lakes, 10 Lake Winnebago, 16 a pond).
    wmz=['coalesce',['get','min_zoom'],16],
    txt={'text-color':C.text,'text-halo-color':C.halo,'text-halo-width':1.6},
    riv=(g,x)=>({type:'symbol',source:'riv',minzoom:9,filter:['==',['geometry-type'],g],layout:{...lbl(['get','s']),'text-field':['get','t'],'text-letter-spacing':['case',['==',['get','c'],1],.01,.04],'text-padding':4,'symbol-sort-key':['get','c'],...x},paint:{...txt,'text-color':C.wtext}}),
    // Every county file through one source per kind (wiTile): overlays from z7, ownership lines from PZ, all to z15.
    vec=(k,min)=>({type:'vector',tiles:[tileUrl(k)],minzoom:min,maxzoom:TILEZ,...(BOUNDS?{bounds:BOUNDS}:{})});
  return zoomed(satStyle({version:8,glyphs:GLYPHS,
    sources:{base:vec('base',0),ov:vec('ov',7),lines:{type:'geojson',data:LINES},riv:{type:'geojson',data:RIV,buffer:256},...demSrc(),...ctrSrc(),...(CWD?{cwd:{type:'geojson',data:cwdGeo()}}:{}),...markSrc(),
      ...(OWN?{own:vec('own',PZ),ownlbl:{type:'geojson',data:lblTurned(),buffer:256}}:{})},
    layers:[
      {id:'bg',type:'background',paint:{'background-color':C.bg}},
      {id:'earth',type:'fill',source:'base','source-layer':'earth',paint:{'fill-color':C.earth}},
      {id:'landcover',type:'fill',source:'base','source-layer':'landcover',filter:kindIs('forest','wood'),paint:{'fill-color':C.forest}},
      {id:'landuse',type:'fill',source:'base','source-layer':'landuse',filter:kindIs('forest','wood','nature_reserve','park','protected_area'),paint:{'fill-color':C.forest,'fill-opacity':.6}},
      // Topo (LY4): hillshade from our own DEM over the land fills, under water, land and lines.
      ...demLayer(C),
      {id:'water',type:'fill',source:'base','source-layer':'water',filter:['==',['geometry-type'],'Polygon'],paint:{'fill-color':C.water}},
      {id:'water-edge',type:'line',source:'base','source-layer':'water',filter:['==',['geometry-type'],'Polygon'],paint:{'line-color':C.waterEdge,'line-width':1}},
      {id:'water-line',type:'line',source:'base','source-layer':'water',filter:['==',['geometry-type'],'LineString'],paint:{'line-color':C.waterEdge,'line-width':['interpolate',['linear'],['zoom'],10,.6,15,2]}},
      // LY6: satStyle puts the aerial photos here (Satellite, Hybrid), over the base map's ground and under every land layer.
      ...land('dnr','dnr','dnr',C.dnr),...land('bcpl','bcpl','dnr',C.dnr),...land('cfl','cfl','cfl',C.cfl),
      ...land('fed','fed','fed',C.fed),...land('vpa','vpa','vpa',C.vpa),
      // MFL likely open: one fill per tract from the merged mfla layer (MFL1: a fill per tax parcel read as scattered 40-acre squares).
      {id:'mfl-fill',type:'fill',source:'ov','source-layer':'mfla',layout:vis('mfl'),paint:{'fill-color':C.mfl,'fill-opacity':night()?.2:.3,...noEdge}},
      ...(MFLO.size?[{id:'mfl-fill-old',type:'fill',source:'ov','source-layer':'parcel',filter:mflOld(),layout:vis('mfl'),paint:{'fill-color':C.mfl,'fill-opacity':night()?.2:.3,...noEdge}}]:[]),
      // Closed / restricted areas: hatched fill, no outline (the outline shows only when tapped, hl-closed). Not the areas that close no hunting (hatched).
      {id:'closed-fill',type:'fill',source:'ov','source-layer':'closed',filter:hatched(),layout:vis('closed'),paint:{'fill-pattern':'hatch-'+(night()?'night':'day'),...noEdge}},
      // LY10: contour lines (Topo only) over the land fills, under roads, parcels and labels.
      ...ctrLayers(C),
      {id:'roads-case',type:'line',source:'base','source-layer':'roads',filter:kindIs('highway','major_road'),layout:{'line-cap':'round','line-join':'round'},paint:{'line-color':C.roadCase,'line-width':['interpolate',['linear'],['zoom'],9,2,15,9]}},
      {id:'roads-minor',type:'line',source:'base','source-layer':'roads',filter:kindIs('minor_road','other'),minzoom:11,layout:{'line-cap':'round'},paint:{'line-color':C.road,'line-width':['interpolate',['linear'],['zoom'],11,1,15,5]}},
      {id:'roads-path',type:'line',source:'base','source-layer':'roads',filter:kindIs('path','rail'),minzoom:12,paint:{'line-color':C.path,'line-width':1,'line-dasharray':[3,2]}},
      {id:'roads',type:'line',source:'base','source-layer':'roads',filter:kindIs('highway','major_road'),layout:{'line-cap':'round','line-join':'round'},paint:{'line-color':C.road,'line-width':['interpolate',['linear'],['zoom'],9,1,15,6]}},
      {id:'boundaries',type:'line',source:'base','source-layer':'boundaries',paint:{'line-color':C.boundary,'line-width':1,'line-dasharray':[4,2]}},
      // Tax parcels: the property lines in every county without ownership lines (from PZ, full strength); in a county with
      // them (OWNF) only a faint line from TAXZ (no 40-acre grid). Split by the STATEID's FIPS prefix (QA MB-C2).
      {id:'parcel-line',type:'line',source:'ov','source-layer':'parcel',filter:['!',ownIn()],minzoom:PZ,layout:vis('parcel'),paint:{'line-color':C.parcel,'line-opacity':parcelOp(),'line-width':['interpolate',['linear'],['zoom'],PZ,.6,13,1.1,16,2]}},
      ...(OWN?[{id:'parcel-tax-line',type:'line',source:'ov','source-layer':'parcel',filter:ownIn(),minzoom:TAXZ,layout:vis('parcel'),paint:{'line-color':C.parcel,'line-opacity':.4,'line-width':['interpolate',['linear'],['zoom'],TAXZ,.6,17,1]}}]:[]),
      ...(OWN?[{id:'own-line',type:'line',source:'own','source-layer':'own',minzoom:PZ,filter:['>',['get','o'],0],layout:vis('parcel'),paint:{'line-color':C.parcel,'line-opacity':['interpolate',['linear'],['zoom'],PZ,.7,13,1],'line-width':['interpolate',['linear'],['zoom'],PZ,.6,13,1.1,16,2]}}]:[]),
      // Northern/Southern Area line (solid) and the zone lines at whole degrees west (dashed), like the home mini map (QA M7).
      {id:'county-line',type:'line',source:'lines',filter:['==',['get','k'],'county'],paint:{'line-color':C.county,'line-width':['interpolate',['linear'],['zoom'],8,1,15,2]}},
      {id:'area-line',type:'line',source:'lines',filter:['==',['get','k'],'area'],paint:{'line-color':C.text,'line-width':2.5,'line-opacity':.8}},
      {id:'zone-line',type:'line',source:'lines',filter:['==',['get','k'],'zone'],paint:{'line-color':C.mute,'line-width':1.5,'line-dasharray':[6,4]}},
      {id:'dmu-line',type:'line',source:'ov','source-layer':'dmu',layout:vis('dmu'),paint:{'line-color':C.dmu,'line-width':2.5,'line-dasharray':[4,3]}},
      // The tapped block's outline (MP1): a dark line on a light edge (hlc), so it reads on the map and on the photos; orange is the pin's and the main button's.
      // Dashed for a unit (a DNR property, a county forest), outlined only where there is no parcel.
      ...Object.entries(HL).filter(([k])=>k!=='own').flatMap(([k,h])=>hlPair({id:'hl-'+k,type:'line',source:'ov','source-layer':h[0],filter:hlFilter(h),layout:{'line-join':'round'},paint:{'line-color':C.hl,'line-width':2.4,...(k==='parcel'?{}:{'line-dasharray':[3,1.5]})}},C)),
      // The tapped property (mb21): one solid outline around the whole ownership shape, drawn from the own tiles filtered by
      // its shape number o, so every tile piece of it joins up (a line layer: tile clip edges sit outside the tile and don't
      // show). It replaces the tax-parcel outline (tapHL); its hit layer finds the shape number.
      ...(OWN?[...hlPair({id:'hl-own',type:'line',source:'own','source-layer':'own',filter:hlFilter(HL.own),layout:{'line-join':'round'},paint:{'line-color':C.hl,'line-width':2.4}},C),
        {id:'hit-own',type:'fill',source:'own','source-layer':'own',paint:{'fill-opacity':0}}]:[]),
      // Invisible hit layers (opacity 0, never switched off): what a tap reads, see HIT.
      ...[['parcel','parcel'],['closed','closed'],['dnr','dnr'],['bcpl','bcpl'],['cfl','cfl'],['fed','fed'],['vpa','vpa'],['dmu','dmu'],['grant','grant']].map(([k,sl])=>({id:'hit-'+k,type:'fill',source:'ov','source-layer':sl,paint:{'fill-opacity':0}})),
      {id:'hit-mfl',type:'circle',source:'ov','source-layer':'mfl',paint:{'circle-radius':14,'circle-opacity':0}},
      {id:'mfl-pt',type:'circle',source:'ov','source-layer':'mfl',filter:['!',['has','h']],layout:vis('mfl'),paint:{'circle-color':C.mfl,'circle-radius':4,'circle-stroke-color':C.halo,'circle-stroke-width':1.5}},
      // CWD stations (IN2): sampling = a filled dot, carcass disposal = a ring (shape, not color, so night mode tells them apart).
      ...(CWD?[{id:'cwd-pt',type:'circle',source:'cwd',layout:vis('cwd'),paint:{'circle-radius':['interpolate',['linear'],['zoom'],7,4,13,7],
        'circle-color':['case',['==',['get','d'],1],C.halo,C.cwd],'circle-stroke-color':['case',['==',['get','d'],1],C.cwd,C.halo],'circle-stroke-width':['case',['==',['get','d'],1],3,2]}}]:[]),
      ...ctrLabel(C),
      {id:'road-label',type:'symbol',source:'base','source-layer':'roads',minzoom:12,filter:kindIs('highway','major_road','minor_road'),
        layout:{...lbl(12),'text-field':name,'symbol-placement':'line'},paint:{...txt,'text-color':C.street,'text-halo-width':night()?2.4:1.6}},
      // WL1: names on the water, all from the base map's tiles. Rivers and creeks once per screen, at the places water.js picks (rivNames): along a smoothed line of the river (turning
      // with it, never upside down), or level beside it where the river bends too much; lakes, flowages and ponds in the water, the largest first and in larger letters. Under every
      // other name but the streets': town, owner and deer unit names and the hunter's spots are placed first.
      {id:'river-label',...riv('LineString',{'symbol-placement':'line-center','text-max-angle':60})},
      {id:'river-side',...riv('Point',{'text-max-width':20,'text-anchor':['get','a'],'text-offset':['match',['get','a'],'left',['literal',[.7,0]],'right',['literal',[-.7,0]],['literal',[0,-.5]]]})},
      {id:'water-label',type:'symbol',source:'base','source-layer':'water',minzoom:7,filter:['all',['==',['geometry-type'],'Point'],['!',kindIs('swimming_pool','fountain')]],
        layout:{...lbl(['interpolate',['linear'],['zoom'],8,['step',wmz,14,11,12],14,['step',wmz,17,11,15,14,13]]),'text-field':lake,'text-max-width':7,'text-letter-spacing':.03,'text-padding':4,'symbol-sort-key':wmz},paint:{...txt,'text-color':C.wtext}},
      {id:'dmu-label',type:'symbol',source:'ov','source-layer':'dmu',layout:{...vis('dmu'),...lbl(13),'text-font':['noto-medium'],'text-field':['get','name'],'symbol-placement':'line','symbol-spacing':400},paint:txt},
      // Owner labels (only while names are live): uppercase text with a 2 px halo, collisions dropped (text-allow-overlap
      // off), below the town names. Text only through a text field (no HTML). OL1 (owner Dec 6, onX-like): one readable size
      // by zoom, a step bigger with room (lblSize), wrapped narrow (7 em, <= 3 lines with lblText), more padding zoomed out;
      // placed by k (owner names, then public poles, then grid points; biggest room first within each, a strip lot's floor
      // point first from z16, ownLabels); a label with room to spare (a = 1) may move above or below its point (OL1b).
      // OL4: from z16 ownLabels lays each label out itself to fit its lot (its own line breaks in t, its size s, w = LBLW16
      // so MapLibre adds no break), and the padding is LBLPAD16.
      // OL7: own-label draws the point features; own-label-axis, right below it (so placed after it), the line features: a
      // label along its lot's own axis, and every last resort, drawn along the line with the same font, spacing and padding.
      // FT5: on a map turned with the compass a name turns with its lot (it was fitted to it north up), so it never lies over a neighbor's.
      ...(OWN?[{id:'own-label-axis',type:'symbol',source:'ownlbl',minzoom:OWNZ,filter:['==',['geometry-type'],'LineString'],layout:{...vis('parcel'),'symbol-placement':'line-center','text-font':['noto-medium'],'text-size':['get','s'],
        'text-field':['get','t'],'text-transform':'uppercase','text-letter-spacing':.03,'text-line-height':1.1,'text-keep-upright':false,
        'text-padding':LBLPAD16,'text-allow-overlap':false,'text-ignore-placement':false,'symbol-sort-key':['get','k']},paint:{...txt,'text-color':C.own,'text-halo-width':2}},
      {id:'own-label',type:'symbol',source:'ownlbl',minzoom:OWNZ,filter:['==',['geometry-type'],'Point'],layout:{...vis('parcel'),'text-font':['noto-medium'],'text-size':lblSize(),
        'text-field':['get','t'],'text-transform':'uppercase','text-letter-spacing':.03,'text-max-width':['coalesce',['get','w'],7],'text-line-height':1.1,'text-rotate':['coalesce',['get','ro'],0],...(COMPASS?{'text-rotation-alignment':'map','text-pitch-alignment':'viewport'}:{}),
        'text-padding':['interpolate',['linear'],['zoom'],13,14,15,8,16,LBLPAD16],'text-allow-overlap':false,'text-ignore-placement':false,'symbol-sort-key':['get','k'],
        'text-variable-anchor-offset':['case',['==',['get','a'],1],['literal',['center',[0,0],'top',[0,0],'bottom',[0,0]]],['literal',['center',[0,0]]]]},paint:{...txt,'text-color':C.own,'text-halo-width':2}}]:[]),
      {id:'places',type:'symbol',source:'base','source-layer':'places',filter:kindIs('locality','neighbourhood'),
        layout:{'text-font':['noto-medium'],'text-size':['match',['get','kind'],'locality',15,12],'text-field':name},paint:txt},
      // FT1: the hunter's own spots, above everything (the cross-hair is HTML over the map).
      ...markLayers()]},C));
}

