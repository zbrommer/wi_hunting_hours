// ---- WX1: wind at the spot ----
// One forecast file for all of Wisconsin (/map/wx/wi.bin on our own domain, from NOAA's National Blend of Models, made
// every 3 hours in AWS; layout: FORMAT.md in wi-hours-removals). Every phone asks for the same address, and the phone works
// out the wind at the spot by itself: nothing about the spot is ever in a request, a count, a log or in what is stored.
// It is asked for only once a spot is open (never at page start), when the kept copy is over 3 hours old, and never kept by
// the browser's own cache or the service worker, so the one copy here is the only one.
// FROM and TO: the file, `from` and every word say where the wind comes FROM (the usual way). Arrows (in the hours) point where it is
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
const wxHour=min=>plain(min).replace(':00',''),wxDay=(iso,w='long')=>new Date(iso+'T12:00:00Z').toLocaleDateString('en-US',{timeZone:'UTC',weekday:w});
// Age counts from when the forecast was made, never from the download.
function wxAge(run,now){const h=Math.floor((now-run)/WXH),t=wxLocal(run),td=wxLocal(now).iso,up=' Open the map with signal to update.';
  if(h>=24)return{old:2,text:`Old forecast, from ${wxDay(t.iso)} ${wxHour(t.min)}.`+up};
  if(h>=12)return{old:1,text:`Forecast is ${h} hours old.`+up};
  return{old:0,text:`Forecast from ${wxHour(t.min)} ${t.iso===td?'today':'yesterday'}.`}}
// The whole state for a spot at a moment, without the page: null = show nothing; msg = one line, no tag; else r (the hour
// the line and the tag are for), age and days (the hours from one hour before opening to one after closing, today and the next two days,
// in the spot's zone and the hunt whose hours the card has that day, at.kind(iso): 'deer' = waterfowl is picked and not open, so they are deer hours and the table says so; only hours the file has, and only ones still to come).
// The file gives the chance of rain or snow for the hour that ENDS at each time; a row shows the hour that STARTS at its time,
// so it takes the next hour's. Blank where the file has no value for exactly that hour (the last hourly row and later).
const wxRain=l=>l.map((r,i)=>{const n=l[i+1];return{...r,rain:n&&n.time-r.time===WXH?n.rain:null}});
const WX_NONE='No current forecast. Open the map with signal to get one.';
function windView(w,at,now,gone){
  if(!w||now>w.end)return gone||w?{msg:WX_NONE}:null;
  if(w.run>now)return{msg:'This phone’s clock looks wrong, so the wind can’t be shown. Check the date and time.'};
  const all=w.at(at.lat,at.lng);if(!all)return null;
  const td=wxLocal(now).iso,rows=wxRain(all).filter(r=>r.time>now-WXH/2).map(r=>({...r,...wxLocal(r.time)})),days=[];
  for(let i=0;i<3;i++){const iso=addDays(td,i),k=at.kind.call?at.kind(iso):at.kind,deer=k==='deer',t=hoursFor(deer?'big':k,iso,at.rg,at.zn);if(!t)continue;
    const l=rows.filter(r=>r.iso===iso&&r.min>=t[0]-60&&r.min<=t[1]+60);if(l.length)days.push({iso,t,deer,near:!!at.near&&at.near(iso),rows:l,name:i?i>1?sname(iso):'Tomorrow, '+sname(iso):'Today'})}
  const age=wxAge(w.run,now);if(!days.length)return{msg:'No wind forecast for the next hunting hours. '+age.text};
  const r=days[0].rows[0],nw=r.time<=now+WXH/2&&age.old<2,h=nw?'Now':wxHour(r.min),other=!!at.iso&&at.iso!==td,full=h+(nw||r.iso===td&&!other?'':r.iso===td?' today':r.iso===addDays(td,1)?' tomorrow':' '+wxDay(r.iso));
  // The card's own hours are for that day too (at.iso): the day isn't said twice on screen; today's hour under tomorrow's card says "today". Read out it always is (full).
  return{r,when:r.iso===at.iso?h:full,full,age,days,end:wxLocal(w.end)}}
const WXLT='Light wind. Direction can’t be trusted.';
// One hour in words: [shown, its small words, read out]. gusts only when they are above the wind.
function wxWords(v){const r=v.r,m=Math.round(r.mph),g=Math.round(r.gust),gu=g>m?`, gusts ${g}`:'',at=v.when==='Now'?'Now':'At '+v.when;if(wxLight(r))return['Light wind, under 5 mph',`${at}. Direction can’t be trusted.`,`${v.full}: ${WXLT}`];
  return[`${wx8(r.from)[0]} wind, ${m} mph${gu}`,`${at}, <span class="nb">scent goes ${wx8(wxTo(r))[1]}</span>`,`${v.full}: Wind from the ${wx8(r.from)[1]}, ${m} miles an hour${gu}. Your scent goes ${wx8(wxTo(r))[1]}.`]}
// The arrow points up (north) before it is turned to where the wind is going. A hollow circle = light wind, no direction.
const wxIcon=r=>`<svg class="wa" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${wxLight(r)?'<circle cx="8" cy="8" r="4.5"/>':`<path transform="rotate(${Math.round(wxTo(r))} 8 8)" d="M8 14V2M4.8 5.2 8 2l3.2 3.2"/>`}</svg>`;
const wxRow=r=>{const L=wxLight(r),m=L?Math.floor(r.mph):Math.round(r.mph);
  return`<tr><th scope="row">${wxHour(r.min)}</th><td class="wd">${wxIcon(r)}${L?'<span>Light</span><span class="vh"> wind, direction can’t be trusted</span>':`<span aria-hidden="true">${wx8(r.from)[0]}</span><span class="vh">from the ${wx8(r.from)[1]}</span>`}</td><td>${m}</td><td>${Math.round(r.gust)}</td><td>${Math.round(r.temp)}°</td><td>${r.rain===null?'<span class="vh">not given</span>':Math.round(r.rain/10)*10+'%'}</td></tr>`};
// The hours of one day (day: the one chosen; the first when it has none any more), with a button for each day.
const wxTable=(v,day)=>{const d=v.days.find(x=>x.iso===day)||v.days[0];
  return`<div class="days" role="group" aria-label="Day">${v.days.map((x,i)=>`<button type="button" data-wxd="${x.iso}" aria-pressed="${x===d}">${x.name.startsWith('To')?x.name.split(',')[0]:wxDay(x.iso,'short')}</button>`).join('')}</div>`+
  `<table class="wt"><caption>${d.name}: ${d.near?(d.deer?'deer hours nearby':'hours nearby'):d.deer?'deer hours':'legal'} ${plain(d.t[0])} to ${plain(d.t[1])}</caption><thead><tr><th scope="col">Time</th><th scope="col">From</th><th scope="col"><span aria-hidden="true">mph</span><span class="vh">Wind, miles an hour</span></th><th scope="col">Gust</th><th scope="col">Temp</th><th scope="col"><span class="vh">Chance of </span><span class="cap">rain or snow</span></th></tr></thead><tbody>${d.rows.map(wxRow).join('')}</tbody></table>`+
  `<p class="fine">Letters show where the wind comes from, and arrows where your scent goes. The forecast is for the area, not your tree: hills, trees and water turn the wind. Not for storm warnings: check <a href="https://www.weather.gov" target="_blank" rel="noopener">weather.gov</a>.</p><p class="fine">${v.age.text} It ends ${wxDay(v.end.iso)} at ${wxHour(v.end.min)}. After 48 hours, rows are 3 hours apart. Rain or snow is the chance in the hour after each time; other forecasts can read higher. Based on NOAA/National Weather Service data.</p>`};

// ---- on the page ----
// In show(): the line and, under it, the hours it opens. WXDAY: the day chosen there.
const windBox='<div class="wind" id="wind" hidden></div><div class="windmore" id="windmore" aria-live="off" hidden></div>',WINDP='M3 9h11a3 3 0 1 0-3-3M3 13h15a3 3 0 1 1-3 3M3 17h7a2 2 0 1 1-2 2';
let WXDAY='';
function windAt(lat,lng,rg,zn,k){try{if(!WXAT||WXAT.lat!==lat||WXAT.lng!==lng){WXOPEN=false;WXDAY=''}WXAT={lat,lng,rg,zn,kind:k,near:iso=>SPOTLV&&SPOTLV.iso===iso?!!nearOn(iso,[lat,lng]):shutOn(iso,lat,lng)};windPaint();windLoad()}catch(e){windHide(e)}}
// Each minute with a spot open (liveTick): the hour, the age, the end of the copy, a newer file.
function windTick(){if(!WXAT)return;try{windPaint();if(!document.hidden)windLoad()}catch(e){windHide(e)}}
function windHide(e){if(e)console.error('WX1 wind',e);for(const i of ['wind','windmore']){const x=$(i);if(x)x.hidden=true}windTag(null)}
// A card the hunter has scrolled: what is under the line stays where it is on screen when the line comes, grows or goes.
function windStay(){const p=$('panel'),g=p.scrollTop>0&&p.querySelector('#landbtn'),y=g?g.getBoundingClientRect().top:0;
  return()=>{fitSheet();const d=g?g.getBoundingClientRect().top-y:0;if(d)p.scrollTop+=d}}
function windPaint(){const box=$('wind'),more=$('windmore');if(!WXAT||!box||!more)return;
  try{WXAT.iso=SPOTLV?SPOTLV.iso:'';const off=!WX&&WXREAD&&!WXBUSY&&navigator.onLine===false&&location.protocol!=='capacitor:',v=windView(WX,WXAT,Date.now(),WXGONE||off);
    const stay=windStay();if(!v){const was=!box.hidden;windHide();if(was)stay();return}
    let h,m='';if(v.msg)h=`<p class="wl">${v.msg}</p>`;
    else{const [a,b,c]=wxWords(v);m=wxTable(v,WXDAY);
      h=`<button type="button" class="wl" id="windbtn" aria-expanded="false" aria-controls="windmore">${mkSvg(WINDP)}<span class="wx"><span aria-hidden="true">${a} <em>${b}</em></span><span class="vh">${c} </span>${v.age.old?`<span class="wo">${v.age.text}</span>`:''}</span><svg class="wc" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></button>`}
    // Written only when it changed, so nothing is read out twice; the button keeps the focus.
    const inBtn=document.activeElement&&document.activeElement.id==='windbtn',diff=box.innerHTML===''||box.wxh!==h;
    if(diff){box.innerHTML=h;box.wxh=h;if(inBtn&&$('windbtn'))$('windbtn').focus()}
    if(more.wxh!==m){const a=document.activeElement,k=a&&a.dataset&&a.dataset.wxd;more.innerHTML=m;more.wxh=m;const e=k&&more.querySelector(`[data-wxd="${k}"]`);if(e)e.focus({preventScroll:true})}
    const bt=$('windbtn');if(bt)bt.setAttribute('aria-expanded',!!m&&WXOPEN);
    const was=box.hidden;box.hidden=false;more.hidden=!m||!WXOPEN;windTag(v.msg?null:v);if(diff||was)stay()}
  catch(e){windHide(e)}}
// Hours left open under a sheet that was made small again: the tap shows them, it doesn't close them.
function windTap(e){const d=e.target.closest('[data-wxd]');if(d){WXDAY=d.dataset.wxd;windPaint();return}if(!e.target.closest('#windbtn'))return;WXOPEN=!(WXOPEN&&(WIDE.matches||$('spot').classList.contains('full')));windPaint();
  if(WXOPEN)windShow();else fitSheet()}
function windShow(){if(!WIDE.matches)spotFull(true);$('wind').scrollIntoView({block:'start'})}
$('panel').addEventListener('click',windTap);
// The tag beside the pin, a button that opens the hours (the focus goes to the line only from a keyboard or a screen reader, VIRT): "Wind from N, 10 mph" (under 5 mph no direction; the hour when it isn't this one; an old forecast says so).
// Right of the pin; left of it, under it or over it, where that has no room or a button is there (windPlace, after every move and whenever something around it comes, goes or changes size: sheets.js). Where none of them has room and it would lie behind the card, it is gone (LM7: an edge of it stood out above the card, which says the wind itself). It keeps clear of the pin, or a saved spot's plate, with its whole touch area.
function windTag(v){if(WXMK&&(!v||WXMK.map!==map)){WXMK.mk.remove();WXMK=null}if(!v||!map)return;
  if(!WXMK){const el=document.createElement('button');el.type='button';el.className='wtag';el.setAttribute('aria-label','Wind');el.addEventListener('click',e=>{e.stopPropagation();WXOPEN=true;windPaint();windShow();const b=VIRT&&$('windbtn');if(b)b.focus({preventScroll:true})});el.addEventListener('dblclick',e=>e.stopPropagation());
    WXMK={map,el,mk:new maplibregl.Marker({element:el}).setLngLat([WXAT.lng,WXAT.lat]).addTo(map)};if(!map.wxOn){map.wxOn=true;map.on('moveend',windPlace)}}
  const r=v.r,L=wxLight(r),s=`${mkSvg(WINDP)}<span>${L?'Light wind':'Wind from '+wx8(r.from)[0]}<small>${L?'under 5 mph':Math.round(r.mph)+' mph'}${v.when==='Now'?'':', '+v.when}${v.age.old?', old':''}</small></span>`,t=`${L?'Light wind under 5 mph':`Wind from ${wx8(r.from)[0]} ${Math.round(r.mph)} mph`}${v.when==='Now'?'':', '+v.when}${v.age.old?', old':''}${v.when==='Now'?'':v.full.replace(v.when,'').replace(/^ /,', ')}${L?'. Direction can’t be trusted.':`${Math.round(r.gust)>Math.round(r.mph)?', gusts '+Math.round(r.gust):''}. Your scent goes ${wx8(wxTo(r))[1]}.`}${v.age.old?' '+v.age.text:''} Hour by hour.`;
  WXMK.mk.setLngLat([WXAT.lng,WXAT.lat]);if(WXMK.s!==s){WXMK.s=s;WXMK.el.innerHTML=s}if(WXMK.t!==t){WXMK.t=t;WXMK.el.setAttribute('aria-label',t)}windPlace()}
function windPlace(){if(!WXMK||!WXAT)return;const w=WXMK.el.offsetWidth,h=WXMK.el.offsetHeight,p=map.project([WXAT.lng,WXAT.lat]),pd=padNow||{left:0,right:0,bottom:0},W=map.getContainer().clientWidth-pd.right,H=map.getContainer().clientHeight-pd.bottom,R=tagRects(),sv=!!pinAt,gx=(sv?34:22)+w/2,dy=sv?-26:0,mx=Math.max(pd.left+4+w/2-p.x,Math.min(W-4-w/2-p.x,0)),
    free=(x,y)=>x-w/2>=pd.left+4&&x+w/2<=W-4&&y+h/2+6<=H&&!R.some(r=>x+w/2+6>r.left&&x-w/2-6<r.right&&y-h/2-6<r.bottom&&y+h/2+6>r.top),at=[[gx,dy],[-gx,dy],[mx,(sv?34:22)+h/2],[mx,-(sv?66:22)-h/2]],o=at.find(q=>free(p.x+q[0],p.y+q[1]))||at[2];
  WXMK.mk.setOffset(o);WXMK.el.style.visibility=p.y+o[1]+h/2>H?'hidden':''}
// The room panPin leaves around the pin: 30 px while the open spot's tag is on the map or on its way (a kept copy still
// to be read, or the file being asked for or about to be), else 12.
function windDn(){const now=Date.now();if(!WXAT||!$('wind'))return 12;if(WX&&now<=WX.end)return WXMK?30:12;
  return!WXREAD&&+wxEnd()>now||WXNET||!WXOFF&&navigator.onLine!==false&&Math.abs(now-WXTRY)>=WX_GAP?30:12}
// The spot closed, or something else is in the panel.
new MutationObserver(()=>{if(!$('wind')){WXAT=null;windTag(null)}}).observe($('panel'),{childList:true});
addEventListener('online',()=>{WXTRY=0;if(WXAT)windLoad()});
// Also when the page is looked at again: it can stay open for days. With a spot open, windOld sees to it.
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&!WXAT&&!WXBUSY)windSweep()});
windSweep();
