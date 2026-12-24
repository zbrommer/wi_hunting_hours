{
// The zone of the spot saved on the hours page (this phone only: read, never changed or sent), and a town search: the list (towns.json, ours) is asked for once, when the box is first used. What is typed and picked stays in this page.
const ADD=__ADD__,$=i=>document.getElementById(i),q=$('q'),list=$('list'),AREA={N:'Northern',S:'Southern'};
// The towns near a zone or area line, or really across one: name, area and zone -> [the zone line's degree or 0, 1 = near the area line].
const EDGE=__EDGE__;
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
const norm=s=>s.toLowerCase().replace(/\bst\.?\s+/g,'saint ').replace(/\bmt\.?\s+/g,'mount ').replace(/[^a-z]/g,'');
// What is typed for a town, without a ZIP and the state after it ("Eau Claire, WI 54701"). "wi" by itself is the start of Wild Rose or Winter,
// unless a ZIP came with it; "Wisconsin" goes only after a comma or a town's whole name, not from "Lake Wisconsin", with a ZIP or without. The hours page has the same function.
const typed=s=>{const zip=/\d/.test(s);s=s.replace(/^[\s,]*wisc?\.?[\s,]*(?=\d)/i,'').replace(/\d[\d-]*/g,' ').replace(/[\s,]+$/,'');
  const m=/^(.*[^\s,])(\s*,\s*|\s+)([a-z]+)\.?$/i.exec(s);if(m&&'wisconsin'.startsWith(m[3].toLowerCase())&&(m[2].includes(',')||/^wis?c?$/i.test(m[3])||isTown(m[1])))s=m[1];
  return zip?s.replace(/^[\s,]*(wisc?|wi|wisconsin)[\s,.]*$/i,'').replace(/^[\s,]*wi[\s,.]+/i,''):s};
let T=null,asked=null;  // a town: [name, county, area, zone, the zone line it is close to or 0, 1 = near the area line, other spellings]
const isTown=s=>{const x=norm(s);return !!T&&T.some(t=>[t[0],...(t[6]||'').split('|')].some(v=>v&&norm(v)===x))};
// For a screen reader, once the typing has paused for a second, and only when it changed: how many towns are listed, or the line in their place.
let sayT;const say=n=>{clearTimeout(sayT);sayT=setTimeout(()=>{const p=list.querySelector('p'),s=p?p.textContent:!n||!list.innerHTML?'':n===1?'1 town found.':n>6?`${n} towns found. The first 6 are listed.`:`${n} towns found.`;if($('say').textContent!==s)$('say').textContent=s},1000)};
// The list is given up after 10 seconds, wherever it stopped.
const load=()=>{if(T||asked)return;const ac=new AbortController(),to=setTimeout(()=>ac.abort(),1e4);
  asked=fetch('towns.json',{signal:ac.signal}).then(r=>{if(!r.ok)throw new Error(r.status);return r.json()}).then(t=>{T=t;look()})
    .catch(()=>{asked=null;if(q.value.trim()){list.innerHTML='<p>The town list didn’t load. Check your signal.</p><button type="button" class="r" data-again>Try again</button>';say(0)}}).finally(()=>clearTimeout(to))};
function look(){
  say(0);
  // A ZIP or anything else without letters: say what to type (the list has no ZIPs).
  const x=norm(typed(q.value));if(x.length<2){list.innerHTML=/[^a-z.'’\s-]/i.test(q.value)?'<p>Type a town name.</p>':'';return}
  if(!T){list.innerHTML='<p>Loading the town list…</p>';load();return}
  const hits=[];T.forEach((t,i)=>{const n=[t[0],...(t[6]||'').split('|').filter(Boolean)].map(norm);const k=n.includes(x)?0:n.some(v=>v.startsWith(x))?1:n.some(v=>v.includes(x))?2:3;if(k<3)hits.push([k,i])});
  hits.sort((a,b)=>a[0]-b[0]||a[1]-b[1]);  // the whole name, then a name that starts so; the list has the larger towns first
  list.innerHTML=hits.slice(0,6).map(([,i])=>`<button type="button" class="r" data-i="${i}"><span>${esc(T[i][0])}</span><span>${esc(T[i][1])} Co.</span></button>`).join('')||'<p>No match. Try a nearby town.</p>';say(hits.length)}
// The answer: whose zone it is (n, by: its county, or that it is the saved spot), its letter, area, minutes and line warnings in the panel, its column on the map, its row in the table, its chart.
function show(n,by,a,z,line,near){
  $('who').textContent=n;$('own').textContent=by;$('zn').textContent=z;$('ar').textContent=AREA[a];$('mi').innerHTML=`${ADD[z]} <u>min</u>`;
  $('wz').hidden=!line;$('wz').innerHTML=line?`<b>This is close to a zone line</b> (${line}° W). If you’re hunting on the other side of it, use that zone.`:'';
  $('wa').hidden=!near;$('wa').innerHTML=near?'<b>This town is near the line between the Northern and Southern areas</b> (a county line). If you’re hunting in the next county, check its area.':'';
  for(const k of 'ABCDEF')$('z'+k).classList.toggle('on',k===z);
  document.querySelectorAll('.zt tbody tr').forEach((r,i)=>{const me='ABCDEF'[i]===z;r.classList.toggle('me',me);if(me)r.setAttribute('aria-current','true');else r.removeAttribute('aria-current')});
  $('kz').hidden=false;$('kz').querySelector('span').textContent=`Zone ${z}`;
  const c=$('tochart');c.setAttribute('href',c.getAttribute('href').split('#')[0]+`#${AREA[a].slice(0,5).toLowerCase()}-${z.toLowerCase()}`);c.querySelector('span').textContent=`See the chart for ${AREA[a]} area, Zone ${z}`;
  document.documentElement.classList.add('kept')}
// A town picked: it takes the place of the saved spot until the page is left. The box is empty again, and the focus goes to the answer.
let picked=false;
function pick(t){const [name,county,a,z,line,near]=t;picked=true;q.value='';list.innerHTML='';say(0);show(name,county+' County',a,z,line,near);$('ans').focus()}
// A row: a town, or "Try again" (the button goes, so the focus is put back in the box; the words said are cleared, so a second failure is heard too).
const go=b=>{if(b.dataset.i)return pick(T[+b.dataset.i]);$('say').textContent='';q.focus();load();look()};
q.addEventListener('focus',load);q.addEventListener('input',look);
q.addEventListener('keydown',e=>{if(e.key==='Escape'&&q.value){e.preventDefault();q.value='';look()}if(e.key!=='Enter')return;e.preventDefault();const b=list.querySelector('button');if(b)go(b)});
list.addEventListener('click',e=>{const b=e.target.closest('button');if(b)go(b)});
// Arrow keys go through the list, and up from the first town back to the box.
for(const el of [q,list])el.addEventListener('keydown',e=>{const d=e.key==='ArrowDown'?1:e.key==='ArrowUp'?-1:0,b=[...list.querySelectorAll('button')],i=b.indexOf(document.activeElement)+d;if(!d||!b.length||i<-1)return;e.preventDefault();(i<0?q:b[Math.min(i,b.length-1)]).focus()});
// The saved spot, read again when the page comes back into view (the hours page may have changed it), until a town is picked here. A place that is no town ("Near Wausau",
// "Around Wausau", coordinates, or a zone picked by hand): how close it is to a line isn't known here.
function saved(){
  if(picked)return;document.documentElement.classList.remove('kept');
  try{const s=localStorage.getItem('wiZone'),r=localStorage.getItem('wiRegion'),p=localStorage.getItem('wiPlace')||'';
    if(/^[A-F]$/.test(s)&&/^[NS]$/.test(r)){const k=p+r+s,e=Object.prototype.hasOwnProperty.call(EDGE,k)?EDGE[k]:[0,0];show(p||'Your saved spot',p&&'Your saved spot',r,s,e[0],e[1]);
      if(!e[0]&&!e[1]&&/^$|^(Near|Around) |\d/.test(p)){$('wz').hidden=false;$('wz').textContent='If your spot is close to a line on the map, check which side of it you hunt.'}}}catch(e){}}
saved();addEventListener('pageshow',saved);
// Paper has the map's words and the Northern counties, in browsers too that print a closed row closed; after it the row is as it was
const nc=$('mapd').parentNode;let shut=false;addEventListener('beforeprint',()=>{shut=shut||!nc.open;nc.open=true});addEventListener('afterprint',()=>{if(shut)nc.open=shut=false});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)saved()});
}
