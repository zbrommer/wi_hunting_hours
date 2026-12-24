{
// The seasons open now and today's hours, for the spot saved on the hours page (this phone only: read, never changed or sent). src/shared.js and
// src/seasons.js are pasted in, so the list, its number and the hours page's "Seasons open now" come from the same code. Without a spot: every zone, no hours.
const D={},SEASONS=__SEASONS__,EST=__EST__,PLACES=(C=>__PLACES__.map(p=>(p[1]=C[p[1]],p)))(__TOWN_COUNTIES__),COUNTIES=__COUNTIES__;__NORTH__
let region='N',zone='E',place='',first=true,kind='big';const spotPt=null,spotExact=false,spotKm=0,mine=null;
__SHARED__
__SEASONS_JS__
// PLACES: a town's county is its number in the list after it (each name once keeps the page small).
// Per year and area: two base-36 digits each for a day's opening and its deer closing. Birds close 20 minutes earlier on every day (site_pages.py checks it).
{const Y=__DATA__;for(const y in Y){D[y]={big:{},bird:{}};for(const a of ['N','S']){const v=Y[y][a];let i=0;const m=[...Array(12)].map((_,k)=>[...Array(new Date(Date.UTC(+y,k+1,0)).getUTCDate())].map(()=>{const t=[parseInt(v.substr(i,2),36),parseInt(v.substr(i+2,2),36)];i+=4;return t}));
  D[y].big[a]=m;D[y].bird[a]=m.map(x=>x.map(([o,c])=>[o,c-20]))}}}
const get=iso=>hoursAt(iso,region,zone),$=i=>document.getElementById(i),GROUPS=__GROUPS__;
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
const list=(a,w)=>a.length>1?`${a.slice(0,-1).join(', ')} ${w} ${a[a.length-1]}`:a.join('');
const day=(iso,now)=>sname(iso).replace(/^\w+, /,'').replace(' ','\u00a0')+(iso.slice(0,4)!==now.slice(0,4)&&iso>addDays(now,60)?', '+iso.slice(0,4):''),span=(a,b)=>`${plain(a)} to ${plain(b)}`.replace(/ (?=[AP]M)/g,'\u00a0');   // a time and its AM or PM stay together
// "to Jan 3"; in its last week, the days left to hunt too (today counts until its hours are over), at the right of a name (own) on a line of their own.
function till(r,now,own){if(r.close>'9')return 'All year';
  const d=Math.round((Date.parse(r.close)-Date.parse(now.iso))/864e5),end=hoursOf(r,now.iso),n=d+(end&&now.min>=end[1]?0:1);
  return d>6?`to\u00a0${day(r.close,now.iso)}`:`<span class="soon">${d===0?'Last day today':d===1?'Last day tomorrow':n+' days left'}</span>${d>1?`${own?'<span class="vh">, </span>':', '}to\u00a0${day(r.close,now.iso)}`:''}`}
// Today's hours of a row that is open: [from, to], or null without a spot or without set hours. A 9:00 AM opener starts at 9 on its first day.
const hours=(r,now)=>{const h=!first&&r.hours!=='none'&&hoursOf(r,now.iso);return h?[r.nine.length===r.label.length?540:h[0],h[1]]:null};
// Today's deer hours, told once in the panel, but only while an open season has just these: in April and May they would be 20 minutes too late for
// the turkey hunter. A row with any other hours tells its own, from and to, so a row without a time always means the panel's. [from, to] or null.
function common(on,now){const h=!first&&hoursOf({kind:'big'},now.iso);return h&&on.some(r=>{const x=hours(r,now);return x&&span(...x)===span(...h)})?h:null}
// Beside it: estimated hours, a year without a chart, a town that is really across a line from where its hours are for, an old copy of this page.
function beside(now){const y=now.iso.slice(0,4),t=!first&&townOff();
  return [!hoursAt(now.iso,region,zone)?`No hours for ${y} yet. The DNR hasn’t published its chart.`:!first&&EST.includes(y)&&`Hours are estimated. The DNR hasn’t published its ${y} chart yet.`,
    t&&t.line&&`${esc(place)} is by a zone line (${t.line}° W). On its other side, times are 4 minutes ${t.line===88+'ABCDEF'.indexOf(zone)?'later':'earlier'}.`,t&&t.area&&`${esc(place)} is by the Northern/Southern area line. On its other side, times are up to 9 minutes different.`,
    keptSay(+$('today').dataset.kept||0)].filter(Boolean)}
// One season. Its last day at the right is the statewide row's (or its only row's); a zone, unit or period with another one has its line under the name.
// Without a statewide row every zone has its line, and the right has all their last days ("to Jan 2 or Jan 5").
// The bar is dark to the day the first part closes and light to the last one's: pct() gives a day its place on the view's one scale.
function season({name,rows},now,usual,pct){
  const many=rows.length>1,main=many?rows.find(r=>!r.where):rows[0],ends=rows.map(r=>r.close).sort(),from=main?main.close:ends[0],to=ends[ends.length-1],
    H=rows.map(r=>{const h=hours(r,now),t=h?span(...h):'';return t===usual?'':t}),one=H.every(x=>x===H[0]);
  const lines=rows.map((r,i)=>{
    const at=[!one&&H[i],r!==main&&till(r,now)].filter(Boolean).join(', '),
      where=r.where?many?r.where.replace(/^DNR’s /,'').replace(/ only\b/,''):r.where.replace(/^Runs longer in your metro/,'Your metro'):at?'Statewide':'',
      more=[r.permit&&!/permit/.test(r.where)&&'Permit needed',r.nine.length&&r.nine.length<r.label.length&&`${r.nine.join(' and ').replace(/ only$/,'')}: from 9:00 AM today`].filter(Boolean);
    return where||more.length?`<small>${[where&&esc(where)+(at?`: <span class="to">${at}</span>`:''),...more.map(esc)].filter(Boolean).join('. ')}</small>`:''}).join('')+(rows[0].buck?`<small>${rows[0].buck}</small>`:'');
  return `<li class="s"><div class="l"><b>${esc(name)}</b>${one&&H[0]?`<small class="h">${H[0]}</small>`:''}${lines}</div><i class="to">${main?till(main,now,1):'to\u00a0'+list([...new Set(ends)].map(c=>day(c,now.iso)),'or')}</i>${pct?`<span class="bar" aria-hidden="true">${to>from?`<i class="x" style="width:${pct(to)}%"></i>`:''}<i style="width:${pct(from)}%"></i></span>`:''}</li>`}
// The scale of the bars: from today to a little past the last day of the season that is open longest, so only "All year" fills a bar; two weeks at least,
// so a season's last day is a short bar and never a full or an empty one. Above them, where the months start.
function scale(on,now){
  const left=c=>(Date.parse(c)-Date.parse(now.iso))/864e5+1,all=Math.max(14,Math.ceil(Math.max(0,...on.filter(r=>r.close<'9').map(r=>left(r.close)))*1.08)),pct=c=>c>'9'?100:+(left(c)/all*100).toFixed(1);
  if(!on.some(r=>r.close<'9'))return {pct:null,ax:''};   // only seasons open all year: nothing to compare
  let ax='<span style="left:0">Today</span>',last=0;
  for(let d=1;d<all;d++){const iso=addDays(now.iso,d),x=d/all*100;if(iso.endsWith('-01')&&x>=last+14&&x<90){ax+=`<span style="left:${x.toFixed(1)}%">${sname(iso).split(' ')[1]}</span>`;last=x}}
  return {pct,ax:`<div class="ax" aria-hidden="true">${ax}</div>`}}
// The one limit on animals with no set hours: hunting them with a bow or crossbow keeps the deer hours while a season with bow_hours in the table is on
// (archery deer; bear and elk too: NR 10.06(8)), to that row's own last day, all of it, and for a date that is only expected as well.
function bowLine(now){
  const L=hereRows(now.iso,r=>every(r)&&r.bow_hours&&r.open<=now.iso&&now.iso<=r.close),h=!first&&hoursAt(now.iso,region,zone);
  return L.length?`Bow or crossbow${L.every(r=>r.zone&&!r.yours)?' where archery deer is open':''}: ${h?`<span class="tt">${span(...h)}</span>`:'deer hours'}`:''}
// Why more than the hunter's own zone is listed, and a zone with no dates left.
function note(rows){
  const s=spotFor(),k=[...new Set(rows.map(r=>r.near).filter(Boolean))].map(x=>x==='deer'?'deer unit':x+' zone');
  return [first||s?'':/^Around /.test(place)?'Your saved spot is a rough one, so every zone is listed.':place?`${esc(place)} isn’t in your saved area and zone, so every zone is listed. Pick your spot again.`:'No town or spot is set, so every zone is listed.',
    k.length&&`${s.town?`${esc(s.town)} is`:'Your spot is'} near a ${list(k,'and')} line, so both sides are listed.`,spent.length&&`No more dates in our list for ${list(spent,'or')}.`].filter(Boolean).map(x=>`<p class="nt">${x}</p>`).join('')}
const plainRow=(name,small,at)=>`<li class="s"><div class="l"><b>${esc(name)}</b>${small.filter(Boolean).map(x=>`<small>${esc(x)}</small>`).join('')}</div><i class="to">${at}</i></li>`;
let was='';
function show(){
  [region,zone,place,first]=keptSpot();document.documentElement.classList.toggle('kept',!first);
  const now=chi(),key=[now.iso,now.min,first,region,zone,place].join();if(key===was)return;was=key;
  const bow=bowLine(now),L=openList(now),on=L.flatMap(x=>x.rows),next=nextUp(now,on,every).filter((r,i)=>i<3||r.open===now.iso),
    exp=hereRows(now.iso,every).filter(r=>r.status!=='published'&&r.open<now.iso&&r.close>=now.iso),notes=note([...on,...next,...exp]),usual=common(on,now),u=usual?span(...usual):'',{pct,ax}=scale(on,now);
  // The panel: how many, then the day with today's hours (none without a spot) and whether every zone is counted; the warnings stand above the hours.
  $('head').textContent=`${L.length||'No'} season${L.length===1?'':'s'} open today`;
  $('day').textContent=[new Date(now.iso+'T12:00:00Z').toLocaleDateString('en-US',{timeZone:'UTC',weekday:'long',month:'long',day:'numeric'}),u,(first||!spotFor())&&'Every zone in Wisconsin'].filter(Boolean).join('. ');
  const own=usual?(now.min<usual[1]?'':'These hours are over for today. ')+'A season with other hours shows its own.':on.some(r=>hours(r,now))?'Each season shows its own hours.':'';$('own').hidden=!own;$('own').textContent=own;
  $('warn').innerHTML=beside(now).map(x=>`<p class="wn">${x}</p>`).join('');
  $('spot').querySelector('span').innerHTML=first?'Set your spot<small>For today’s hours and your own zones</small>':esc(place||`${region==='N'?'Northern':'Southern'} area, Zone ${zone}`);$('change').hidden=first;
  // Animals with no set hours stand under a heading of their own, so what it says of a bow or crossbow is true of every row there.
  const none=x=>x.rows[0].hours==='none',group=(g,G,extra='')=>G.length?`<div class="g"><h3 class="gl">${g}</h3>${extra}<ul class="rows">${G.map(x=>season(x,now,u,pct)).join('')}</ul></div>`:'';
  $('list').innerHTML=`<section><h2>Open today</h2>${ax}${GROUPS.map((g,i)=>group(g,L.filter(x=>!none(x)&&x.rows[0].g===i))).join('')}${group('No set hours',L.filter(none),bow&&`<p class="nt bow">${bow}</p>`)}</section>`+
    (exp.length?`<section class="exp"><h2>Expected today, not yet published</h2><ul class="rows">${exp.map(r=>plainRow(r.season,[r.label],`to\u00a0${day(r.close,now.iso)}`)).join('')}</ul></section>`:'');
  $('next').hidden=!next.length;$('next').querySelector('ul').innerHTML=next.map(r=>{const d=Math.round((Date.parse(r.open)-Date.parse(now.iso))/864e5),t=opensAt(r);
    return plainRow(r.season,[r.label,r.permit&&!/permit/.test(r.label)&&'Permit needed',r.opens_9am&&d>0&&'From 9:00 AM on opening day',r.status!=='published'&&'Expected, not yet published'],
      d===0?'Today'+(t&&(!first||r.opens_9am)?', '+plain(t):''):d===1?'Tomorrow':day(r.open,now.iso))}).join('');
  $('notes').innerHTML=notes;
  for(const e of document.querySelectorAll('#dates [data-to]'))e.hidden=e.dataset.to<now.iso;
  for(const g of document.querySelectorAll('#dates div'))g.hidden=[...g.querySelectorAll('li')].every(e=>e.hidden)}
$('dates').open=false;$('today').hidden=false;
show();setInterval(show,30000);document.addEventListener('visibilitychange',show);addEventListener('pageshow',show);
}
