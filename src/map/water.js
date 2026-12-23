// ---- river names (WL1b): each named river and creek once per screen ----
// MapLibre alone names a river only where the river itself is straight enough, so winding ones never had a name, and with a looser rule letters broke apart at the bends (qa,
// Dec 23). So the page picks the place: of all of a river in sight, the calmest stretch as long as its name, and the name follows a smoothed line there (river-label); where even
// that bends too much, or too little of the river shows, the name stands level beside it (river-side). Only from tiles already on the phone (querySourceFeatures), no request.
// A name that other names crowd out moves on to its next place, RIVTRY at most. A name that is up stays where it is while it can.
const RIVSTEP=6,RIVSM=6,RIVTRY=4,RIVTURN=20,RIVBEND=95,RIVOFF=12,CREEK=/ (?:Creek|Brook|Run|Slough|Coulee|Ditch|Branch)\b/;
let RIV={type:'FeatureCollection',features:[]},RIVK='',RIVN=new Map(),RIVC=new Map(),RIVAT=new Map();
// From zoom 12 the small waters too (the base map calls a creek a river from zoom 9, so only its name tells); they have smaller letters, closer together.
const rivCreek=n=>CREEK.test(n)&&!/ River\b/.test(n),rivPx=(n,z)=>rivCreek(n)?12:Math.min(14,Math.max(12,12+(z-9)*.4)),rivLen=(n,z)=>n.length*rivPx(n,z)*(rivCreek(n)?.56:.6)+8;
// A line in screen px: one point every RIVSTEP px along it.
function rivEven(l){const o=[l[0]];let d=0;for(let i=1;i<l.length;i++){const [x0,y0]=l[i-1],[x1,y1]=l[i],s=Math.hypot(x1-x0,y1-y0);let t=RIVSTEP-d;for(;t<=s;t+=RIVSTEP)o.push([x0+(x1-x0)*t/s,y0+(y1-y0)*t/s]);d=s-(t-RIVSTEP)}return o}
// The places for one river's name, best first: at most one along the river, then up to three beside it. ls: its lines in px, b: the px box in sight, w: the name's length, was: where it is now.
function rivPlaces(ls,b,w,was){const inn=p=>p[0]>=b[0]&&p[0]<=b[2]&&p[1]>=b[1]&&p[1]<=b[3],cx=(b[0]+b[2])/2,cy=(b[1]+b[3])/2,near=p=>was&&Math.hypot(p[0]-was[0],p[1]-was[1])<40?-80:0;let best=null;const side=[];
  for(const l of ls){if(l.length<2)continue;const e=rivEven(l);if(e.length<2)continue;
    // Beside it: over a river that runs across the screen where the name fits there, else toward the middle of the screen, so it never runs off the edge.
    for(let i=0;i<e.length;i+=2)if(inn(e[i])){const p=e[i],q=e[Math.max(0,i-3)],o=e[Math.min(e.length-1,i+3)];side.push([Math.hypot(p[0]-cx,p[1]-cy)+near(p),p,Math.abs(o[0]-q[0])>Math.abs(o[1]-q[1])&&Math.abs(p[0]-cx)+w/2<=(b[2]-b[0])/2+40?'bottom':p[0]<cx?'left':'right'])}
    // The smoothed line: each point the middle of its neighbors, and how far that took it off the river.
    const m=e.map((p,i)=>{const h=Math.min(RIVSM,i,e.length-1-i);let x=0,y=0;for(let j=i-h;j<=i+h;j++){x+=e[j][0];y+=e[j][1]}return [x/(2*h+1),y/(2*h+1)]}),
      at=[0];for(let i=1;i<m.length;i++)at.push(at[i-1]+Math.hypot(m[i][0]-m[i-1][0],m[i][1]-m[i-1][1]));
    for(let i=0,j=0;i<m.length;i+=2){while(j<m.length&&at[j]-at[i]<w)j++;if(j>=m.length)break;let ok=true,off=0,a0=null,lo=0,hi=0,a=0;
      for(let q=i;q<=j&&ok;q++){if(!inn(m[q])){ok=false;break}off=Math.max(off,Math.hypot(m[q][0]-e[q][0],m[q][1]-e[q][1]));if(off>RIVOFF){ok=false;break}
        if(q>=i+3&&(q-i)%3===0){const c=Math.atan2(m[q][1]-m[q-3][1],m[q][0]-m[q-3][0])*180/Math.PI;if(a0!==null){const t=((c-a0+540)%360)-180;if(Math.abs(t)>RIVTURN)ok=false;a+=t;lo=Math.min(lo,a);hi=Math.max(hi,a)}a0=c}}
      if(!ok||hi-lo>RIVBEND)continue;const p=m[(i+j)>>1],c=(hi-lo)+off*3+Math.hypot(p[0]-cx,p[1]-cy)*.15+near(p);if(!best||c<best[0])best=[c,p,m.slice(i,j+1)]}}
  const out=best?[{at:best[1],line:best[2][0][0]>best[2][best[2].length-1][0]?best[2].reverse():best[2]}]:[];side.sort((x,y)=>x[0]-y[0]);
  for(const [,p,a] of side){if(out.length>=RIVTRY)break;if(!out.some(o=>!o.line&&Math.hypot(o.at[0]-p[0],o.at[1]-p[1])<70))out.push({at:p,a})}
  return out}
// The names for one screen. fs: the base map's water lines, z: the zoom, v: [west, south, east, north] in sight.
function rivNames(fs,z,v){const k=512*2**z/360,my=y=>-Math.log(Math.tan(Math.PI/4+y*Math.PI/360))*180/Math.PI,px=([x,y])=>[x*k,my(y)*k],ll=([x,y])=>[x/k,Math.atan(Math.sinh(-y/k*Math.PI/180))*180/Math.PI],by=new Map(),
    [x0,y1]=px([Math.min(v[0],v[2]),Math.min(v[1],v[3])]),[x1,y0]=px([Math.max(v[0],v[2]),Math.max(v[1],v[3])]),b=[x0,y0,x1,y1],out=[],up=new Map();
  for(const f of fs){const q=f.properties||{},n=q['name:en']||q.name,g=f.geometry;if(!n||z<9||z<12&&rivCreek(n)||!g)continue;
    for(const l of g.type==='LineString'?[g.coordinates]:g.type==='MultiLineString'?g.coordinates:[]){const p=l.map(px);let a=Infinity,c=Infinity,d=-Infinity,e=-Infinity;for(const [x,y] of p){a=Math.min(a,x);d=Math.max(d,x);c=Math.min(c,y);e=Math.max(e,y)}
      if(a<=x1&&d>=x0&&c<=y1&&e>=y0){const o=by.get(n);if(o)o.push(p);else by.set(n,[p])}}}
  for(const [n,ls] of by){const was=RIVAT.get(n),at=was&&px(was),P=rivPlaces(ls,b,rivLen(n,z),at),i=RIVN.has(n)?RIVN.get(n)%P.length:Math.max(0,at?P.findIndex(q=>Math.hypot(q.at[0]-at[0],q.at[1]-at[1])<40):0),p=P[i];if(!p)continue;up.set(n,ll(p.at));
    out.push({type:'Feature',properties:{t:n,s:rivPx(n,z),c:rivCreek(n)?1:0,m:P.length,i,...(p.a?{a:p.a}:{})},geometry:p.line?{type:'LineString',coordinates:p.line.map(ll)}:{type:'Point',coordinates:ll(p.at)}})}
  RIVAT=up;return {type:'FeatureCollection',features:out}}
// Once the base map is in (moveend, idle): the names for this screen; then, once they are drawn, the ones that found no room try their next place.
function rivDraw(){const s=map&&map.getSource('riv');if(!s||!map.isSourceLoaded('base'))return;const z=map.getZoom(),B=map.getBounds(),v=lblSight()||[B.getWest(),B.getSouth(),B.getEast(),B.getNorth()],k=[...v,z].map(x=>x.toFixed(5)).join();
  try{if(k!==RIVK){RIVN=new Map();RIVC=new Map()}
    else{if(!map.isSourceLoaded('riv'))return;const on=new Set(map.queryRenderedFeatures({layers:['river-label','river-side']}).map(f=>f.properties.t)),no=RIV.features.filter(f=>!on.has(f.properties.t)&&(RIVC.get(f.properties.t)||0)<f.properties.m-1);
      if(!no.length)return;for(const {properties:q} of RIV.features)RIVN.set(q.t,q.i);for(const {properties:q} of no){RIVN.set(q.t,q.i+1);RIVC.set(q.t,(RIVC.get(q.t)||0)+1)}}
    RIVK=k;RIV=z<9?{type:'FeatureCollection',features:[]}:rivNames(map.querySourceFeatures('base',{sourceLayer:'water',filter:['all',['==',['geometry-type'],'LineString'],['has','name']]}),z,v);s.setData(RIV)}
  catch(e){RIVK=k;console.warn('River names: not drawn ('+(e&&e.name||'Error')+')')}}
