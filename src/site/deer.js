{
// Today's and tomorrow's deer hours for the spot saved on the hours page (this phone only: read, never changed or sent), else an example.
// Y[year][area] = per day the opening, then the closing time: minutes after midnight in Zone A, two base-36 digits each.
const Y=__DATA__,EST=__EST__,ADD=__ADD__,CLOSED='__CLOSED__',$=i=>document.getElementById(i),AREA={N:'Northern',S:'Southern'};
const time=m=>`${(Math.floor(m/60)+11)%12+1}:${String(m%60).padStart(2,'0')} ${m<720?'AM':'PM'}`;
const chicago=()=>{const p=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:'America/Chicago',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date()).map(x=>[x.type,x.value]));return{iso:`${p.year}-${p.month}-${p.day}`,min:p.hour*60+ +p.minute}};
const noon=iso=>new Date(iso+'T12:00:00Z'),next=iso=>new Date(+noon(iso)+864e5).toISOString().slice(0,10);
const name=iso=>noon(iso).toLocaleDateString('en-US',{timeZone:'UTC',weekday:'short',month:'short',day:'numeric'});
const hours=(iso,a,z)=>{const s=Y[iso.slice(0,4)]?.[a],i=Math.round((noon(iso)-noon(iso.slice(0,4)+'-01-01'))/864e5)*4;return s?[parseInt(s.substr(i,2),36)+ADD[z],parseInt(s.substr(i+2,2),36)+ADD[z]]:null};
let was='';
function show(){
  let z='E',a='N',place='',own=false;
  try{const s=localStorage.getItem('wiZone'),r=localStorage.getItem('wiRegion');if(/^[A-F]$/.test(s)){own=true;z=s;if(r==='S')a='S';place=localStorage.getItem('wiPlace')||''}}catch(e){}
  const now=chicago(),days=[['Today',now.iso],['Tomorrow',next(now.iso)]].map(([w,d])=>[w,d,hours(d,a,z)]).filter(x=>x[2]),over=days[0]&&days[0][0]==='Today'&&now.min>=days[0][2][1];
  const key=[now.iso,over,own,a,z,place].join();if(key===was)return;was=key;
  $('today').hidden=!days.length;$('past').hidden=now.iso<=CLOSED;
  $('spot').textContent=own?`${place?place+': ':''}${AREA[a]} area, Zone ${z}`:`Example: ${AREA[a]} area, Zone ${z} (Eau Claire area). Set your spot on the hours page to see your own times.`;
  $('rows').innerHTML=days.map(([w,d,[o,c]])=>`<tr><th scope="row">${w}<small>${name(d)}${over&&w==='Today'?'. Over for today':''}</small></th><td>${time(o)}</td><td>${time(c)}</td></tr>`).join('');
  const e=days.find(x=>EST.includes(x[1].slice(0,4)));$('est').hidden=!e;if(e)$('est').textContent=`Estimated. The DNR hasn’t published its ${e[1].slice(0,4)} chart yet.`}
show();setInterval(show,30000);document.addEventListener('visibilitychange',show);addEventListener('pageshow',show);
}
