// Which seasons are open, for the hours page and /seasons/ (OPEN1): home_src() in build.py and seasons_page() in site_pages.py paste this file in, so
// "In season", the full list and its number can't disagree. It reads the page's SEASONS, PLACES, COUNTIES, NORTH, place, region, zone, kind, get and
// mine, and the spot of this visit (spotPt, spotExact, spotKm); `which` = the rows a list is about, the hunt's own (mine) unless it says so.
// "In season" (OU1), above the openers whenever anything is open (an opener close by never hides it, OU1b): 3 rows
// whose table dates span today, then a line saying the list isn't complete (the table doesn't hold every season). Order (OU1c):
// statewide deer seasons, other statewide seasons (a zone row that applies at the hunter's spot counts as one, IN5), then those
// with a limit (a zone, metro units), so a limited one never pushes out a statewide one; within each, those that opened today, then the one that closes first. Three kinds are kept even past
// 3 rows: both sides of a zone line close to the spot; a deer season (metro gun; an antlerless-only hunt, which the other deer rows point at) and any season on its opening day. A longer season for some units that doesn't fit, "X (extended)", is told on
// X's row. A season joins when its first day's hours start (at 9:00 AM for opens_9am) and leaves when its last day's hours end. Only
// published rows: "open" is never said of a date the DNR hasn't published. The zone rows of one season that close together
// share a line naming each zone, or no zone at all when they make up the whole state: WHOLE, by hand, because the table leaves out
// zones that closed earlier (the Northern duck zone), so "every zone in the table" isn't every zone. On the days of an
// antlerless-only hunt (its first morning too) the other deer seasons say so: no bucks where it is held (DNR season dates, note under archery).
const WHOLE={'Cottontail rabbit':['DNR’s Northern rabbit zone only','DNR’s Southern rabbit zone only'],Raccoon:['Wisconsin residents','Nonresidents']};
// A season's hours on a day, from its own chart; one with no set hours (coyote) has the whole day.
const hoursOf=(r,iso)=>{if(r.hours==='none')return [0,1440];const was=kind;kind=r.kind;try{return get(iso)}finally{kind=was}};
const opensAt=r=>r.opens_9am?540:hoursOf(r,r.open)?.[0],begun=(r,now)=>r.open<now.iso||r.open===now.iso&&opensAt(r)!=null&&now.min>=opensAt(r);
function openNow(now,which=mine){
  const by=new Map(),al=r=>/antlerless-only/i.test(r.season),deer=r=>/\bdeer\b/.test(r.season);let noBuck=false;
  for(const r of hereRows(now.iso,which)){const c=hoursOf(r,now.iso)?.[1];if(r.status==='published'&&r.open<=now.iso&&(r.close>now.iso||r.close===now.iso&&(c==null||now.min<c))){
    if(al(r))noBuck=true;if(!begun(r,now))continue;
    const k=[r.season,r.close,WHOLE[r.season]||/ only$/.test(r.label)||r.label].join('|'),o=by.get(k),fresh=r.open===now.iso,nine=fresh&&r.opens_9am?[r.label]:[];o?(o.label.push(r.label),o.nine.push(...nine),o.fresh=fresh):by.set(k,{...r,fresh,nine,label:[r.label]})}}
  const L=[...by.values()];
  for(const r of L){r.where=WHOLE[r.season]?.every(x=>r.label.includes(x))?'':r.label.map((x,i)=>i<r.label.length-1?x.replace(/ only$/,''):x).join(' and ');r.rank=r.where&&!r.yours?2:deer(r)?0:1}
  L.sort((a,b)=>a.rank-b.rank||b.fresh-a.fresh||(a.close<b.close?-1:a.close>b.close?1:0));
  const longer=(x,r)=>x.season.startsWith(r.season+' (')&&x.close>r.close;
  L.forEach((r,i)=>r.top=i<3||(deer(r)||r.fresh||r.near)&&!L.some(b=>b.top&&longer(r,b)));
  for(const r of L)r.longer=L.find(x=>!x.top&&longer(x,r));
  if(noBuck)for(const r of L)if(deer(r)&&!al(r))r.buck='No bucks where an antlerless-only hunt is open';
  return L;
}
// The rows of every hunt, for the full list: openList is what /seasons/ shows, one entry a season with its zones, units and periods in it, and how
// many it has is the number of seasons open.
const every=r=>!r.region||first||r.region===region;
function openList(now){const by=new Map();
  for(const r of openNow(now,every)){const k=r.season.replace(/ \((extended|metro)\)$/,'');by.has(k)?by.get(k).push(r):by.set(k,[r])}
  return [...by].map(([name,rows])=>({name,rows}))}
// The saved town's own row, and whether a zone line (its degree) or the area line runs between the town and the middle of its ZIP area (TC1): then the
// hours can be a few minutes off on the other side. A zone line only within reach of the town, as when it is picked (foundAt), unless this phone still
// has the hours of the ZIP area (src/site/moved.js couldn't write). null for any other spot.
const fits=p=>zoneFor(p[3])===zone&&NORTH.has(p[1])===(region==='N'),pickedTown=()=>PLACES.find(p=>p[0]===place&&fits(p));
function townOff(){const own=pickedTown(),p=own||PLACES.find(p=>p[0]===place&&fits(otherAt(p)));if(!p)return null;
  const o=otherAt(p),l=Math.floor(Math.max(p[3],o[3]));return {line:zoneFor(p[3])!==zoneFor(o[3])&&(!own||!p[9]||Math.abs(p[3]-l)<.06)&&l,area:NORTH.has(p[1])!==NORTH.has(o[1])}}
// The worker's copy of a page (sw.js writes the day into it), over 30 days old: its dates may be out of date. The hours are not.
function keptSay(kept){
  const kd=new Date(kept),ky=d=>d.toLocaleDateString('en-US',{timeZone:'America/Chicago',year:'numeric'});
  return kept>0&&Date.now()-kept>30*864e5?`Saved on this device ${kd.toLocaleDateString('en-US',{timeZone:'America/Chicago',month:'short',day:'numeric',...(ky(kd)===ky(new Date())?{}:{year:'numeric'})})}. Season dates may have changed since.`:''}
// The spot this phone keeps, as the hours page saved it: [region, zone, place, first]; first = none yet, so it is the example's.
function keptSpot(){try{const z=localStorage.getItem('wiZone');if(/^[A-F]$/.test(z))return [localStorage.getItem('wiRegion')==='S'?'S':'N',z,localStorage.getItem('wiPlace')||'',false]}catch(e){}
  return ['N','E','',true]}
// What opens next beside what is open now: within 30 days, else only the next one, with any that open the same day.
function nextUp(now,on,which=mine){const next=hereRows(now.iso,which).filter(r=>r.open>=now.iso&&!(r.status==='published'&&begun(r,now)));
  return on.length?next.filter(r=>r.open<=addDays(now.iso,30)||r.open===next[0].open):next}
// IN5: which seasons apply at the hunter's own spot. ZL (data/season-zones.json, tools/make_season_zones.py) holds the lines between the
// DNR's zones, per set [zone on the left, zone on the right, points, 1 = only tells sides: the state's border, the same zone on both]; the goose set does for ducks too. Points
// are steps of 0.0001 degree. A spot's zone is the side it is on of the nearest line. All of it on the phone: nothing is sent or stored.
const ZL=__ZONES__,ZWORD={N:'North',S:'South',M:'Mississippi River',A:'A',B:'B'},zmemo={};
// Counties on Lake Michigan or Green Bay, for the Open Water duck zone (its edge is 500 feet off the shore, so it is told in words).
const LAKECO=new Set(['Marinette','Oconto','Brown','Door','Kewaunee','Manitowoc','Sheboygan','Ozaukee','Milwaukee','Racine','Kenosha']);
const zlines=k=>zmemo[k]=zmemo[k]||ZL[k].map(([l,r,v,side])=>{const P=[];for(let i=0,x=0,y=0;i<v.length;i+=2)P.push((x+=v[i])*.71e-4,(y+=v[i+1])*1e-4);return [l,r,P,side]});
// Where the hunter is: an exact spot of this session or saved coordinates (km = how far off it may be, 0.3 at least), else the saved
// town, or for "Near <town>" a spot somewhere around it. null when only an area and a zone were picked, the
// town isn't in them, or the spot was a rough one ("Around <town>").
function spotFor(){
  if(spotPt&&spotExact)return {at:[spotPt],km:spotKm};
  const q=/^(\d{2}\.\d{4}), -(\d{2}\.\d{4})$/.exec(place);if(q)return zoneFor(+q[2])===zone?{at:[[+q[1],+q[2]]],km:.3}:null;
  // "Near <town>" was the town with the nearest ZIP area before Dec 2026 and is the nearest town since, so a saved one may be around either.
  // A town picked by name whose hours moved with the switch goes by the town itself, or by its ZIP area while this phone still has those hours; every other town by its ZIP area, as its list always did.
  const n=place.replace(/^Near /,''),all=PLACES.filter(p=>p[0]===n),own=p=>[p[2],p[3],p[1]],now=all.filter(fits),
    at=n===place?now.length?now.map(p=>p[9]&&fits(otherAt(p))?[...own(otherAt(p)),1]:own(p)):all.map(otherAt).filter(fits).map(p=>[...own(p),1]):all.flatMap(p=>{const t=otherAt(p);return t===p?[own(p)]:[own(p),[...own(t),1]]});
  return at.length?{at,km:5,town:n}:null}
// The zones of a set the spot may be in: its own, and those across every line within km. A town reaches 3 miles, and as far as it is the
// nearest town (every spot kept as "Near <town>" is in there; 0.014 degree, 1 mile, to spare).
const townsBy=(s,la,lo,other)=>s.town?(other?PLACES.map(otherAt):PLACES).filter(p=>Math.hypot(p[2]-la,(p[3]-lo)*.71)<1.2):[];
// How far along a piece of line (from ax,ay by dx,dy) the point nearest to x,y is, and whether the spot may reach the piece (d = how far it is).
const along=(x,y,ax,ay,dx,dy)=>{const L=dx*dx+dy*dy;return L?Math.max(0,Math.min(1,((x-ax)*dx+(y-ay)*dy)/L)):0};
function reach(s,near,x,y,ax,ay,dx,dy,d){
  if(d*111.2<=s.km)return true;
  if(s.town&&d<.6)for(let u=0,n=Math.ceil(Math.hypot(dx,dy)/.004)||1;u<=n;u++){const sx=ax+dx*u/n,sy=ay+dy*u/n,a=Math.hypot(sx-x,sy-y);if(near.every(p=>a<=Math.hypot(sy-p[2],sx+p[3]*.71)+.014))return true}
  return false}
// Whether the spot may be in a county that `has` says yes to, or within reach of one (key: its name in the memo).
function countyNear(s,k,has){const key=k+s.at+s.km;if(key in zmemo)return zmemo[key];
  return zmemo[key]=s.at.some(([la,lo,co,other])=>{co=co||countyAt(la,lo);if(!co||has(co))return true;const x=-lo*.71,near=townsBy(s,la,lo,other);
    return coShapes().C.some(([n,R])=>has(n)&&R.some(P=>P.some((b,i)=>{if(!i)return false;const ax=P[i-1][0]*.71,ay=P[i-1][1],dx=b[0]*.71-ax,dy=b[1]-ay,t=along(x,la,ax,ay,dx,dy);
      return reach(s,near,x,la,ax,ay,dx,dy,Math.hypot(x-ax-t*dx,la-ay-t*dy))})))})}
// The shore of Lake Michigan and Green Bay, in pieces [x, y, dx, dy]: the outer edge of the counties on it, without the Illinois line and the Menominee River.
const shore=()=>zmemo.shore=zmemo.shore||(()=>{const n={},own=[],S=[];
  for(const [c,R] of COUNTIES.c)for(const i of R.flat()){const j=i<0?~i:i;n[j]=(n[j]||0)+1;if(LAKECO.has(c))own.push([j,c])}
  for(const [j,c] of own)if(n[j]<2){const a=COUNTIES.a[j];for(let i=2,x=a[0],y=a[1];i<a.length;i+=2){if(y>=42500&&(c!=='Marinette'||y<=45100))S.push([x*.71e-3,y/1e3,a[i]*.71e-3,a[i+1]/1e3]);x+=a[i];y+=a[i+1]}}
  return S})();
// The Open Water duck zone: in or by a county on the lake, and there a spot within 10 miles of the shore, on land or water, a town within 15 (so a spot kept as its nearest town stays in: check_open1).
// In no county, so far out on the lake, it always counts. Crivitz is in a county on the bay and over 20 miles inland: not there.
const lakeAt=s=>{const key='lake'+s.at+s.km;if(key in zmemo)return zmemo[key];
  return zmemo[key]=countyNear(s,'lakeco',n=>LAKECO.has(n))&&s.at.some(([la,lo,co])=>{const x=-lo*.71,most=(s.town?25:16+s.km)/111.2;return !(co||countyAt(la,lo))||shore().some(([ax,ay,dx,dy])=>{const t=along(x,la,ax,ay,dx,dy);return Math.hypot(x-ax-t*dx,la-ay-t*dy)<=most})})};
function zonesAt(k,s){const key=k+s.at+s.km;if(zmemo[key])return zmemo[key];const out=new Set();
  for(const [la,lo,,other] of s.at){const x=-lo*.71,y=la,near=townsBy(s,la,lo,other);let bd=9,bk=1,z='';
    for(const [l,r,P,side] of zlines(k))for(let i=2;i<P.length;i+=2){const ax=P[i-2],ay=P[i-1],dx=P[i]-ax,dy=P[i+1]-ay,L=dx*dx+dy*dy,t=along(x,y,ax,ay,dx,dy),d=Math.hypot(x-ax-t*dx,y-ay-t*dy);
      if(d<bd+1e-9){// at a corner, the line that points closest to the spot decides
        const e=t<.5?1:-1,c=t===0||t===1?-e*(dx*(x-ax-t*dx)+dy*(y-ay-t*dy))/Math.sqrt(L||1):0;
        if(d<bd-1e-9||c<bk){bd=d;bk=c;z=dx*(y-ay)>dy*(x-ax)?l:r}}
      if(side||out.has(l)&&out.has(r))continue;
      if(reach(s,near,x,y,ax,ay,dx,dy,d))out.add(l).add(r)}
    out.add(z)}
  return zmemo[key]=out}
// The table's rows for the hunt type, for this spot: a row whose zone isn't here is left out, one that surely applies says "Your ... zone",
// one that may (near a line) stays as it is, with near = what the line is between. A longer season for some deer units takes the place
// of the statewide one where it applies. hid: "Your duck zone: North. No more duck dates ..." when only another zone still has dates.
let hid=[],spent=[];   // spent: the same zones by name: ['the South duck zone', 'grouse zone B']
function hereRows(iso,which=mine){
  const rows=SEASONS.filter(which),s=spotFor(),out=[],mineZ={},left={};hid=[];spent=[];if(!s)return rows;
  for(const r of rows){if(r.closed_counties&&!countyNear(s,'not'+r.closed_counties,n=>!r.closed_counties.includes(n)))continue;if(!r.zone){out.push(r.closed_counties&&!countyNear(s,'by'+r.closed_counties,n=>r.closed_counties.includes(n))?{...r,label:''}:r);continue}   // far from the closed counties, their names say nothing
    
    const [k,c]=r.zone.split(':');
    if(c==='O'){if(lakeAt(s))out.push({...r,label:'Open Water Duck Zone only: Lake Michigan and Green Bay, more than 500 feet from shore'});continue}
    const L=[...zonesAt(k==='duck'?'goose':k,s)],own=l=>k==='deer'?l.split(':')[0]:k==='duck'&&l==='M'?'S':l,hit=L.filter(l=>own(l).includes(c)),names=new Set(L.map(own));
    if(k!=='deer'&&names.size===1){mineZ[k]=ZWORD[own(L[0])];if(r.close>=iso)(left[k]=left[k]||[]).push(!!hit.length)}
    if(!hit.length)continue;
    if(hit.length<L.length){out.push({...r,near:k});continue}
    if(k!=='deer'){out.push({...r,yours:1,label:`Your ${k} zone: ${ZWORD[c]}`});continue}
    const m=new Set(L.map(l=>l.split(':')[1])),one=m.size===1&&[...m][0];
    out.push({...r,yours:1,was:r.season,season:r.season.replace(/ \((extended|metro)\)$/,''),label:c==='h'?'Held in your deer unit':one?`Runs longer in your metro unit: ${one}`:c==='m'?'Runs longer in your metro unit':'Runs longer in your deer unit'})}
  // Said of every zone here without a date left, once another zone has one: ducks over everywhere are told beside geese over only here.
  const over={};for(const k of Object.keys(mineZ).sort())if(!(left[k]||[]).includes(true))(over[mineZ[k]]=over[mineZ[k]]||[]).push(k);
  if(Object.keys(left).some(k=>!left[k].includes(true)))for(const z in over){const K=over[z],one=K.length<2;spent.push(...K.map(k=>z.length<2?`${k} zone ${z}`:`the ${z} ${k} zone`));
    hid.push(`Your ${K.join(' and ')} zone${one?'':'s'}: ${z}. No more ${K.join(' or ')} dates for ${one?'it':'them'} in our list.`)}
  return out.filter(r=>!out.some(x=>x.was&&x.was!==x.season&&r!==x&&r.season===x.season&&r.open===x.open&&r.close<=x.close))}
// Under the lists: that both sides of a line are shown (rows = those on screen), or every zone (a rough spot, opened again; only an area and a zone set), and a zone with no dates left.
function zoneNote(rows){const s=spotFor();if(!s)return first||!rows.some(r=>r.zone)?'':/^Around /.test(place)?'Your saved spot is a rough one, so dates for every zone are listed. Pick a closer spot to see only yours.':place?'':'Only an area and a zone are set, so dates for every zone are listed. Pick a town or spot to see only yours.';
  const k=new Set(rows.map(r=>r.near).filter(Boolean)),z=['duck','goose','grouse','rabbit'].filter(x=>k.has(x)),w=[z.length&&z.join(' and ')+' zone',k.has('deer')&&'deer unit'].filter(Boolean).join(' and ');
  return [w&&(s.town?`A ${w} line runs near ${s.town}, so dates for either side may be listed. Each row says which. To see only yours, use your location or pick a spot on the map.`:`Your spot is close to a ${w} line, so dates for either side may be listed. Each row says which.`),...hid].filter(Boolean).join(' ')}
// Counties (m41), decoded the first time they're needed (2× zoom or a tap): C = [name, rings of [lon, lat] (lon negative),
// bounding box, label]; lines = the borders two counties share (the state edge is the outline's job), as one path.
function coShapes(){if(coShapes.v)return coShapes.v;const n=COUNTIES.a.map(()=>0),
  A=COUNTIES.a.map(a=>{let x=a[0],y=a[1];const p=[[x/1e3,y/1e3]];for(let i=2;i<a.length;i+=2){x+=a[i];y+=a[i+1];p.push([x/1e3,y/1e3])}return p}),
  C=COUNTIES.c.map(([name,rings,l])=>{const R=rings.map(r=>r.flatMap((i,j)=>{const s=i<0?[...A[~i]].reverse():A[i];n[i<0?~i:i]++;return j?s.slice(1):s})),P=R.flat(),
    xs=P.map(p=>p[0]),ys=P.map(p=>p[1]);return[name,R,[Math.min(...xs),Math.max(...xs),Math.min(...ys),Math.max(...ys)],l]});
  return coShapes.v={C,get lines(){const pt=([a,b])=>MX(-a).toFixed(2)+','+MY(b).toFixed(2);return A.filter((a,i)=>n[i]>1).map(a=>'M'+a.map(pt).join('L')).join('')}}}
// The county a spot is in (point-in-polygon on the county shapes, even-odd), or null in the ~100 m gaps along the shore.
// coHas: is [x = −lon, lat] inside rings R (even-odd); also used to keep county names inside their county (m46).
const coHas=(R,x,lat)=>{let c=false;for(const P of R)for(let i=0,j=P.length-1;i<P.length;j=i++){const[xi,yi]=P[i],[xj,yj]=P[j];if((yi>lat)!==(yj>lat)&&x<(xj-xi)*(lat-yi)/(yj-yi)+xi)c=!c}return c};
const countyAt=(lat,lon)=>{const x=-lon;for(const[name,R,b]of coShapes().C){if(x<b[0]||x>b[1]||lat<b[2]||lat>b[3])continue;
  if(coHas(R,x,lat))return name}return null};
