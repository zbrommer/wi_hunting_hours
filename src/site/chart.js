{
// Y[year][area] = per day the opening time, then the deer closing time: minutes after midnight in Zone A, two base-36 digits each.
// The build stops unless waterfowl opens with deer and closes exactly WF minutes earlier every day. Nothing is stored or sent.
const Y=__CHART_DATA__,ADD=__CHART_ADD__,WF=20,NEW=Object.keys(Y).sort().pop(),$=i=>document.getElementById(i),all=(q,e=document)=>e.querySelectorAll(q);
const NAME={N:'Northern',S:'Southern'},WD=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'],title=document.title;
const time=m=>`${(Math.floor(m/60)+11)%12+1}:${String(m%60).padStart(2,'0')} ${m<720?'AM':'PM'}`;
let area='N',zone='A',year=NEW,from='';
const days=(y,m)=>new Date(Date.UTC(+y,m,0)).getUTCDate();
function month(m){let i=0;for(let k=1;k<m;k++)i+=days(year,k);
  return Array.from({length:days(year,m)},(_,d)=>{const s=Y[year][area].substr((i+d)*4,4);return[parseInt(s.slice(0,2),36),parseInt(s.slice(2),36)]})}
const rows=(m,add)=>month(m).map(([o,c],d)=>`<tr><th scope=row>${WD[new Date(Date.UTC(+year,m-1,d+1)).getUTCDay()]} ${d+1}<td>${time(o+add)}<td>${time(c+add)}<td>${time(c-WF+add)}`).join('\n');
const link=m=>`#${NAME[area].slice(0,5).toLowerCase()}-${zone.toLowerCase()}-${year}${m?'-'+m:''}`;
function render(){
  const add=ADD[zone],box=$('area'+area);
  $('areaN').hidden=area!=='N';$('areaS').hidden=area!=='S';
  for(let m=1;m<=12;m++){
    const t=$(area.toLowerCase()+m).closest('.mo'),D=m>1?[...month(m-1).slice(-1),...month(m)]:[],c=D.findIndex(([o],d)=>d&&Math.abs(o-D[d-1][0])>30);  // Nov 1, 2026: a month's first day
    t.querySelector('tbody').innerHTML=rows(m,add);if(c>0)t.querySelector('.dst').textContent=c}
  for(const e of all('.yr'))e.textContent=year;
  for(const e of all('.z',box))e.textContent=zone;
  for(const e of all('.ad',box))e.textContent=add?`${add} minutes added to`:'The same as';
  all('.ms a',box).forEach((a,i)=>a.setAttribute('href',link(i+1)));
  for(const [k,v] of [['area',area],['zone',zone],['year',year]])for(const b of all(`[data-${k}]`))b.setAttribute('aria-pressed',b.dataset[k]===v);
  $('now').textContent=`${NAME[area]} area, Zone ${zone}, ${year}: ${add?`${add} minutes added to the DNR’s Zone A times.`:'the DNR’s own times.'}${from}`;
  $('pr').textContent=`Print ${NAME[area]} area, Zone ${zone}`;
  // Until the newest chart's year starts, a line by the year buttons says where today is
  const y=new Date().toLocaleDateString('en-US',{timeZone:'America/Chicago',year:'numeric'}),t=$('yt');if(t){t.hidden=!Y[y]||y===NEW||y===year;t.textContent=`For today’s times, pick ${y}.`}
  document.title=title.replace(NEW,year)}
// The address can hold the picked area, zone, year and month after the "#": #south-c-2027-11 (or #s11, the built page's own month links)
function read(){
  const h=location.hash.toLowerCase(),p=/^#(north|south)-([a-f])(?:-(20\d\d))?(?:-(1[0-2]|[1-9]))?$/.exec(h),q=/^#([ns])(1[0-2]|[1-9])$/.exec(h);
  if(p){area=p[1][0].toUpperCase();zone=p[2].toUpperCase();year=Y[p[3]]?p[3]:NEW;from=''}else if(q){area=q[1].toUpperCase();from=''}
  render();const m=p?p[4]:q&&q[2];if(m)go(m)}
function go(m){const h=$(area.toLowerCase()+m);h.scrollIntoView();h.focus({preventScroll:true})}
const keep=m=>{try{history.replaceState(null,'',link(m))}catch(e){}};
// The area and zone saved on the hours page (this phone only) are picked at the start
try{const z=localStorage.getItem('wiZone'),r=localStorage.getItem('wiRegion');if(/^[A-F]$/.test(z)&&/^[NS]$/.test(r)){zone=z;area=r;from=' From your saved spot.'}}catch(e){}
if(!from)from=' Pick your area and zone.';
for(const b of all('#pick .g button'))b.addEventListener('click',()=>{const d=b.dataset;if(d.area)area=d.area;if(d.zone)zone=d.zone;if(d.year)year=d.year;from='';render();keep()});
for(const a of all('.ms a'))a.addEventListener('click',e=>{if(e.ctrlKey||e.metaKey||e.shiftKey)return;e.preventDefault();const m=+a.getAttribute('href').split('-').pop();keep(m);go(m)});
addEventListener('hashchange',read);
// The iPhone app can't print
if(location.protocol==='capacitor:'||!window.print)$('pr').hidden=true;$('pr').addEventListener('click',()=>print());
$('pick').hidden=false;read();
// Very large text: a month whose table is wider than the screen scrolls in its own box.
if(typeof ResizeObserver!=='undefined'){const mo=[...document.querySelectorAll('.mo')],o=new ResizeObserver(()=>mo.forEach(m=>m.classList.toggle('wide',m.scrollWidth>m.clientWidth+1)));mo.forEach(m=>o.observe(m))}
}
