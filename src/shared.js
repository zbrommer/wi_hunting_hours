// Shared by the home page (src/template.html) and the land map (src/map.html): build.py pastes this file into both
// where the page has its SHARED placeholder, inside the page's script block, so it reads that page's D, AREALINE, WIMAP,
// PLACES and kind (hunt type). Zones, Chicago time, time formatting, and the Step A spot logic: inNorth, zoneFor, hoursAt.
const ZONES=[
 {z:'A',add:0,lon:'East of 88°',N:'Door Co., Marinette',S:'Milwaukee, Kenosha, Sheboygan, Manitowoc'},
 {z:'B',add:4,lon:'88°–89°',N:'Shawano, Florence',S:'Waukesha, Fond du Lac, Oshkosh, Appleton'},
 {z:'C',add:8,lon:'89°–90°',N:'Wausau, Rhinelander, Minocqua',S:'Madison, Stevens Point, Wisconsin Rapids, Portage'},
 {z:'D',add:12,lon:'90°–91°',N:'Medford, Park Falls, Ashland',S:'Richland Center, Tomah, Black River Falls'},
 {z:'E',add:16,lon:'91°–92°',N:'Eau Claire, Chippewa Falls, Rice Lake, Menomonie',S:'La Crosse, Prairie du Chien, Alma'},
 {z:'F',add:20,lon:'West of 92°',N:'Hudson, River Falls, Superior, Siren',S:'far western Pepin Co.'}];
const chi=()=>{const p=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:'America/Chicago',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(new Date()).map(x=>[x.type,x.value]));return{iso:`${p.year}-${p.month}-${p.day}`,min:(+p.hour)*60+(+p.minute),sec:(+p.hour)*3600+(+p.minute)*60+(+p.second)}};
const fmt=m=>{let h=Math.floor(m/60),mm=m%60,ap=h>=12?'PM':'AM';h=h%12||12;return `${h}:${String(mm).padStart(2,'0')}`+`<i>${ap}</i>`};
const plain=m=>fmt(m).replace(/<i>(\w+)<\/i>/,' $1');
// Chicago UTC offset in hours at a given instant (-6 CST, -5 CDT), for countdowns that cross a DST change overnight.
// Fail-soft (IN3 review): a browser without shortOffset or a part missing reads 0 (no DST correction) and warns, never throws.
const chiOff=d=>{try{const p=new Intl.DateTimeFormat('en-US',{timeZone:'America/Chicago',timeZoneName:'shortOffset'}).formatToParts(d).find(x=>x.type==='timeZoneName'),
  n=p?+(p.value.replace('GMT','')||0):NaN;if(Number.isFinite(n))return n;console.warn('chiOff: no Chicago offset',p&&p.value)}catch(e){console.warn('chiOff',e)}return 0};
// l seconds of Chicago clock time from now, as real seconds: a DST change in between adds or drops the hour (home top bar,
// land map panel, IN3).
const realLeft=l=>l-(chiOff(new Date(Date.now()+l*1000))-chiOff(new Date()))*3600;
const hm=m=>{const h=Math.floor(m/60),mm=m%60;return (h?h+' hr ':'')+(mm||!h?mm+' min':'')};
// ISO dates (YYYY-MM-DD): n days on, and the short name "Wed, Dec 9".
const addDays=(iso,n)=>{const t=new Date(iso+'T12:00:00Z');t.setUTCDate(t.getUTCDate()+n);return t.toISOString().slice(0,10)};
const sname=iso=>new Date(iso+'T12:00:00Z').toLocaleDateString('en-US',{timeZone:'UTC',weekday:'short',month:'short',day:'numeric'});
// Early teal (DNR: sunrise to sunset, i.e. waterfowl open + 30 min; close unchanged). Early goose keeps the waterfowl hours. Uses the
// page's kind (the land map panel sets it per row, like hoursFor), or the home page's hunt: spring turkey reads the waterfowl
// chart (kind bird) but has no teal.
// TEAL = season dates confirmed in that year's DNR regulations; other years assume the usual Sept 1–9 and say to check.
const TEAL={2026:['09-01','09-09']},TEAL_USUAL=['09-01','09-09'];
const teal=iso=>{if((typeof hunt==='undefined'?kind:hunt)!=='bird')return null;const [a,b]=TEAL[iso.slice(0,4)]||TEAL_USUAL,md=iso.slice(5);return md>=a&&md<=b?(TEAL[iso.slice(0,4)]?'yes':'maybe'):null};
// Hours for any area/zone (the map's tapped spot); get() = the chosen spot's.
const hoursAt=(iso,rg,zn)=>{const [y,mo,d]=iso.split('-').map(Number);const r=D[y]?.[kind][rg][mo-1]?.[d-1];if(!r)return null;const add=ZONES.find(z=>z.z===zn).add;return [r[0]+add,r[1]+add]};
const zoneFor=lon=>lon<88?'A':lon<89?'B':lon<90?'C':lon<91?'D':lon<92?'E':'F';
// A town has two points: the middle of its ZIP area, which can be 18 miles off, and where it really is. The first fields of its PLACES row decide its
// hours (the town's own, p[9] is 1; the ZIP area's while build.py's HOURS_AT_CENTRES was off), and p[6], p[7] lead to the other: otherAt().
// townAt(): where the town really is, [name, its county there, lat, lon]: for places on a map and "Near <town>", never for hours.
const otherAt=p=>p.length>6?[p[0],p[8]||p[1],+(p[2]+p[6]/1e3).toFixed(3),+(p[3]+p[7]/1e3).toFixed(3)]:p,townAt=p=>p[9]?p:otherAt(p);
const dist2=(p,lat,lon)=>{const k=p[6]===undefined||p[9]?0:1e-3;return (p[2]+(k&&p[6]*k)-lat)**2+((p[3]+(k&&p[7]*k)-lon)*0.7)**2};
const nearest=(lat,lon)=>{let best=0,bd=1e9;PLACES.forEach((p,i)=>{const d=dist2(p,lat,lon);if(d<bd){bd=d;best=i}});return best};
// lon is degrees west (positive) everywhere on this page.
const inNorth=(lat,lon)=>{const L=AREALINE,P=[...L,[-86,L[L.length-1][1]],[-86,48],[-93.5,48],[-93.5,L[0][1]]],x=-lon;let c=false;
  for(let i=0,j=P.length-1;i<P.length;j=i++){const[xi,yi]=P[i],[xj,yj]=P[j];if((yi>lat)!==(yj>lat)&&x<(xj-xi)*(lat-yi)/(yj-yi)+xi)c=!c}return c};
const lineKm=(lat,lon)=>{let best=1e9;const k=0.71,px=-lon*k;for(let i=1;i<AREALINE.length;i++){const ax=AREALINE[i-1][0]*k,ay=AREALINE[i-1][1],dx=AREALINE[i][0]*k-ax,dy=AREALINE[i][1]-ay,L=dx*dx+dy*dy,
  t=L?Math.max(0,Math.min(1,((px-ax)*dx+(lat-ay)*dy)/L)):0;best=Math.min(best,Math.hypot(px-ax-t*dx,lat-ay-t*dy))}return best*111};
// Inside the Wisconsin outline (even-odd over its rings), for map taps; or inside other rings (P).
const inLand=(lat,lon,P=WIMAP)=>{const x=-lon;let c=false;for(const R of P)for(let i=0,j=R.length-1;i<R.length;j=i++){const[xi,yi]=R[i],[xj,yj]=R[j];if((yi>lat)!==(yj>lat)&&x<(xj-xi)*(lat-yi)/(yj-yi)+xi)c=!c}return c};
// The worker's copy of a page (sw.js writes the day into it), over 30 days old: its dates may be out of date. The hours are not.
function keptSay(kept){
  const kd=new Date(kept),ky=d=>d.toLocaleDateString('en-US',{timeZone:'America/Chicago',year:'numeric'});
  return kept>0&&Date.now()-kept>30*864e5?`Saved on this device ${kd.toLocaleDateString('en-US',{timeZone:'America/Chicago',month:'short',day:'numeric',...(ky(kd)===ky(new Date())?{}:{year:'numeric'})})}. Season dates may have changed since.`:''}
// Visit counts (AN2), website only: the apps send no analytics (wiApp, decided in the page head). A path is one of EV_GAP's
// fixed names or one of EV_FAM's families, whose variable part comes from a fixed list: map-layer-<layer key>,
// map-check-<land kind>, map-county-<3-digit FIPS> (the county the land map shows, once per county per page load),
// help-<HELP key>. tools/check.py (check_an2) matches them all to the tap list in privacy.html. Never a spot, town,
// parcel or anything typed. Each path counts at most once per its gap (ms), so a hunter tapping again and again isn't
// counted again and again. Events sent before count.js loads wait in wiGcQ.
const EV_GAP={'app-store-click':0,'town-search':1e4,'use-location':1e4,'mode-bird':1e4,'mode-big':1e4,'mode-turkey':1e4,'area-pick':1e4,'zone-pick':1e4,
  'spot-open':1e4,'share':1e4,'day-change':3e4,'alerts-open':1e4,'notify-on':3e4,'notify-lead':1e4,'night-mode':1e4,'screen-on':1e4,
  'install-prompt':0,'add-home':1e4,'promo-close':0,'map-tap':5e3,'map-zoom':3e4,'map-use':1e4,'here-row':1e4,'map-link-row':1e4,
  'map-open':0,'map-locate':1e4,'map-crosshair':1e4,'map-zoomhint':1e4,'map-picker':1e4,'map-night':1e4,'map-save':1e4,'map-save-area':1e4,
  'map-unsave':1e4,'cwd-card':3e4,'cwd-show':1e4,'name-removal-click':0,'map-style-topo':1e4,'map-style-map':1e4};
const EV_FAM=[[/^map-layer-[a-z]+$/,3e3],[/^map-check-[a-z-]+$/,3e4],[/^map-county-\d{3}$/,0],[/^help-[a-zA-Z]+$/,1e4]];
function countEv(path,title){if(wiApp)return;const f=EV_FAM.find(x=>x[0].test(path)),g=f?f[1]:EV_GAP.hasOwnProperty(path)?EV_GAP[path]:undefined;if(g===undefined)return;
  const L=countEv.L||(countEv.L={}),n=Date.now();if(n-(L[path]||-Infinity)<g)return;L[path]=n;
  const go=()=>{try{window.goatcounter.count({path,title,event:true})}catch(e){}};
  if(window.goatcounter&&window.goatcounter.count)go();else if(window.wiGcQ!==null)(window.wiGcQ=window.wiGcQ||[]).push(go)}
