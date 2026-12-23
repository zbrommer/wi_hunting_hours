// ---- river names (WL1b): each named river and creek once per screen ----
// MapLibre alone names a river only where the river itself is straight enough, so winding ones never had a name, and with a looser rule letters broke apart at the bends (qa,
// Dec 23). So the page picks the place: of all of a river in sight, the calmest stretch as long as its name, and the name follows a smoothed line there (river-label); where even
// that bends too much, or too little of the river shows, the name stands level beside it (river-side). Only from tiles already on the phone (querySourceFeatures), no request.
// A name that other names crowd out moves on to its next place, RIVTRY at most. A name that is up stays where it is while it can.
const RIVSTEP=6,RIVSM=6,RIVTRY=6,RIVTURN=20,RIVBEND=95,RIVOFF=12,CREEK=/ (?:Creek|Brook|Run|Slough|Coulee|Ditch|Branch)\b/;
let RIV={type:'FeatureCollection',features:[]},RIVK='',RIVG=0,RIVP=new Map(),RIVC=new Map(),RIVAT=new Map();
// From zoom 12 the small waters too (the base map calls a creek a river from zoom 9, so only its name tells); they have smaller letters, closer together.
const rivCreek=n=>CREEK.test(n)&&!/ River\b/.test(n),rivPx=(n,z)=>rivCreek(n)?12:Math.min(14,Math.max(12,12+(z-9)*.4)),rivLen=(n,z)=>n.length*rivPx(n,z)*(rivCreek(n)?.56:.6)+8;
// A line in screen px: one point every RIVSTEP px along it.
function rivEven(l){const o=[l[0]];let d=0;for(let i=1;i<l.length;i++){const [x0,y0]=l[i-1],[x1,y1]=l[i],s=Math.hypot(x1-x0,y1-y0);let t=RIVSTEP-d;for(;t<=s;t+=RIVSTEP)o.push([x0+(x1-x0)*t/s,y0+(y1-y0)*t/s]);d=s-(t-RIVSTEP)}return o}
// The places for one river's name, best first: at most two along the river, then the ones beside it, each clear of the ones before by more than half the name, so that what holds the middle (a saved spot) can't hold them all. ls: its lines in px, b: the px box in sight, w: the name's length, wet: is this place on open water (a creek's line runs on through a lake, and its name isn't put there; not for a slough, which is water itself), was: where it is now ([x, y, beside: a]).
function rivPlaces(ls,b,w,was,wet){const inn=p=>p[0]>=b[0]&&p[0]<=b[2]&&p[1]>=b[1]&&p[1]<=b[3],cx=(b[0]+b[2])/2,cy=(b[1]+b[3])/2,near=(p,s)=>was&&!was[2]===!s&&Math.hypot(p[0]-was[0],p[1]-was[1])<40?Math.hypot(p[0]-was[0],p[1]-was[1])-300:0,away=(p,o,d)=>Math.hypot(o.at[0]-p[0],o.at[1]-p[1])>=d,ln=[],side=[];
  for(const l of ls){if(l.length<2)continue;const e=rivEven(l);if(e.length<2)continue;
    // Beside it: over a river that runs across the screen where the name fits there, else toward the middle of the screen, so it never runs off the edge.
    for(let i=0;i<e.length;i+=2)if(inn(e[i])){const p=e[i],q=e[Math.max(0,i-3)],o=e[Math.min(e.length-1,i+3)];side.push([Math.hypot(p[0]-cx,p[1]-cy)*(near(p,1)?0:1)+near(p,1),p,Math.abs(o[0]-q[0])>Math.abs(o[1]-q[1])&&Math.abs(p[0]-cx)+w/2<=(b[2]-b[0])/2+40?'bottom':p[0]<cx?'left':'right'])}
    // The smoothed line: each point the middle of its neighbors, and how far that took it off the river.
    const m=e.map((p,i)=>{const h=Math.min(RIVSM,i,e.length-1-i);let x=0,y=0;for(let j=i-h;j<=i+h;j++){x+=e[j][0];y+=e[j][1]}return [x/(2*h+1),y/(2*h+1)]}),
      at=[0];for(let i=1;i<m.length;i++)at.push(at[i-1]+Math.hypot(m[i][0]-m[i-1][0],m[i][1]-m[i-1][1]));
    for(let i=0,j=0;i<m.length;i+=2){while(j<m.length&&at[j]-at[i]<w)j++;if(j>=m.length)break;let ok=true,off=0,a0=null,lo=0,hi=0,a=0;
      for(let q=i;q<=j&&ok;q++){if(!inn(m[q])){ok=false;break}off=Math.max(off,Math.hypot(m[q][0]-e[q][0],m[q][1]-e[q][1]));if(off>RIVOFF){ok=false;break}
        if(q>=i+3&&(q-i)%3===0){const c=Math.atan2(m[q][1]-m[q-3][1],m[q][0]-m[q-3][0])*180/Math.PI;if(a0!==null){const t=((c-a0+540)%360)-180;if(Math.abs(t)>RIVTURN)ok=false;a+=t;lo=Math.min(lo,a);hi=Math.max(hi,a)}a0=c}}
      if(!ok||hi-lo>RIVBEND)continue;const p=m[(i+j)>>1],c=(hi-lo)+off*3+Math.hypot(p[0]-cx,p[1]-cy)*.15+near(p);ln.push([c,p,m,i,j])}}
  const out=[];ln.sort((x,y)=>x[0]-y[0]);side.sort((x,y)=>x[0]-y[0]);
  for(const [,p,m,i,j] of ln)if(!out.length||away(p,out[0],w*.75)){const l=m.slice(i,j+1);if(wet&&l.some((q,k)=>(k%4===0||k===l.length-1)&&wet(q)))continue;out.push({at:p,line:l[0][0]>l[l.length-1][0]?l.reverse():l});if(out.length>1)break}
  for(const [,p,a] of side){if(out.length>=RIVTRY)break;if(out.every(o=>o.line||away(p,o,w/2+30))&&!(wet&&wet(p)))out.push({at:p,a})}
  return out}
// The names for one screen. fs: the base map's water lines, z: the zoom, v: what is in sight: its middle at [lng, lat], half its width and height in px, and the map's bearing b
// (turned with "ahead is up"), so all of it is worked out in screen px. RIVP keeps every river's places, the one its name has now first.
function rivNames(fs,z,v){const k=512*2**z/360,my=y=>-Math.log(Math.tan(Math.PI/4+y*Math.PI/360))*180/Math.PI,x0=v.at[0]*k,y0=my(v.at[1])*k,s=Math.sin(v.b*Math.PI/180),c=Math.cos(v.b*Math.PI/180),by=new Map(),b=[-v.w,-v.h,v.w,v.h],out=[],up=new Map(),
    px=([X,Y])=>{const x=X*k-x0,y=my(Y)*k-y0;return [x*c+y*s,y*c-x*s]},ll=([X,Y])=>[(X*c-Y*s+x0)/k,Math.atan(Math.sinh(-(X*s+Y*c+y0)/k*Math.PI/180))*180/Math.PI];RIVP=new Map();
  for(const f of fs){const q=f.properties||{},n=q['name:en']||q.name,g=f.geometry;if(!n||z<9||z<12&&rivCreek(n)||!g)continue;
    for(const l of g.type==='LineString'?[g.coordinates]:g.type==='MultiLineString'?g.coordinates:[]){const p=l.map(px);let a=Infinity,m=Infinity,d=-Infinity,e=-Infinity;for(const [x,y] of p){a=Math.min(a,x);d=Math.max(d,x);m=Math.min(m,y);e=Math.max(e,y)}
      if(a<=b[2]&&d>=b[0]&&m<=b[3]&&e>=b[1]){const o=by.get(n);if(o)o.push(p);else by.set(n,[p])}}}
  for(const [n,ls] of by){const was=RIVAT.get(n),at=was&&[...px(was),was[2]],P=rivPlaces(ls,b,rivLen(n,z),at,rivCreek(n)&&/ (?:Creek|Brook|Coulee|Run|Branch|Ditch)$/.test(n)&&v.wet);if(!P.length)continue;const i=at?P.findIndex(q=>!q.a===!at[2]&&Math.hypot(q.at[0]-at[0],q.at[1]-at[1])<40):0;if(i>0)P.unshift(...P.splice(i,1));
    RIVP.set(n,P.map(p=>({at:ll(p.at),f:{type:'Feature',properties:{t:n,s:rivPx(n,z),c:rivCreek(n)?1:0,...(p.a?{a:p.a}:{})},geometry:p.line?{type:'LineString',coordinates:p.line.map(ll)}:{type:'Point',coordinates:ll(p.at)}}})));
    up.set(n,[...RIVP.get(n)[0].at,P[0].a]);out.push(RIVP.get(n)[0].f)}
  RIVAT=up;return {type:'FeatureCollection',features:out}}
// Is a layer of names on the map at this zoom? Satellite and Hybrid leave the base map's names out up close, and a switched off layer has none: then nothing can be said about room.
const lblOn=(id,z)=>{const l=map.getLayer(id);return !!l&&z>=(l.minzoom||0)&&z<(l.maxzoom||25)&&map.getLayoutProperty(id,'visibility')!=='none'};
// Once the base map is in (at moveend, and again at the idle after it, because a jump ends before its tiles are here; RIVG: also when more of it comes later): the names for this screen. Then, once they are drawn, each one that
// found no room goes to its next place; the ones that are up don't move.
function rivDraw(ev){const s=map&&map.getSource('riv');if(!s||!map.isSourceLoaded('base'))return;const z=map.getZoom();if(!lblOn('river-label',z))return;
  const m=map.getContainer(),q=sightPx()||[0,0,m.clientWidth,m.clientHeight],o=map.unproject([(q[0]+q[2])/2,(q[1]+q[3])/2]),v={at:[o.lng,o.lat],w:(q[2]-q[0])/2,h:(q[3]-q[1])/2,b:map.getBearing(),wet:map.getLayer('water')&&(([x,y])=>map.queryRenderedFeatures([(q[0]+q[2])/2+x,(q[1]+q[3])/2+y],{layers:['water']}).length>0)},k=[...v.at,v.w,v.h,v.b,z].map(x=>x.toFixed(5)).join()+TOPO+RIVG;
  try{if(k===RIVK){if(!map.isSourceLoaded('riv'))return;const on=new Set(map.queryRenderedFeatures({layers:['river-label','river-side']}).map(f=>f.properties.t));let ch=false;
      RIV={...RIV,features:RIV.features.map(f=>{const n=f.properties.t,i=(RIVC.get(n)||0)+1,p=!on.has(n)&&(RIVP.get(n)||[])[i];if(!p)return f;ch=true;RIVC.set(n,i);RIVAT.set(n,[...p.at,p.f.properties.a]);return p.f})};if(ch)s.setData(RIV);return}
    RIVK=ev&&ev.type==='moveend'?'':k;RIVC=new Map();RIV=rivNames(map.querySourceFeatures('base',{sourceLayer:'water',filter:['all',['==',['geometry-type'],'LineString'],['has','name']]}),z,v);s.setData(RIV)}
  catch(e){RIVK=k;console.warn('River names: not drawn ('+(e&&e.name||'Error')+')')}}
