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
// Hours for any area/zone (the map's tapped spot); get() = the chosen spot's.
const hoursAt=(iso,rg,zn)=>{const [y,mo,d]=iso.split('-').map(Number);const r=D[y]?.[kind][rg][mo-1]?.[d-1];if(!r)return null;const add=ZONES.find(z=>z.z===zn).add;return [r[0]+add,r[1]+add]};
const zoneFor=lon=>lon<88?'A':lon<89?'B':lon<90?'C':lon<91?'D':lon<92?'E':'F';
const dist2=(p,lat,lon)=>(p[2]-lat)**2+((p[3]-lon)*0.7)**2;
const nearest=(lat,lon)=>{let best=0,bd=1e9;PLACES.forEach((p,i)=>{const d=dist2(p,lat,lon);if(d<bd){bd=d;best=i}});return best};
// lon is degrees west (positive) everywhere on this page.
const inNorth=(lat,lon)=>{const L=AREALINE,P=[...L,[-86,L[L.length-1][1]],[-86,48],[-93.5,48],[-93.5,L[0][1]]],x=-lon;let c=false;
  for(let i=0,j=P.length-1;i<P.length;j=i++){const[xi,yi]=P[i],[xj,yj]=P[j];if((yi>lat)!==(yj>lat)&&x<(xj-xi)*(lat-yi)/(yj-yi)+xi)c=!c}return c};
const lineKm=(lat,lon)=>{let best=1e9;const k=0.71,px=-lon*k;for(let i=1;i<AREALINE.length;i++){const ax=AREALINE[i-1][0]*k,ay=AREALINE[i-1][1],dx=AREALINE[i][0]*k-ax,dy=AREALINE[i][1]-ay,L=dx*dx+dy*dy,
  t=L?Math.max(0,Math.min(1,((px-ax)*dx+(lat-ay)*dy)/L)):0;best=Math.min(best,Math.hypot(px-ax-t*dx,lat-ay-t*dy))}return best*111};
// Inside the Wisconsin outline (even-odd over its rings), for map taps.
const inLand=(lat,lon)=>{const x=-lon;let c=false;for(const R of WIMAP)for(let i=0,j=R.length-1;i<R.length;j=i++){const[xi,yi]=R[i],[xj,yj]=R[j];if((yi>lat)!==(yj>lat)&&x<(xj-xi)*(lat-yi)/(yj-yi)+xi)c=!c}return c};
