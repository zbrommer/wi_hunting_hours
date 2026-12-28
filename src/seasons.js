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
// hours can be a few minutes off on the other side. null for any other spot.
const fits=p=>zoneFor(p[3])===zone&&NORTH.has(p[1])===(region==='N'),pickedTown=()=>PLACES.find(p=>p[0]===place&&fits(p));
function townOff(){const p=pickedTown()||PLACES.find(p=>p[0]===place&&fits(otherAt(p)));if(!p)return null;
  const o=otherAt(p);return {line:zoneFor(p[3])!==zoneFor(o[3])&&Math.floor(Math.max(p[3],o[3])),area:NORTH.has(p[1])!==NORTH.has(o[1])}}
// The spot this phone keeps, as the hours page saved it: [region, zone, place, first]; first = none yet, so it is the example's.
function keptSpot(){try{const z=localStorage.getItem('wiZone');if(/^[A-F]$/.test(z))return [localStorage.getItem('wiRegion')==='S'?'S':'N',z,localStorage.getItem('wiPlace')||'',false]}catch(e){}
  return ['N','E','',true]}
// What opens next beside what is open now: within 30 days, else only the next one, with any that open the same day.
function nextUp(now,on,which=mine){const next=hereRows(now.iso,which).filter(r=>r.open>=now.iso&&!(r.status==='published'&&begun(r,now)));
  return on.length?next.filter(r=>r.open<=addDays(now.iso,30)||r.open===next[0].open):next}
__ZONES_JS__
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
