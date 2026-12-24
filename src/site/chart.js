{
// Y[year][area] = per day the opening time, then the deer closing time: minutes after midnight in Zone A, two base-36 digits each.
// The build stops unless every opening is AM and every closing PM, and waterfowl opens with deer and closes exactly WF minutes earlier every day. Nothing is stored or sent.
const Y=__CHART_DATA__,ADD=__CHART_ADD__,WF=20,NEW=Object.keys(Y).sort().pop(),$=i=>document.getElementById(i),all=(q,e=document)=>[...e.querySelectorAll(q)];
const NAME={N:'Northern',S:'Southern'},WD=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'],MONTH=__MONTHS__,title=document.title,three=matchMedia('(min-width:1100px)');
const time=m=>`${(Math.floor(m/60)+11)%12+1}:${String(m%60).padStart(2,'0')}`;
const today=()=>new Date().toLocaleDateString('en-US',{timeZone:'America/Chicago',year:'numeric',month:'numeric',day:'numeric'}).split('/').map(Number);  // [month, day, year]
let area='N',zone='A',year=NEW,month=0,day='',known=false,pin=0;  // known: a zone is saved or picked; pin: what was picked here or in a link, 0 = nothing, 1 = the area, 2 = the zone; month: the one picked, 0 = today's when the year has it, else January
const days=(y,m)=>new Date(Date.UTC(+y,m,0)).getUTCDate();
function times(m){let i=0;for(let k=1;k<m;k++)i+=days(year,k);
  return Array.from({length:days(year,m)},(_,d)=>{const s=Y[year][area].substr((i+d)*4,4);return[parseInt(s.slice(0,2),36),parseInt(s.slice(2),36)]})}
const rows=(m,add,[tm,td,ty])=>times(m).map(([o,c],d)=>{const w=new Date(Date.UTC(+year,m-1,d+1)).getUTCDay(),t=ty===+year&&tm===m&&td===d+1;
  return`<tr${t?` class="${w%6?'':'we '}me" aria-current="date"`:w%6?'':' class=we'}><th scope=row${t?' tabindex=-1':''}><small>${WD[w]}</small> ${d+1}${t?'<span class="vh"> (today)</span>':''}<td>${time(o+add)}<td>${time(c+add)}<td>${time(c-WF+add)}`}).join('\n');
// The zone is in an address only once one is picked: a month tapped before that must not pin Zone A's times, or the saved spot's, on a hunter who changes the spot later.
// An area picked beside the saved spot's zone is written out (#southern-2027), so it stays while the zone follows the spot
const link=m=>`#${NAME[area].slice(0,5).toLowerCase()}${pin>1?'-'+zone.toLowerCase():pin?'ern':''}-${year}${m?'-'+m:''}`;
const shown=()=>{const [m,,y]=today(),a=month||(y===+year?m:1),f=three.matches?Math.min(a,10):a;return[f,three.matches?f+2:f]};
function render(){
  const add=ADD[zone],box=$('area'+area),now=today(),[f,l]=shown(),y=String(now[2]);day=now.join();
  $('areaN').hidden=area!=='N';$('areaS').hidden=area!=='S';
  for(let m=1;m<=12;m++){
    const t=$(area.toLowerCase()+m).closest('.mo'),D=m>1?[...times(m-1).slice(-1),...times(m)]:[],c=D.findIndex(([o],d)=>d&&Math.abs(o-D[d-1][0])>30);  // Nov 1, 2026: a month's first day
    t.classList.toggle('on',f<=m&&m<=l);t.querySelector('tbody').innerHTML=rows(m,add,now);if(c>0)t.querySelector('.dst').textContent=c}
  for(const e of all('.yr'))e.textContent=year;
  for(const e of all('.z',box))e.textContent=zone;
  for(const e of all('.ad',box))e.textContent=add?`${add} minutes added to`:'The same as';
  all('.ms a',box).forEach((a,i)=>{a.setAttribute('href',link(i+1));if(f<=i+1&&i+1<=l)a.setAttribute('aria-current','true');else a.removeAttribute('aria-current')});
  for(const [k,v] of [['area',area],['zone',zone],['year',year]])for(const b of all(`[data-${k}]`))b.setAttribute('aria-pressed',b.dataset[k]===v);
  // Always whose times these are: a hunter in Zone F must never take Zone A's for theirs
  $('now').textContent=add?`The ${add} minutes for Zone ${zone} are added.`:known?'The charts are for Zone A, so nothing is added.':'These are Zone A’s times. Pick your area and zone.';
  $('pr').textContent=`Print ${NAME[area]} area, Zone ${zone}`;
  // The newest chart shows first, also before its year starts: "Go to today" picks the year too
  $('td').hidden=!Y[y];document.title=title.replace(NEW,year)}
// For a screen reader: the months a tap brought up
const say=()=>{const [f,l]=shown();$('say').textContent=`${MONTH[f-1]}${l>f?' to '+MONTH[l-1]:''} ${year}`};
// The address can hold the picked area, zone, year and month after the "#": #south-c-2027-11, #southern-2027-11 without a zone, #south-2027-11 without either (or #s11, the built page's own month links)
function read(){
  const h=location.hash.toLowerCase(),p=/^#(north|south)(ern)?(?:-([a-f]))?(?:-(20\d\d))?(?:-(1[0-2]|[1-9]))?$/.exec(h),q=/^#([ns])(1[0-2]|[1-9])$/.exec(h);
  // An address without a zone, also one opened over a pick, is the saved spot's again; with nothing saved the pick stays
  const n=p?.[3]?2:q||p?.[2]?1:0;if((p||q)&&(n>1||saved()||pin<n))pin=n;
  if(p){if(p[3]||p[2]||!known)area=p[1][0].toUpperCase();if(p[3]){zone=p[3].toUpperCase();known=true}year=Y[p[4]]?p[4]:NEW;month=+(p[5]||0)}else if(q){area=q[1].toUpperCase();month=+q[2]}
  render()}
const keep=()=>{try{history.replaceState(null,'',link(month))}catch(e){}};
// The area and zone saved on the hours page (this phone only) are picked at the start, and again when the page comes back into view, until a zone is picked here (the address has it then); an area picked here stays
const saved=()=>{try{const z=localStorage.getItem('wiZone'),r=localStorage.getItem('wiRegion');if(/^[A-F]$/.test(z)&&/^[NS]$/.test(r)){zone=z;area=r;return known=true}}catch(e){}return false};saved();
for(const b of all('.sg button'))b.addEventListener('click',()=>{const d=b.dataset;if(d.area){area=d.area;if(known&&!pin)pin=1}if(d.zone){zone=d.zone;known=true;pin=2}if(d.year)year=d.year;render();keep()});
for(const a of all('.ms a'))a.addEventListener('click',e=>{if(e.ctrlKey||e.metaKey||e.shiftKey)return;e.preventDefault();month=+a.getAttribute('href').split('-').pop();render();keep();say()});
$('td').addEventListener('click',()=>{year=String(today()[2]);month=0;render();keep();const r=$('area'+area).querySelector('.me');r.scrollIntoView({block:'center'});r.querySelector('th').focus({preventScroll:true})});
addEventListener('hashchange',read);three.addEventListener?.('change',render);
// Back in view: the spot may have changed, and past midnight there is a new day to mark
const back=()=>{const w=area+zone,k=known,a=area;if(pin<2)saved();if(pin)area=a;if(area+zone!==w||known!==k||today().join()!==day)render()};
addEventListener('pageshow',back);document.addEventListener('visibilitychange',()=>{if(!document.hidden)back()});
// The iPhone app can't print
if(location.protocol==='capacitor:'||!window.print)$('pr').hidden=true;$('pr').addEventListener('click',()=>print());
read();
// Very large text: a month whose table is wider than the screen gets smaller headings and gaps, and if it is still wider it scrolls in its own box and says so.
if(typeof ResizeObserver!=='undefined'){const mo=all('.mo'),over=m=>m.scrollWidth>m.clientWidth+1,fit=()=>{for(const m of mo){m.classList.remove('tight','wide');if(over(m)){m.classList.add('tight');m.classList.toggle('wide',over(m))}}},o=new ResizeObserver(fit);mo.forEach(m=>o.observe(m))}
}
