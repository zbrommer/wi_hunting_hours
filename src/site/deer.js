{
// Today's and tomorrow's deer hours for the spot saved on the hours page (this phone only: read, never changed or sent), else an example.
// Y[year][area] = per day the opening, then the closing time: minutes after midnight in Zone A, two base-36 digits each.
const Y=__DATA__,EST=__EST__,ADD=__ADD__,CLOSED='__CLOSED__',METRO='__METRO__',$=i=>document.getElementById(i),AREA={N:'Northern',S:'Southern'};
// Deer seasons in data/season-dates.json: [name, units or "", first day, last day, 1 = published by the DNR]. The list isn't complete.
const S=__SEASONS__;
// The towns really across a line from where their hours are for: name, area and zone -> [the zone line's degree or 0, 1 = across the area line].
const EDGE=__EDGE__;
const time=m=>`${(Math.floor(m/60)+11)%12+1}:${String(m%60).padStart(2,'0')} ${m<720?'AM':'PM'}`;
const chicago=()=>{const p=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:'America/Chicago',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date()).map(x=>[x.type,x.value]));return{iso:`${p.year}-${p.month}-${p.day}`,min:p.hour*60+ +p.minute}};
const noon=iso=>new Date(iso+'T12:00:00Z'),next=iso=>new Date(+noon(iso)+864e5).toISOString().slice(0,10);
const name=iso=>noon(iso).toLocaleDateString('en-US',{timeZone:'UTC',weekday:'short',month:'short',day:'numeric'});
const hours=(iso,a,z)=>{const s=Y[iso.slice(0,4)]?.[a],i=Math.round((noon(iso)-noon(iso.slice(0,4)+'-01-01'))/864e5)*4;return s?[parseInt(s.substr(i,2),36)+ADD[z],parseInt(s.substr(i+2,2),36)+ADD[z]]:null};
const short=(iso,now)=>noon(iso).toLocaleDateString('en-US',{timeZone:'UTC',month:'short',day:'numeric',...(iso.slice(0,4)!==now.slice(0,4)?{year:'numeric'}:{})});
// What the list has open today, one season a line (never "open" for a date the DNR hasn't published), else what it has next.
function seasons(d){
  const on=p=>S.filter(s=>s[4]===p&&s[2]<=d&&d<=s[3]).sort((a,b)=>!!a[1]-!!b[1]||(a[3]<b[3]?-1:1)),bare=x=>x.replace(/ \([^)]*\)/g,''),say=(h,l)=>l.length?`<p><b>${h}</b></p><ul class="rows">${l.map(([n,u,,c])=>`<li class="r"><span>${u?bare(n)+`<small>${bare(u)}</small>`:n}</span><i>to ${short(c,d)}</i></li>`).join('')}</ul>`:'',a=on(1),e=on(0),
    al=a.concat(e).filter(s=>/antlerless-only/i.test(s[0])).length,next=S.filter(s=>s[2]>d).sort((x,y)=>x[2]<y[2]?-1:x[2]>y[2]?1:0)[0];
  return say('Open today',a)+say('Expected to be open today, dates not yet published',e)+(al&&a.length+e.length>al?'<p>No bucks where an antlerless-only hunt is open.</p>':'')+
    (a.length+e.length?'':'<p>No deer season in our list is open today.'+(next?` Next: ${next[0]}, ${short(next[2],d)}${next[4]?'':' (expected)'}.`:'')+'</p>')}
let was='';
function show(){
  let z='E',a='N',place='',own=false;
  try{const s=localStorage.getItem('wiZone'),r=localStorage.getItem('wiRegion');if(/^[A-F]$/.test(s)){own=true;z=s;if(r==='S')a='S';place=localStorage.getItem('wiPlace')||''}}catch(e){}
  const now=chicago(),days=[['Today',now.iso],['Tomorrow',next(now.iso)]].map(([w,d])=>[w,d,hours(d,a,z)]).filter(x=>x[2]),over=days[0]&&days[0][0]==='Today'&&now.min>=days[0][2][1];
  const key=[now.iso,over,own,a,z,place].join();if(key===was)return;was=key;
  $('today').hidden=!days.length;$('past').hidden=now.iso<=CLOSED;if($('metro'))$('metro').hidden=now.iso>METRO;$('open').innerHTML=seasons(now.iso);
  $('setspot').querySelector('span').textContent=`${own?'Change':'Set'} your spot on the hours page`;
  $('spot').textContent=own?`${place?place+': ':''}${AREA[a]} area, Zone ${z}`:`Example: ${AREA[a]} area, Zone ${z} (Eau Claire area). Set your spot on the hours page to see your own times.`;
  $('rows').innerHTML=days.map(([w,d,[o,c]])=>`<tr><th scope="row">${w.replace('morrow','mor&shy;row')}<small>${name(d)}${over&&w==='Today'?'. Over for today':''}</small></th><td>${time(o)}</td><td>${time(c)}</td></tr>`).join('');
  const e=days.find(x=>EST.includes(x[1].slice(0,4)));$('est').hidden=!e;if(e)$('est').textContent=`Estimated. The DNR hasn’t published its ${e[1].slice(0,4)} chart yet.`;
  const [l,x]=EDGE[place+a+z]||[0,0];$('edge').hidden=!l&&!x;
  $('edge').textContent=[l&&`${place} is by a zone line (${l}° W). On its other side, times are 4 minutes ${l===88+'ABCDEF'.indexOf(z)?'later':'earlier'}.`,x&&`${place} is by the Northern/Southern area line. On its other side, times are up to 9 minutes different.`].filter(Boolean).join(' ')}
show();setInterval(show,30000);document.addEventListener('visibilitychange',show);addEventListener('pageshow',show);
}
