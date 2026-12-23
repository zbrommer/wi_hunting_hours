{
// The seasons open now and today's hours, for the spot saved on the hours page (this phone only: read, never changed or sent). src/shared.js and
// src/seasons.js are pasted in, so the list, its number and the hours page's "In season" come from the same code. Without a spot: every zone, no hours.
const D={},SEASONS=__SEASONS__,EST=__EST__,PLACES=__PLACES__,COUNTIES=__COUNTIES__;__NORTH__
let region='N',zone='E',place='',first=true,kind='big';const spotPt=null,spotExact=false,spotKm=0,mine=null;
__SHARED__
__SEASONS_JS__
// Per year and area: two base-36 digits each for a day's opening and its deer closing. Birds close 20 minutes earlier on every day (site_pages.py checks it).
{const Y=__DATA__;for(const y in Y){D[y]={big:{},bird:{}};for(const a of ['N','S']){const v=Y[y][a];let i=0;const m=[...Array(12)].map((_,k)=>[...Array(new Date(Date.UTC(+y,k+1,0)).getUTCDate())].map(()=>{const t=[parseInt(v.substr(i,2),36),parseInt(v.substr(i+2,2),36)];i+=4;return t}));
  D[y].big[a]=m;D[y].bird[a]=m.map(x=>x.map(([o,c])=>[o,c-20]))}}}
const get=iso=>hoursAt(iso,region,zone),$=i=>document.getElementById(i),GROUPS=__GROUPS__;
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
const day=(iso,now)=>sname(iso).replace(/^\w+, /,'')+(iso.slice(0,4)!==now.slice(0,4)&&iso>addDays(now,60)?', '+iso.slice(0,4):''),span=(a,b)=>`${plain(a)} to ${plain(b)}`;
// "to Jan 3"; in its last week, the days left to hunt (today counts until its hours are over).
function till(r,now){if(r.close>'9')return 'All year';
  const d=Math.round((Date.parse(r.close)-Date.parse(now.iso))/864e5),end=hoursOf(r,now.iso),n=d+(end&&now.min>=end[1]?0:1);
  return d>6?`to ${day(r.close,now.iso)}`:`<span class="soon">${d===0?'Last day today':d===1?'Last day tomorrow':n+' days left'}</span>${d>1?`, to ${day(r.close,now.iso)}`:''}`}
// Today's hours of a row that is open: [from, to], or null without a spot or without set hours. A 9:00 AM opener starts at 9 on its first day.
const hours=(r,now)=>{const h=!first&&r.hours!=='none'&&hoursOf(r,now.iso);return h?[r.nine.length===r.label.length?540:h[0],h[1]]:null};
// Today's deer hours, told once above the list, but only while an open season has just these: in April and May they would be 20 minutes too late for
// the turkey hunter. A row with any other hours tells its own, from and to, so a row without a time always means this line.
function common(on,now){const h=!first&&hoursOf({kind:'big'},now.iso),t=h?span(...h):'';return t&&on.some(r=>{const x=hours(r,now);return x&&span(...x)===t})?t:''}
// Beside it: estimated hours, a year without a chart, a town that is really across a line from where its hours are for, an old copy of this page.
function beside(now){const y=now.iso.slice(0,4),t=!first&&townOff();
  return [!hoursAt(now.iso,region,zone)?`No hours for ${y} yet. The DNR hasn’t published its chart.`:!first&&EST.includes(y)&&`Hours are estimated. The DNR hasn’t published its ${y} chart yet.`,
    t&&t.line&&`${esc(place)} is by a zone line (${t.line}° W). On its other side, times are 4 minutes different.`,t&&t.area&&`${esc(place)} is by the Northern/Southern area line. On its other side, times are up to 9 minutes different.`,
    keptSay(+$('today').dataset.kept||0)].filter(Boolean)}
function season({name,rows},now,bow,usual){
  const H=rows.map(r=>{if(r.hours==='none')return 'No set hours';const h=hours(r,now),t=h?span(...h):'';return t===usual?'':t}),one=H.every(x=>x===H[0]),many=rows.length>1,top=one&&H[0]||!many&&till(rows[0],now);   // without hours of its own, a season's one last day stands beside its name
  return `<li class="s"><div><b>${esc(name)}</b>${top?`<i>${top}</i>`:''}</div>${rows[0].hours==='none'&&bow?`<div><span class="bow">${bow}</span>${many?'':`<i>${till(rows[0],now)}</i>`}</div>`:''}${rows.map((r,i)=>{
    const w=[r.where?many?r.where.replace(/^DNR’s /,'').replace(/ only\b/,''):r.where.replace(/^Runs longer in your metro/,'Your metro'):many?'Statewide':'',r.permit&&!/permit/.test(r.where)&&'Permit needed',r.buck,r.nine.length&&r.nine.length<r.label.length&&`${r.nine.join(' and ').replace(/ only$/,'')}: from 9:00 AM today`].filter(Boolean);
    const at=many||H[0]&&!(bow&&r.hours==='none')?`<i>${one||!H[i]?'':H[i]+', '}${till(r,now)}</i>`:'';return w.length||at?`<div><span>${w.map(esc).join('. ')}</span>${at}</div>`:''}).join('')}</li>`}
// The one limit on animals with no set hours: hunting them with a bow or crossbow keeps the deer hours while a season with bow_hours in the table is on
// (archery deer; bear and elk too: NR 10.06(8)), to that row's own last day, all of it, and for a date that is only expected as well.
function bowLine(now){
  const L=hereRows(now.iso,r=>every(r)&&r.bow_hours&&r.open<=now.iso&&now.iso<=r.close),h=!first&&hoursAt(now.iso,region,zone);
  return L.length?`Bow or crossbow${L.every(r=>r.zone&&!r.yours)?' where archery deer is open':''}: ${h?span(...h):'deer hours'}`:''}
// Why more than the hunter's own zone is listed, and a zone with no dates left.
function note(rows){
  const s=spotFor(),k=[...new Set(rows.map(r=>r.near).filter(Boolean))].map(x=>x==='deer'?'deer unit':x+' zone');
  return [first||s?'':/^Around /.test(place)?'Your saved spot is a rough one, so every zone is listed.':place?`${esc(place)} isn’t in your saved area and zone, so every zone is listed. Pick your spot again.`:'No town or spot is set, so every zone is listed.',
    k.length&&`${s.town?`${esc(s.town)} is`:'Your spot is'} near a ${k.join(' and ')} line, so both sides are listed.`,spent.length&&`No more ${spent.length>2?spent.slice(0,-1).join(', ')+' or '+spent[spent.length-1]:spent.join(' or ')} dates in our list for your zone${spent.length>1?'s':''}.`].filter(Boolean).map(x=>`<p class="nt">${x}</p>`).join('')}
const plainRow=(name,small,at)=>`<li class="s"><div><b>${esc(name)}</b><i>${at}</i></div>${small.filter(Boolean).map(x=>`<div><span>${esc(x)}</span></div>`).join('')}</li>`;
let was='';
function show(){
  region='N';zone='E';place='';first=true;
  try{const s=localStorage.getItem('wiZone'),r=localStorage.getItem('wiRegion');if(/^[A-F]$/.test(s)){first=false;zone=s;if(r==='S')region='S';place=localStorage.getItem('wiPlace')||''}}catch(e){}
  const now=chi(),key=[now.iso,now.min,first,region,zone,place].join();if(key===was)return;was=key;
  const bow=bowLine(now),L=openList(now),on=L.flatMap(x=>x.rows),next=nextUp(now,on,every).filter((r,i)=>i<3||r.open===now.iso),
    exp=hereRows(now.iso,every).filter(r=>r.status!=='published'&&r.open<now.iso&&r.close>=now.iso),notes=note([...on,...next,...exp]);
  $('day').textContent=`${new Date(now.iso+'T12:00:00Z').toLocaleDateString('en-US',{timeZone:'UTC',weekday:'long',month:'long',day:'numeric'})}. ${L.length||'No'} season${L.length===1?'':'s'} open${first||!spotFor()?' in Wisconsin':' at your spot'}.`;
  $('spot').querySelector('span').innerHTML=first?'Set your spot<small>For today’s hours and your own zones</small>':`${esc(place||'Your zone')}<small>${region==='N'?'Northern':'Southern'} area, Zone ${zone}</small>`;$('change').hidden=first;
  const usual=common(on,now);const more=beside(now);
  $('hrs').hidden=!usual&&!more.length;$('hrs').innerHTML=(usual?`<b>Today’s hours: ${usual}</b><small>Unless a season shows its own</small>`:'')+more.map(x=>`<small>${x}</small>`).join('');
  $('list').innerHTML=GROUPS.map((g,i)=>{const G=L.filter(x=>x.rows[0].g===i);return G.length?`<section><h2>${g}</h2><ul class="rows">${G.map(x=>season(x,now,bow,usual)).join('')}</ul></section>`:''}).join('')+
    (exp.length?`<section><h2>Expected today, not yet published</h2><ul class="rows">${exp.map(r=>plainRow(r.season,[r.label],`to ${day(r.close,now.iso)}`)).join('')}</ul></section>`:'')+
    (next.length?`<section><h2>Opens next</h2><ul class="rows">${next.map(r=>{const d=Math.round((Date.parse(r.open)-Date.parse(now.iso))/864e5),t=opensAt(r);
      return plainRow(r.season,[r.label,r.permit&&!/permit/.test(r.label)&&'Permit needed',r.opens_9am&&d>0&&'From 9:00 AM on opening day',r.status!=='published'&&'Expected, not yet published'],
        d===0?'Today'+(t&&(!first||r.opens_9am)?', '+plain(t):''):d===1?'Tomorrow':day(r.open,now.iso))}).join('')}</ul></section>`:'');
  $('notes').innerHTML=notes;
  for(const e of document.querySelectorAll('#dates [data-to]'))e.hidden=e.dataset.to<now.iso;
  for(const g of document.querySelectorAll('#dates div'))g.hidden=[...g.querySelectorAll('li')].every(e=>e.hidden)}
$('dates').open=false;$('today').hidden=false;
show();setInterval(show,30000);document.addEventListener('visibilitychange',show);addEventListener('pageshow',show);
}
