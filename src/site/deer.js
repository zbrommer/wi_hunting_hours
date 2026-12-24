{
// The deer hours of today, or of tomorrow once today's are over, for the spot saved on the hours page (this phone only: read, never changed or sent), else an example.
// Y[year][area] = per day the opening, then the closing time: minutes after midnight in Zone A, two base-36 digits each.
const Y=__DATA__,EST=__EST__,ADD=__ADD__,OPENS='__OPENS__',CLOSED='__CLOSED__',METRO='__METRO__',$=i=>document.getElementById(i),AREA={N:'Northern',S:'Southern'};
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
// Deer seasons in data/season-dates.json: [name, units or "", first day, last day, 1 = published by the DNR]. The list isn't complete.
const S=__SEASONS__;
// The towns really across a line from where their hours are for: name, area and zone -> [the zone line's degree or 0, 1 = across the area line].
const EDGE=__EDGE__;
__LIGHT_JS__
const plainAt=m=>`${(Math.floor(m/60)+11)%12+1}:${String(m%60).padStart(2,'0')} ${m<720?'AM':'PM'}`,bigAt=m=>plainAt(m).replace(/ (\w+)$/,'<u>$1</u>');
const both=([o,c])=>`${plainAt(o)} to ${plainAt(c)}`.replace(/ (?=[AP]M)/g,'\u00a0');   // a time and its AM or PM stay together
const chicago=()=>{const p=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:'America/Chicago',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date()).map(x=>[x.type,x.value]));return{iso:`${p.year}-${p.month}-${p.day}`,min:p.hour*60+ +p.minute}};
const noon=iso=>new Date(iso+'T12:00:00Z'),next=iso=>new Date(+noon(iso)+864e5).toISOString().slice(0,10);
const name=iso=>noon(iso).toLocaleDateString('en-US',{timeZone:'UTC',weekday:'short',month:'short',day:'numeric'});
const hours=(iso,a,z)=>{const s=Y[iso.slice(0,4)]?.[a],i=Math.round((noon(iso)-noon(iso.slice(0,4)+'-01-01'))/864e5)*4;return s?[parseInt(s.substr(i,2),36)+ADD[z],parseInt(s.substr(i+2,2),36)+ADD[z]]:null};
const short=(iso,now)=>noon(iso).toLocaleDateString('en-US',{timeZone:'UTC',month:'short',day:'numeric',...(iso.slice(0,4)!==now.slice(0,4)&&noon(iso)-noon(now)>60*864e5?{year:'numeric'}:{})}).replace(' ','\u00a0');
// What the list has open today, one season a line (never "open" for a date the DNR hasn't published), then what it has next: within 30 days, or when nothing is open.
function seasons(d,over){   // over: today's hours have ended, and with them a season on its last day
  const on=p=>S.filter(s=>s[4]===p&&s[2]<=d&&(over?d<s[3]:d<=s[3])).sort((a,b)=>!!a[1]-!!b[1]||(a[3]<b[3]?-1:1)),bare=x=>x.replace(/ \([^)]*\)/g,''),a=on(1),e=on(0),all=a.concat(e),
    row=(n,small,at)=>`<li class="r"><span>${n}${small.filter(Boolean).map(x=>`<small>${x}</small>`).join('')}</span><i>${at}</i></li>`,
    key=s=>s[1]?bare(s[0]):s[0],to=s=>`to\u00a0${short(s[3],d)}`,
    // A season once: the statewide row's last day at the right, a unit with another one on a line under the name, as on /seasons/.
    say=(h,l)=>l.length?`<h2>${h}</h2><ul class="rows">${[...new Set(l.map(key))].map(n=>{const [m,...x]=l.filter(s=>key(s)===n);return row(n,[bare(m[1]),...x.map(s=>`${bare(s[1]).replace(/ only$/,'')}: ${to(s)}`)],to(m))}).join('')}</ul>`:'',
    al=all.filter(s=>/antlerless-only/i.test(s[0])).length,later=S.filter(s=>s[2]>d).sort((x,y)=>x[2]<y[2]?-1:x[2]>y[2]?1:0),
    ahead=later.filter(s=>s[2]===later[0][2]&&!(s[1]&&later.some(m=>!m[1]&&m[2]===s[2]&&m[0]===key(s)))&&(!all.length||noon(s[2])-noon(d)<=30*864e5));
  return say('Open today',a)+say('Expected to be open today, dates not yet published',e)+(al&&all.length>al?'<p class="nt">No bucks where an antlerless-only hunt is open.</p>':'')+
    (all.length?'':'<h2>Open today</h2><p>No deer season in our list is open today.</p>')+
    (ahead.length?`<h3 class="gl">Opens next</h3><ul class="rows">${ahead.map(([n,u,o,,p])=>row(u?bare(n):n,[bare(u),!p&&'Expected, not yet published'],o===next(d)?'Tomorrow':short(o,d))).join('')}</ul>`:'')}
let was='';
function show(){
  let z='E',a='N',place='',own=false;
  try{const s=localStorage.getItem('wiZone'),r=localStorage.getItem('wiRegion');if(/^[A-F]$/.test(s)){own=true;z=s;if(r==='S')a='S';place=localStorage.getItem('wiPlace')||''}}catch(e){}
  document.documentElement.classList.toggle('kept',own);
  const now=chicago(),today=hours(now.iso,a,z),over=!!today&&now.min>=today[1],key=[now.iso,now.min,own,a,z,place].join();if(key===was)return;was=key;
  // The day in the big type: today, or tomorrow once today's hours are over and tomorrow has a chart. The bar of light is only for a spot of one's own.
  const tom=next(now.iso),big=over&&hours(tom,a,z)?tom:now.iso,h=hours(big,a,z);
  $('today').hidden=!h;lightLeft($('lt'),own&&big===now.iso?h:null,now.min);
  if(h){$('day').textContent=big===tom?'Tomorrow':'Today';$('date').textContent=name(big);$('ended').hidden=!over||big===tom;$('o').innerHTML=bigAt(h[0]);$('c').innerHTML=bigAt(h[1])}
  $('spot').querySelector('span').innerHTML=own?esc(place||`${AREA[a]} area, Zone ${z}`):'Set your spot<small>On the hours page, to see your own times</small>';$('change').hidden=!own;
  const gone=c=>over?now.iso>=c:now.iso>c;$('past').hidden=!gone(CLOSED);if($('metro'))$('metro').hidden=gone(METRO);$('open').innerHTML=seasons(now.iso,over);
  const est=!!h&&EST.includes(big.slice(0,4));$('est').hidden=!est;if(est)$('est').textContent=`Estimated. The DNR hasn’t published its ${big.slice(0,4)} chart yet.`;
  const [l,x]=EDGE[place+a+z]||[0,0];$('edge').hidden=!l&&!x;
  $('edge').textContent=[l&&`${place} is by a zone line (${l}° W). On its other side, times are 4 minutes ${l===88+'ABCDEF'.indexOf(z)?'later':'earlier'}.`,x&&`${place} is by the Northern/Southern area line. On its other side, times are up to 9 minutes different.`].filter(Boolean).join(' ');
  // Opening day at the saved spot, and its row in the table.
  $('yo').hidden=!own;if(own)$('yo').innerHTML=`<span>${esc(place||'Your zone')}<small>${AREA[a]} area, Zone ${z}</small></span><b>${both(hours(OPENS,a,z))}</b>`;
  for(const c of document.querySelectorAll('#gun [data-z]')){const v=c.dataset.z;v.length<2?c.parentNode.classList.toggle('me',own&&v===z):0;c.classList.toggle('own',own&&(v===z||v===a+z))}}
// Very large text: the table of opening day is wider than the screen, scrolls in its box and says so.
if(typeof ResizeObserver!=='undefined'){const b=document.querySelector('#gun .sc'),o=new ResizeObserver(()=>b.classList.toggle('wide',b.scrollWidth>b.clientWidth+1));o.observe(b);o.observe(b.querySelector('.t'))}
show();setInterval(show,30000);document.addEventListener('visibilitychange',show);addEventListener('pageshow',show);
}
