// ---- WX1: wind at the spot ----
// One forecast file for all of Wisconsin (/map/wx/wi.bin on our own domain, from NOAA's National Blend of Models, made
// every 3 hours in AWS; layout: FORMAT.md in wi-hours-removals). Every phone asks for the same address, and the phone works
// out the wind at the spot by itself: nothing about the spot is ever in a request, a count, a log or in what is stored.
// It is asked for only once a spot is open (never at page start), when the kept copy is over 3 hours old, and never kept by
// the browser's own cache or the service worker, so the one copy here is the only one.
// FROM and TO: the file, `from` and every word say where the wind comes FROM (the usual way). Arrows point where it is
// GOING, so to = from + 180: that is where scent goes. Turning one of them round is the worst mistake this file can make;
// check_wx1 holds both to real airport reports.
const WXURL=location.protocol==='capacitor:'?'https://wishootinghours.com/map/wx/wi.bin':new URL('wx/wi.bin',location.href).href;
const WXH=36e5,WX_STALE=3*WXH,WX_GAP=5*6e4,WX_WAIT=2e4,WX_LIGHT=5,WX_END='wiWindEnd';
// WX: the forecast in use (wxDecode's answer + fetched). WXAT: the open spot, in memory only. WXGONE: the copy ran out and
// was deleted. WXTRY: the last time the file was asked for. WXRAN: a copy ran out before this open; it
// is said once a newer file can't be had, never while one is on its way. WXREAD: the kept copy was looked for, and storage answered.
// WXNET: the file is being asked for. WXOFF: the last answer was the "off" file. WXOPEN: the hours are open.
let WX=null,WXAT=null,WXGONE=false,WXTRY=0,WXREAD=false,WXRAN=false,WXNET=false,WXOFF=false,WXBUSY=null,WXOPEN=false,WXMK=null;

// The file's bytes: {off:true}, or {run, end, at(lat, lng)}; throws on anything that isn't exactly the layout, so a damaged
// file or a sign-in page is never shown and never replaces the copy.
function wxDecode(buf){const b=new Uint8Array(buf),v=new DataView(buf),no=w=>{throw new Error('wind '+w)};
  if(b.length<52||v.getUint32(0)!==0x57495758)no('file');if(b[4]!==1)no('version');if(v.getUint32(40,true)!==b.length)no('length');
  let c=-1;for(let i=0;i<b.length-4;i++){c^=b[i];for(let k=0;k<8;k++)c=(c>>>1)^(0xEDB88320&-(c&1))}
  if(v.getUint32(b.length-4,true)!==~c>>>0)no('checksum');if(b[5]===0)return{off:true};if(b[5]!==1)no('kind');
  const run=v.getUint32(8,true)*1000,la0=v.getInt32(16,true)/1e6,lo0=v.getInt32(20,true)/1e6,dla=v.getUint32(24,true)/1e6,dlo=v.getUint32(28,true)/1e6,
    ny=v.getUint16(32,true),nx=v.getUint16(34,true),nt=v.getUint16(36,true),st=v.getUint16(6,true),n=ny*nx;
  if(b[38]!==5||nt<1||ny<2||nx<2||!(dla>0)||!(dlo>0)||st!==48+nt||b.length!==st+5*nt*n+4)no('layout');
  const hrs=[...b.subarray(48,48+nt)];if(hrs.some((h,i)=>i&&h<=hrs[i-1]))no('hours');
  // Each hour after a field's first is stored as its change from the hour before it.
  const d=b.slice(st,b.length-4);for(let f=0;f<5;f++)for(let i=f*nt*n+n,e=(f+1)*nt*n;i<e;i++)d[i]+=d[i-n];
  // Every hour at one place, from the four grid points around it; directions are averaged as arrows (350 and 10 make 0).
  const at=(lat,lng)=>{let y=(lat-la0)/dla,x=(lng-lo0)/dlo;if(!(y>-1e-6&&y<ny-1+1e-6&&x>-1e-6&&x<nx-1+1e-6))return null;y=Math.max(0,y);x=Math.max(0,x);
    const r=Math.min(Math.floor(y),ny-2),q=Math.min(Math.floor(x),nx-2),ty=y-r,tx=x-q,p=r*nx+q,W=[[p,(1-ty)*(1-tx)],[p+1,(1-ty)*tx],[p+nx,ty*(1-tx)],[p+nx+1,ty*tx]];
    return hrs.map((h,t)=>{const mix=f=>{let s=0;for(const [g,w] of W){const z=d[(f*nt+t)*n+g];if(z===255)return null;s+=w*z}return s};
      let e=0,s=0;for(const [g,w] of W){const a=d[t*n+g]*Math.PI/18;e+=w*Math.sin(a);s+=w*Math.cos(a)}const rain=mix(4);
      return{time:run+h*WXH,from:Math.hypot(e,s)<1e-6?null:(Math.atan2(e,s)*180/Math.PI+360)%360,mph:mix(1),gust:mix(2),temp:mix(3)-100,rain:rain===null?null:rain*10}})};
  return{off:false,run,end:run+hrs[nt-1]*WXH,at}}

// ---- the one kept copy ----
// Its own small database: key 'cur', and 'new' only while a new file is read back. The time it runs out also sits in
// localStorage, so the next open of the page deletes an old copy without reading it (windSweep). It is 0 from before a copy is
// deleted until it is gone: a copy that couldn't be deleted (an "off" file came) is never shown and is swept at the next open.
const wxDb=()=>new Promise((ok,no)=>{const r=indexedDB.open('wiWind',1);r.onupgradeneeded=()=>r.result.createObjectStore('f',{keyPath:'k'});
  r.onblocked=()=>no(new Error('wind blocked'));r.onsuccess=()=>{r.result.onversionchange=()=>r.result.close();ok(r.result)};r.onerror=()=>no(r.error)});
async function wxDo(fn){let db=null,to=0;try{return await Promise.race([(async()=>{db=await wxDb();return fn(db)})(),new Promise((_,no)=>{to=setTimeout(()=>no(new Error('wait')),6e3)})])}finally{clearTimeout(to);if(db)db.close()}}
const wxGet=(db,k)=>tx(db,'readonly',s=>s.get(k),'f');
const wxEnd=v=>{try{if(v===undefined)return localStorage.getItem(WX_END);localStorage.setItem(WX_END,v)}catch(e){}return null};
// null: no copy, or one that is damaged or withdrawn; throws when the phone's storage didn't answer (asked again then).
async function windKept(){if(wxEnd()==='0')return null;const o=await wxDo(db=>wxGet(db,'cur'));if(!o)return null;
  let d;try{d=wxDecode(o.buf)}catch(e){console.warn('Wind copy damaged:',e&&e.name);return null}return d.off?null:{...d,fetched:+o.fetched||0}}
// The old copy is replaced only after the new one was read back whole.
async function windKeep(buf,d){try{
    if(!localStorage.getItem(WX_END))localStorage.setItem(WX_END,d.end);
    await wxDo(async db=>{await tx(db,'readwrite',s=>s.put({k:'new',buf,fetched:d.fetched}),'f');const o=await wxGet(db,'new');
      if(!o||wxDecode(o.buf).run!==d.run)throw new Error('readback');
      await tx(db,'readwrite',s=>{s.put({k:'cur',buf:o.buf,fetched:d.fetched});s.delete('new')},'f')});
    localStorage.setItem(WX_END,d.end)}
  catch(e){console.warn('Wind copy not kept:',e&&e.name)}}
async function windDrop(){wxEnd(0);try{await wxDo(db=>tx(db,'readwrite',s=>{s.delete('cur');s.delete('new')},'f'));localStorage.removeItem(WX_END)}catch(e){console.warn('Wind copy not deleted:',e&&e.name)}}
function windSweep(){try{const e=localStorage.getItem(WX_END);if(e!==null&&!(+e>Date.now())){if(e!=='0')WXRAN=true;windDrop()}}catch(e){}}

// ---- getting it ----
// Given up after 20 s without a byte, not 20 s in all: on one bar the file (about 150 KB) takes longer than that.
async function windFetch(){const ac=new AbortController();let to=0;const arm=()=>{clearTimeout(to);to=setTimeout(()=>ac.abort(),WX_WAIT)};arm();
  try{const r=await fetch(WXURL,{credentials:'omit',cache:'no-store',signal:ac.signal});if(!r.ok)throw new Error('HTTP '+r.status);
    if(!r.body||!r.body.getReader)return await r.arrayBuffer();
    const rd=r.body.getReader(),parts=[];for(;;){arm();const{done,value}=await rd.read();if(done)break;parts.push(value)}return await new Blob(parts).arrayBuffer()}finally{clearTimeout(to)}}
// The forecast in use ran out: another tab may have kept a newer one since; only a copy that ran out too is deleted.
async function windOld(){if(!WX||Date.now()<=WX.end)return;let k;try{k=await windKept()}catch(e){WX=null;WXGONE=true;return}
  if(k&&k.end>=Date.now()){WX=k;return}WX=null;WXGONE=true;await windDrop()}
// Shows the kept copy first, then asks for a newer one when it is over 3 hours old. One at a time, at most every 5 minutes.
function windLoad(){return WXBUSY||(WXBUSY=(async()=>{
  if(!WXREAD)try{const k=await windKept();WXREAD=true;if(k&&(!WX||k.run>WX.run))WX=k}catch(e){console.warn('Wind copy not read:',e&&e.name)}
  await windOld();windPaint();
  const none=()=>{if(!WX&&WXRAN)WXGONE=true},now=Date.now(),old=WX?now-WX.fetched:Infinity;if((old>=0&&old<=WX_STALE)||Math.abs(now-WXTRY)<WX_GAP||navigator.onLine===false)return none();
  WXTRY=now;WXNET=true;let buf,d;try{buf=await windFetch();d=wxDecode(buf);WXOFF=d.off}catch(e){console.warn('Wind not loaded:',e&&e.name);return none()}finally{WXNET=false}
  // Off: the copy goes and wind hides until a real file is back.
  if(d.off){WX=null;WXGONE=WXRAN=false;windPaint();await windDrop();return}
  // An edge that still has the file before ours: keep ours, and don't ask again for 3 hours.
  if(WX&&d.run<WX.run){WX.fetched=now;return}
  if(now>d.end){WXGONE=true;return}
  WX={...d,fetched:now};WXGONE=WXRAN=false;windPaint();await windKeep(buf,WX)
})().catch(e=>console.warn('Wind:',e&&e.name)).finally(()=>{WXBUSY=null;windPaint()}))}

// ---- what it says ----
const WX8=[['N','north'],['NE','northeast'],['E','east'],['SE','southeast'],['S','south'],['SW','southwest'],['W','west'],['NW','northwest']];
const wx8=deg=>WX8[Math.round(deg/45)%8],wxTo=r=>(r.from+180)%360,wxLight=r=>r.from===null||r.mph<WX_LIGHT;
const WXF=new Intl.DateTimeFormat('en-US',{timeZone:'America/Chicago',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
const wxLocal=ms=>{const p=Object.fromEntries(WXF.formatToParts(new Date(ms)).map(x=>[x.type,x.value]));return{iso:`${p.year}-${p.month}-${p.day}`,min:+p.hour*60+ +p.minute}};
const wxHour=min=>plain(min).replace(':00',''),wxDay=iso=>new Date(iso+'T12:00:00Z').toLocaleDateString('en-US',{timeZone:'UTC',weekday:'long'});
// Age counts from when the forecast was made, never from the download.
function wxAge(run,now){const h=Math.floor((now-run)/WXH),t=wxLocal(run),td=wxLocal(now).iso,up=' Open the map with signal to update.';
  if(h>=24)return{old:2,text:`Old forecast, from ${wxDay(t.iso)} ${wxHour(t.min)}.`+up};
  if(h>=12)return{old:1,text:`Forecast is ${h} hours old.`+up};
  return{old:0,text:`Forecast from ${wxHour(t.min)} ${t.iso===td?'today':'yesterday'}.`}}
// The whole state for a spot at a moment, without the page: null = show nothing; msg = one line, no arrow; else line (the hour
// the arrow is for), age and days (the hours from one hour before opening to one after closing, today and the next two days,
// in the spot's zone and the chosen hunt; only hours the file has, and only ones still to come).
// The file gives the chance of rain or snow for the hour that ENDS at each time; a row shows the hour that STARTS at its time,
// so it takes the next hour's. Blank where the file has no value for exactly that hour (the last hourly row and later).
const wxRain=l=>l.map((r,i)=>{const n=l[i+1];return{...r,rain:n&&n.time-r.time===WXH?n.rain:null}});
const WX_NONE='No current forecast. Open the map with signal to get one.';
function windView(w,at,now,gone){
  if(!w||now>w.end)return gone||w?{msg:WX_NONE}:null;
  if(w.run>now)return{msg:'This phone’s clock looks wrong, so the wind can’t be shown. Check the date and time.'};
  const all=w.at(at.lat,at.lng);if(!all)return null;
  const td=wxLocal(now).iso,rows=wxRain(all).filter(r=>r.time>now-WXH/2).map(r=>({...r,...wxLocal(r.time)})),days=[];
  for(let i=0;i<3;i++){const iso=addDays(td,i),t=hoursFor(at.kind,iso,at.rg,at.zn);if(!t)continue;
    const l=rows.filter(r=>r.iso===iso&&r.min>=t[0]-60&&r.min<=t[1]+60);if(l.length)days.push({iso,t,rows:l,name:i?i>1?sname(iso):'Tomorrow, '+sname(iso):'Today'})}
  const age=wxAge(w.run,now);if(!days.length)return{msg:'No wind forecast for the next hunting hours. '+age.text};
  const r=days[0].rows[0],when=r.time<=now+WXH/2&&age.old<2?'Now':wxHour(r.min)+(r.iso===td?'':r.iso===addDays(td,1)?' tomorrow':' '+wxDay(r.iso));
  return{r,when,age,days,end:wxLocal(w.end)}}
const WXLT='Light wind. Direction can’t be trusted.';
// One hour in words: [shown, read out]. gusts only when they are above the wind.
function wxWords(v){const r=v.r,m=Math.round(r.mph),g=Math.round(r.gust),gu=g>m?`, gusts ${g}`:'';if(wxLight(r))return[`${v.when}: ${WXLT}`,''];
  return[`${v.when}: Wind from the ${wx8(r.from)[0]}, ${m} mph${gu}`,`${v.when}: Wind from the ${wx8(r.from)[1]}, ${m} miles an hour${gu}. Your scent goes ${wx8(wxTo(r))[1]}.`]}
// The arrow points up (north) before it is turned to where the wind is going. A hollow circle = light wind, no direction.
const wxIcon=r=>`<svg class="wa" viewBox="0 0 24 24" aria-hidden="true">${wxLight(r)?'<circle cx="12" cy="12" r="7" fill="none" stroke="currentColor" stroke-width="2.5"/>':`<path transform="rotate(${Math.round(wxTo(r))} 12 12)" d="M12 1.5 18.5 10H14v12.5h-4V10H5.5z" fill="currentColor"/>`}</svg>`;
const wxRow=r=>{const L=wxLight(r),m=L?Math.floor(r.mph):Math.round(r.mph);
  return`<tr><th scope="row">${wxHour(r.min)}</th><td class="wd">${wxIcon(r)}${L?'<span>Light</span><span class="vh"> wind, direction can’t be trusted</span>':`<span aria-hidden="true">${wx8(r.from)[0]}</span><span class="vh">from the ${wx8(r.from)[1]}</span>`}</td><td>${m}</td><td>${Math.round(r.gust)}</td><td>${Math.round(r.temp)}°</td><td>${r.rain===null?'<span class="vh">not given</span>':Math.round(r.rain/10)*10+'%'}</td></tr>`};
const wxTable=v=>'<h3>Wind for your hours</h3><p class="fine">Letters say where the wind comes from. Arrows show where your scent goes.</p>'+
  v.days.map(d=>`<table class="wt"><caption>${d.name} <small>legal ${plain(d.t[0])} to ${plain(d.t[1])}</small></caption><thead><tr><th scope="col">Time</th><th scope="col">From</th><th scope="col"><span aria-hidden="true">mph</span><span class="vh">Wind, miles an hour</span></th><th scope="col">Gust</th><th scope="col">Temp</th><th scope="col"><span aria-hidden="true">Precip</span><span class="vh">Chance of rain or snow</span></th></tr></thead><tbody>${d.rows.map(wxRow).join('')}</tbody></table>`).join('')+
  `<p class="fine">This forecast ends ${wxDay(v.end.iso)} at ${wxHour(v.end.min)}. After 48 hours, rows are 3 hours apart.</p><p class="fine"><b>Forecast for the area, not your tree.</b> Hills, valleys, water and trees turn the wind. Check it where you sit. Precip is the chance of rain or snow in the hour after each time. Other forecasts can read higher.</p><p class="fine">Based on NOAA/National Weather Service data. Not for storm warnings: check <a href="https://www.weather.gov" target="_blank" rel="noopener">weather.gov</a>.</p>`;

// ---- on the page ----
// Hooks in show(): windLine() puts the empty line above the buttons where there is room, else under them (a short phone's
// peek is full with the hours and Use for hours); the hours go under the buttons, so they never push them down.
const windRoom=()=>WIDE.matches||innerHeight>740;
const windLine=top=>top===windRoom()?'<div class="wind" id="wind" hidden></div>':'';
const windMore='<div class="windmore" id="windmore" aria-live="off" hidden></div>';
function windAt(lat,lng,rg,zn,k){try{if(!WXAT||WXAT.lat!==lat||WXAT.lng!==lng)WXOPEN=false;WXAT={lat,lng,rg,zn,kind:k};windPaint();windLoad()}catch(e){windHide(e)}}
// Each minute with a spot open (liveTick): the hour, the age, the end of the copy, a newer file.
function windTick(){if(!WXAT)return;try{windPaint();if(!document.hidden)windLoad()}catch(e){windHide(e)}}
function windHide(e){if(e)console.error('WX1 wind',e);for(const i of ['wind','windmore']){const x=$(i);if(x)x.hidden=true}windArrow(null)}
// A sheet the hunter has scrolled: the button row stays where it is on screen when the line above it comes, grows or goes.
function windStay(){const p=$('panel'),g=p.scrollTop>0&&p.querySelector('.go1'),y=g?g.getBoundingClientRect().top:0;
  return()=>{fitSheet();const d=g?g.getBoundingClientRect().top-y:0;if(d)p.scrollTop+=d}}
function windPaint(){const box=$('wind'),more=$('windmore');if(!WXAT||!box||!more)return;
  try{const off=!WX&&WXREAD&&!WXBUSY&&navigator.onLine===false&&location.protocol!=='capacitor:',v=windView(WX,WXAT,Date.now(),WXGONE||off);
    const stay=windStay();if(!v){const was=!box.hidden;windHide();if(was)stay();return}
    let h,m='';if(v.msg)h=`<p class="wl old">${v.msg}</p>`;
    else{const [a,b]=wxWords(v);m=wxTable(v);
      h=`<button type="button" class="wl${['',' old',' old2'][v.age.old]}" id="windbtn" aria-expanded="false" aria-controls="windmore">${wxIcon(v.r)}<span class="wx"><b${b?' aria-hidden="true"':''}>${a}</b>${b?`<span class="vh">${b} </span>`:''}<small>${wxLight(v.r)?'':'Arrow shows where your scent goes. '}${v.age.text}</small></span><svg class="wc" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></button>`}
    // Written only when it changed, so nothing is read out twice; the button keeps the focus.
    const inBtn=document.activeElement&&document.activeElement.id==='windbtn',diff=box.innerHTML===''||box.wxh!==h;
    if(diff){box.innerHTML=h;box.wxh=h;if(inBtn&&$('windbtn'))$('windbtn').focus()}
    if(more.wxh!==m){more.innerHTML=m;more.wxh=m}
    const bt=$('windbtn');if(bt)bt.setAttribute('aria-expanded',!!m&&WXOPEN);
    const was=box.hidden;box.hidden=false;more.hidden=!m||!WXOPEN;windArrow(v.msg?null:v.r,!v.msg&&v.age.old>1);if(diff||was)stay()}
  catch(e){windHide(e)}}
// Hours left open under a sheet that was made small again: the tap shows them, it doesn't close them.
function windTap(e){if(!e.target.closest('#windbtn'))return;WXOPEN=!(WXOPEN&&(WIDE.matches||$('spot').classList.contains('full')));windPaint();
  if(WXOPEN){if(!WIDE.matches)spotFull(true);$('windmore').scrollIntoView({block:'nearest'})}else fitSheet()}
$('panel').addEventListener('click',windTap);
// The arrow on the map, around the pin, turned with the map; grey (.wf) for a forecast a day or more old. Taps go through it.
function windArrow(r,fade){if(WXMK&&(!r||WXMK.map!==map)){WXMK.mk.remove();WXMK=null}if(!r||!map)return;
  if(!WXMK){const el=document.createElement('div');el.className='wmk';el.setAttribute('aria-hidden','true');WXMK={map,el,mk:new maplibregl.Marker({element:el,rotationAlignment:'map'}).setLngLat([WXAT.lng,WXAT.lat]).addTo(map)}}
  const L=wxLight(r);WXMK.mk.setLngLat([WXAT.lng,WXAT.lat]).setRotation(L?0:Math.round(wxTo(r)));const s=`<svg${fade?' class="wf"':''} viewBox="0 0 96 96">`;if(WXMK.s!==s+L){WXMK.s=s+L;
    WXMK.el.innerHTML=s+(L?'<circle class="wo" cx="48" cy="48" r="25"/><circle class="wi" cx="48" cy="48" r="25"/></svg>':'<path d="M48 3 62 20h-8v13H42V20h-8z"/></svg>')}}
// The room panPin leaves under the pin: 48 px while the open spot's arrow is on the map or on its way (a kept copy still
// to be read, or the file being asked for or about to be), else 12.
const windHas=()=>!!WX&&Date.now()<=WX.end;
const windSoon=()=>{const now=Date.now();return!!WXAT&&!!$('wind')&&!windHas()&&(!WXREAD&&+wxEnd()>now||WXNET||!WXOFF&&navigator.onLine!==false&&Math.abs(now-WXTRY)>=WX_GAP)};
const windDn=()=>WXAT&&$('wind')&&(windHas()?WXMK:windSoon())?48:12;
// WX1d: how much taller a phone's sheet gets when the line on its way comes (its usual height; under the buttons it adds nothing).
const windGrow=()=>!WIDE.matches&&windRoom()&&windSoon()&&$('wind').hidden?90:0;
// The spot closed, or something else is in the panel.
new MutationObserver(()=>{if(!$('wind')){WXAT=null;windArrow(null)}}).observe($('panel'),{childList:true});
addEventListener('online',()=>{WXTRY=0;if(WXAT)windLoad()});
// Also when the page is looked at again: it can stay open for days. With a spot open, windOld sees to it.
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&!WXAT&&!WXBUSY)windSweep()});
windSweep();
