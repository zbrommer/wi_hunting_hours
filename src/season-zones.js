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
