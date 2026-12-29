// The tapped (or cross-hair) spot: area (real area line), zone (longitude), today's hours for both hunt types, line warnings.
// lon is degrees west (positive), like the home page. tolKm = how far off a tap can be at this zoom (8 screen pixels).
// spotGen: bumped by every show(), a My location request and closing the sheet; a queued re-show (Zoom in here, Show it on the map) or a
// location fix that arrives after a newer spot or a close is dropped (LM1).
// FIX: the last position the phone gave this open ({lat, lng, acc, t}; memory only, never stored or sent), for "0.63 mi N".
let map=null,pin=null,checking=false,lastShow=null,spotGen=0,FIX=null;
// FT2. VGPS: the middle of the map came from the phone's location (Here, following, Go, a jump to a spot marked from it) and
// the hunter hasn't moved it by hand since, or from a link with a spot in it (#lat,lon: maybe the home page's GPS spot); that view is never stored (viewSave) and its county never counted. MET / MEAWAY:
// the time of the fix the "You are here" sheet shows, and whether the hunter has walked away from it since (meHead).
let VGPS=false,MET=0,MEAWAY=false;
const tolKm=lat=>map?Math.max(.05,8*156543.03*Math.cos(lat*Math.PI/180)/2**map.getZoom()/1000):.5;
// In Wisconsin for a tap (QA MB-H1): the outline WIMAP is simplified to ~1 km and cuts off spots near the border rivers
// (Hurley, ~400 m inside the Montreal River, read "outside Wisconsin"), so a spot also counts when it's in a county
// (~100 m borders, countyAt) or a parcel is under it. By an islet no outline has (ISL1: isletAt, the county of its box) a closed area counts too, so
// a no-hunting islet with no parcel under the tap says it is closed. Only there and by Eagle Island (DG2: apisShut), whose shore the outline cuts off: elsewhere a closed area's shape can reach past the state's line.
const isletAt=(lat,lng)=>(ISLETS.find(([,w,s,e,n])=>lng>=w&&lng<=e&&lat>=s&&lat<=n)||[''])[0];
const landUnder=(lat,lng)=>!!(map&&map.getZoom()>=PZ&&map.getLayer('hit-parcel')&&map.queryRenderedFeatures(map.project([lng,lat]),{layers:isletAt(lat,lng)||apisShut(lat,lng)?['hit-parcel','hit-closed']:['hit-parcel']}).length);
function inState(lat,lng){return inLand(lat,-lng)||!!countyAt(lat,lng)||landUnder(lat,lng)}
// ISL2: Wisconsin's own part of Lake Superior and Lake Michigan, a rough shape: every spot 100 m or more inside the state's legal line there (Census TIGERweb, State_County layer 0, Dec 2026) is in it, and none 100 m outside; its land side runs
// inside the state. For words only, true on both sides of that line: water and shore the land map doesn't reach are never called "outside Wisconsin", and never sound open.
const LAKES=[[[-90.4184,46.5661],[-90.3815,46.6249],[-90.0001,47.215],[-89.9571,47.2911],[-90.0001,47.293],[-90.1251,47.2966],[-90.6547,47.3098],[-91.1166,47.0952],[-91.3196,46.9999],[-91.5002,46.9133],[-91.5921,46.8749],[-91.7502,46.8132],[-91.8752,46.7633],[-91.9813,46.7231],[-92.0135,46.7073],[-92.01,46.66],[-91.2,46.8],[-91,46.6],[-90.6,46.5]],
  [[-87.847,42.4931],[-87.8032,42.4926],[-87.8006,42.4919],[-87.7934,42.4917],[-87.7501,42.4927],[-87.3751,42.4938],[-87.0199,42.4935],[-87.0919,43],[-87.1084,43.125],[-87.1251,43.2277],[-87.1472,43.3799],[-87.1382,43.5],[-87.1371,43.5],[-87.1348,43.5417],[-87.1251,43.6705],[-87.1141,43.7341],[-87.0753,43.8948],[-87.0489,44],[-87.0463,44],[-87.0132,44.1319],[-87.0001,44.1632],[-87.0001,44.1548],[-86.8746,44.4408],[-86.8477,44.5003],[-86.8552,44.5003],[-86.7501,44.7395],[-86.6863,44.881],[-86.4999,45.0808],[-86.4331,45.125],[-86.2495,45.2361],[-86.5001,45.3399],[-86.7542,45.4436],[-87.1011,45.4442],[-87.1712,45.3525],[-87.2501,45.2919],[-87.3154,45.2407],[-87.4057,45.202],[-87.4425,45.0764],[-87.5853,45.0969],[-87.5919,45.0947],[-87.6149,45.1001],[-87.6217,45.1024],[-87.6277,45.1033],[-87.6315,45.1062],[-87.6348,45.1057],[-87.6383,45.1065],[-87.6482,45.1064],[-87.6514,45.1086],[-87.6525,45.1086],[-87.6587,45.1075],[-87.7,45.05],[-88.05,44.7],[-88.1,44.4],[-88,42.6]]];
const inLake=(lat,lng)=>LAKES.some(P=>inRing(lng,lat,P)),atEdge=(lat,lng)=>!!isletAt(lat,lng)||borderKm(lat,lng,()=>true)<=EDGE_KM;
// Past every outline: [title, what the card says]. Within EDGE_KM of a county's border (the river lines) the page can't tell which state it is, so it says so.
const offSay=(lat,lng)=>inLake(lat,lng)?['On or by the water','<p>This spot is off the edge of our land map. Shore and islands here can be private or closed to hunting: check before you hunt.</p>']
  :map&&atEdge(lat,lng)?['At the state line','<p>This spot is at the state line, off the edge of our land map. Check which state it’s in and who owns it before you hunt.</p>']:['Outside Wisconsin','<p>That spot is outside Wisconsin.</p>'];
// Just past the outlines (atEdge) or on the lakes, offSay's words stand only when the land tiles could have shown a lot there: below LOTZ they may leave it out (near a border),
// and later the spot's tile must have been read (OFF1's states). null = offSay's words; else what the card says instead. EDGEQ: the one check again by itself. Before it the map must have
// drawn since it last moved (loaded): right after a jump to a saved spot the land source still says "loaded" for the view before (ISL2).
let EDGEQ=false;
function edgeSay(lat,lng){if(!map)return null;const n=isletAt(lat,lng),lk=inLake(lat,lng),nr=atEdge(lat,lng);if(!nr&&!lk)return null;
  if(nr&&map.getZoom()<LOTZ)return `<p>Zoom in closer to see ${lk?'what land this is':'whether this spot is in Wisconsin'}.</p>`+'<button type="button" class="qbtn" data-zoomin>Zoom in here</button>';
  if(!MAN||PLAIN||map.getZoom()<PZ)return null;const g=nr?landGap(lat,lng,n):null;return g?noDataHtml(...g):(EDGEQ||map.loaded())&&ovLoaded()?null:noDataHtml('','wait')}
// A date with no hours for either hunt type (past the last estimated year): one row saying so, never an empty block.
const NO_HOURS="<li>No shooting hours for this date in this version. Check the DNR’s charts.</li>";
function hoursFor(k,iso,rg,zn){const keep=kind;kind=k;try{return hoursAt(iso,rg,zn)}finally{kind=keep}}
// IN3: the hours block is live. spotView(rg,zn) is its whole state at chi(), in the top bar's words: a chip and a line
// ("Not yet" · "Legal light in 14 min · 6:54 AM", "Legal now" / "Last light" · "Ends in …"; after the last close it is one
// line with the heading: "Tomorrow, Wed, Dec 23 · closed now", MP1) and a status per hunt-type row. Waterfowl saved first: in the 20 minutes after its close the chip says
// "Deer & small game legal" (deer saved first, that row is still "Legal now" / "Last light"). The words name the chart
// only (never a season: those come from season-dates.json). After the later close of the two rows it rolls to tomorrow
// (the home card rolls at the saved type's close; both only when tomorrow has hours; back to "Today's" at midnight
// Chicago). Times from hoursFor (hoursAt), spans from realLeft + hm (shared.js), never new time math.
const upf=s=>s[0].toUpperCase()+s.slice(1);
// Early teal on a waterfowl row, confirmed TEAL dates only (shared.js; teal() 'yes', not the usual-dates guess): geese are
// legal from the chart open, teal from open + 30 (sunrise), as on the home page; the row says "geese legal · teal in 20 min"
// and, when it is the first row, so do the chip and the line.
const tealFor=(k,iso)=>{const keep=kind;kind=k;try{return teal(iso)}finally{kind=keep}};
// HP9b: a day's two rows, the hunt picked first: ks (its chart), nm (its name), t (its hours). A waterfowl row has no hours on a day nothing is open at the spot (birdDay, ducks.js); "spring turkey" is named only
// in its season. no = waterfowl is picked and not open: why, in place of the times; sc = when
// spring turkey, open that day, closes then. Deer rows never change.
function dayRows(iso,rg,zn,at){const b=birdDay(iso,rg,zn,at),tk=turk&&kind==='bird',top=kind==='bird'&&(!tk||!!b.sp),ks=top?['bird','big']:['big','bird'],
    off=b.shut&&!(b.sp&&(tk||!top)),nm={big:'deer & small game',bird:b.sp&&(b.shut?!off:top&&tk)?'spring turkey':b.sp&&!b.shut?'waterfowl & spring turkey':'waterfowl'};
  return {iso,ks,nm:ks.map(k=>nm[k]),t:ks.map(k=>k==='bird'&&off?null:hoursFor(k,iso,rg,zn)),b:tk&&top?{...b,only:'',doubt:b.turk||'',shut:false}:b,no:top&&off?b.why:'',sc:top&&off&&b.sp?hoursFor('bird',iso,rg,zn)[1]:0}}
// Waterfowl's one open season, said first in the hidden sentence.
const onlySay=v=>v.ks[0]==='bird'&&v.b.only?v.b.only+'. ':'';
function spotView(rg,zn,at){const now=chi(),s=now.sec,A=dayRows(now.iso,rg,zn,at),{ks,nm,t:td}=A,
    have=td.filter(Boolean),endT=have.length?Math.max(...have.map(x=>x[1])):null,left=m=>hm(Math.max(1,Math.ceil(realLeft(m*60-s)/60))),
    geese=ks.map((k,i)=>!!(td[i]&&tealFor(k,now.iso)==='yes'&&s>=td[i][0]*60&&s<(td[i][0]+30)*60));
  if(endT!=null&&s>=endT*60){const tIso=addDays(now.iso,1),B=dayRows(tIso,rg,zn,at),th=B.t.filter(Boolean);
    if(th.length){const o=Math.min(...th.map(x=>x[0]));
      return {...B,tom:true,st:ks.map(()=>''),chip:B.no?'':'Closed now',cls:'closed',line:'',was:A.no,
        ended:`Today’s hours ended at `+ks.map((k,i)=>td[i]?`${plain(td[i][1])} (${nm[i]} hours)`:'').filter(Boolean).join(' and ')+'.',
        sr:B.no?`Waterfowl: not open here tomorrow, ${sname(tIso)}.`:onlySay(B)+`Closed now. Tomorrow, ${sname(tIso)}, legal light at ${plain(o)}.`}}}
  const st=td.map((x,i)=>!x?'':s<x[0]*60?`opens in ${left(x[0])}`:geese[i]?`geese legal · teal in ${left(x[0]+30)}`:s<x[1]*60?(s>=(x[1]-30)*60?`legal · ${left(x[1])} left`:'legal'):`closed at ${plain(x[1])}`),
    v={...A,tom:false,st,chip:'',cls:'',line:'',ended:'',sr:A.no?'Waterfowl: not open here today.':''};
  if(!have.length||A.no)return v;
  // sr: the state in one sentence for screen readers, without a countdown, so it changes only when the state does.
  const L=td.findIndex(x=>x&&s>=x[0]*60&&s<x[1]*60),shut=ks.map((k,i)=>td[i]&&s>=td[i][1]*60?` ${upf(nm[i])} hours closed at ${plain(td[i][1])}.`:'').join(''),
    o=Math.min(Infinity,...have.filter(x=>s<x[0]*60).map(x=>x[0]));
  if(L===0&&geese[0]){const g=td[0][0]+30;v.cls='legal';v.chip='Geese legal';v.line=`Teal in ${left(g)} · ${plain(g)}`;v.sr=`Geese legal. Teal starts at ${plain(g)}.`}
  else if(L>=0){const c=td[L][1];v.cls='legal';v.chip=L?upf(nm[L])+' legal':s>=(c-30)*60?'Last light':'Legal now';v.line=`Ends in ${left(c)} · ${plain(c)}`;
    v.sr=`${v.chip}. Ends at ${plain(c)}.`+shut}
  else if(isFinite(o)&&s<endT*60){v.cls='wait';v.chip='Not yet';v.line=`Legal light in ${left(o)} · ${plain(o)}`;v.sr=`Not yet. Legal light at ${plain(o)}.`}
  else{v.cls='closed';v.chip='Closed now';v.line=`Shooting hours ended at ${plain(endT)}`;v.sr=`Closed now. Shooting hours ended at ${plain(endT)}.`}
  v.sr=onlySay(v)+v.sr;return v}
// LM8: a spot closed to all hunting that day for certain (shutOn, land.js): the day's hours stay as plain times, for the land around it: no chip, no countdown, no orange band. The land's answer comes after the
// card, so nearSync draws the hours again when it changes them.
// nearOn: 'no', closed that day; 'old', the land's card was read on a day it was closed, the day has moved on, and the spot can't be read now (landDay): plain hours too, and what to do.
const nearOn=(iso,at)=>!iso||!at?'':shutOn(iso,at[0],at[1])?'no':LANDNO===at[0]+','+at[1]?'old':'';
// ... said first in the land's answer, over the closure that has ended (landLead).
const oldSay=v=>`Show this spot on the map to check the land for ${v.tom?'tomorrow':'today'}.`;
const nearView=(v,at)=>{const k=nearOn(v.iso,at);return k?{...v,near:k,chip:'',cls:'',line:'',sr:k==='no'?`No hunting here ${v.tom?'tomorrow, '+sname(v.iso):'today'}.`:'Shooting hours nearby.'}:v};
const nearSync=()=>{const lv=SPOTLV;if(lv&&lv.iso&&$('hlive')&&(lv.near||'')!==nearOn(lv.iso,lv.at))try{liveTick()}catch(e){liveFail(e)}};
// IN3b: the hours can't be worked out (spotView threw): no time and no word about legal light, the DNR's charts instead. A stale "Legal now" is never left on the card.
const HOURS_BAD="Couldn’t work out the shooting hours right now. Check the DNR’s charts.";
const badView=()=>({iso:'',tom:false,ks:[kind,kind==='big'?'bird':'big'],nm:kind==='big'?['deer & small game','waterfowl']:['waterfowl','deer & small game'],b:{},no:'',t:[null,null],st:['',''],chip:'',cls:'',line:'',ended:'',sr:HOURS_BAD,bad:true});
function spotHours(rg,zn,at){try{return nearView(spotView(rg,zn,at),at)}catch(e){console.error('IN3 hours',e);return badView()}}
// MP1, one style: the hunt picked on the hours page has the big times ("Deer & small game, tomorrow, Dec 23") over a band of the day's light, 4 AM to 10 PM; the other hunt's close is
// one line under them (altLine), its whole hours a row in Land details (moreRows).
const dayHead=v=>`${v.near?'Shooting hours nearby':upf(v.nm[0])}, ${v.tom?'tomorrow, '+sname(v.iso).replace(/^\w+, /,''):'today'}`;
const bandAt=m=>Math.max(0,Math.min(100,(m-240)/10.8)).toFixed(1)+'%';
// Waterfowl picked and not open: the hours page's words in the times' place, with no band and no live line. A day in doubt keeps the times and says what to check.
const rowsHtml=v=>{const t=v.t[0],y=v.iso.slice(0,4),alt=`<span class="alt" id="halt" aria-live="off">${altLine(v)}</span>`;return v.near&&(t||v.no)?`<li class="near">${t?`<span>${esc(upf(v.nm[0]))}: ${plain(t[0])} to ${plain(t[1])}${v.ks[0]==='bird'&&tealFor('bird',v.iso)==='yes'?`, teal from ${plain(t[0]+30)}`:''}</span>`:`<span>${esc(v.no)}</span>`}${alt}${t&&v.ks[0]==='bird'&&v.b.doubt?`<span class="alt chk">${esc(v.b.doubt)}</span>`:''}${EST.has(y)?`<span class="est">(estimated: no DNR chart for ${y} here yet)</span>`:''}</li>`:v.no?`<li id="hli0"><b class="nop">Not open here</b><span class="alt">${esc(v.no)}</span>${alt}</li>`:t?`<li id="hli0"${v.st[0].startsWith('closed')?' class="done"':''}><span class="t"><span>Opens <b>${fmt(t[0])}</b></span><span>Closes <b>${fmt(t[1])}</b></span></span><i class="lt" style="--a:${bandAt(t[0])};--b:${bandAt(t[1])}" aria-hidden="true"></i><span class="rs" id="hrs0" aria-hidden="true">${rowSt(v,0)}</span>${alt}${v.ks[0]==='bird'&&v.b.doubt?`<span class="alt chk">${esc(v.b.doubt)}</span>`:''}${EST.has(y)?`<span class="est">(estimated: no DNR chart for ${y} here yet)</span>`:''}</li>`:v.bad?`<li>${HOURS_BAD}</li>`:NO_HOURS};
// The other hunt's close, one line under the big times and never in the fold: ducks close 20 minutes before deer, and the big times are only the picked hunt's. It says the
// chart's hours (never a season), "closed at" once they are over, "Tomorrow" when the big times are tomorrow's, and on confirmed teal dates that teal opens at sunrise (open + 30).
// aria-live="off": it reads like any text, and only #hsr is spoken when the minute changes it.
// HP9b: with no waterfowl season open at the spot it isn't there, one season is named by itself ("Geese close 4:24 PM"), and a day in doubt says "if open" (what to check is in Land details). Beside waterfowl's own times it
// starts with the one season that is open; beside "Not open here" also with spring turkey, in its season (sc).
// The one season under deer's times, as who closes: "Goose only" is "Geese".
const oneWho=o=>{const n=o.replace(/ only$/,''),w=n==='Goose'?'geese':/^Ducks|ducks$/.test(n)?n:n+' hours';return /^Open/.test(w)?w:w[0].toLowerCase()+w.slice(1)};
const altLine=v=>{const t=v.t[1],b=v.ks[1]==='bird',c=t&&plain(t[1]),{only,doubt,sp,shut}=v.b;if(!t)return '';const tl=b&&tealFor('bird',v.iso)==='yes',o=tl&&plain(t[0]+30),past=v.st[1].startsWith('closed'),
    one=b&&!tl&&shut?'Spring turkey':'',who=tl?'teal and geese':b&&only&&!sp?oneWho(only):b?sp?v.tom?'ducks, geese, spring turkey':'ducks, geese and spring turkey':'ducks and geese':'deer and small game';
  return ((!b&&only?only+'. ':'')+(v.sc?v.tom?`Tomorrow spring turkey closes ${plain(v.sc)}, deer and small game ${c}`:`Spring turkey ${chi().sec<v.sc*60?'closes':'closed at'} ${plain(v.sc)}. Deer and small game close ${c}`
    :one?`${v.tom?'Tomorrow spring turkey':one} ${past?'closed at':'closes'} ${c}`
    :past?`${upf(who)} closed at ${c}`:v.tom?tl?`Tomorrow teal ${o} to ${c}, geese to ${c}`:`Tomorrow ${who} close ${c}`
    :(tl&&/^(opens|geese)/.test(v.st[1])?`Teal opens ${o}. `:'')+`${upf(who)} close ${c}`)+(b&&doubt&&!past?', if open':'')).replace(/ ([AP]M)/g,'\u00a0$1')};
// Of the big times' row only "closed at 4:26 PM" is said there (the live line says the rest); the row in Land details says how it stands until it closes (altLine says that).
const rowSt=(v,i)=>v.near?'':!i===v.st[i].startsWith('closed')?v.st[i]:'';
const moreRows=v=>v.ks.map((k,i)=>{const t=v.t[i],b=k==='bird';return i&&b&&v.b.shut&&!t?`<h3>${esc(upf(v.nm[i]))}</h3><p>Not open here</p><p class="wide">${esc(v.b.why)}</p>`:i&&t?`<h3>${esc(b?upf(v.nm[i]):KINDS[k])}</h3><p id="hli${i}"${v.st[i].startsWith('closed')?' class="done"':''}>${plain(t[0])} to ${plain(t[1])}${b&&v.b.only&&!v.b.sp?`<small>${esc(v.b.only)}</small>`:''}<small id="hrs${i}" aria-hidden="true">${rowSt(v,i)}</small></p>${b&&v.b.doubt?`<p class="wide">${esc(v.b.doubt)}</p>`:''}`:''}).join('')+(v.ks[0]==='big'?'<p class="wide">Bear and fall turkey have the deer and small game hours.</p>':'');
// A zone line near the spot: the zone, the way, how far, and what its hours do there: the zones are 4 minutes apart, later to the west (zoneFor, ZONES).
const zoneLine=(lon,km)=>{const L=Math.round(lon),e=zoneFor(L-.5),w=zoneFor(L+.5),east=zoneFor(lon)===w,yd=km*1093.6133;return `Zone ${east?e:w} starts about ${yd<880?Math.max(10,Math.round(yd/10)*10)+' yd':(yd/1760).toFixed(1)+' mi'} ${east?'east':'west'}. Its hours run 4 minutes ${east?'earlier':'later'}.`};
// How far off a saved spot may be, in km: what the phone said of its fix, 0.3 at least. One that was tapped or sent is the place kept, 0.3 at every zoom, so its answer never changes with the zoom.
const markKm=m=>Math.max(.3,(m.acc||0)/1000);
// Land details (its tap is in sheets.js): closed on every new place, kept as it is on the same one. It only shows or hides what is written there: nothing in it is asked for by opening it.
let FOLD=false;
const ICN={spot:'M5 4h14v17l-7-5-7 5z',clock:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 7.5V12l3 2',share:'M12 15V3M8 7l4-4 4 4M7 11H5v10h14V11h-2',down:'m6 9 6 6 6-6'};
const foldSet=()=>{const b=$('landbtn'),m=$('landmore');if(b)b.setAttribute('aria-expanded',FOLD);if(m)m.hidden=!FOLD};
// The shown spot's area and zone and the day its rows are for (null while no spot shows: show() and clearSpot() reset it);
// liveTick() (each minute, and when the page shows again) rewrites only the chip, the line, the row statuses and a closed
// row's done class (aria-hidden), the hidden state sentence #hsr (no countdown, so #landsay speaks it only when the state
// changes), and the heading, rows and "ended" line only when the shown day changes. Never the whole #panel (the land
// section stays). A tick that throws takes the times and every "legal" away (liveFail) and the timer still re-arms; lv.iso is set last, so the next good tick writes them all again.
let SPOTLV=null;
const lvSet=(id,v,attr)=>{const e=$(id);if(!e)return;if(attr){if(e.getAttribute(attr)!==v)e.setAttribute(attr,v)}else if(e.textContent!==v)e.textContent=v};
function liveTick(){const lv=SPOTLV;if(!lv||!$('hlive'))return;hoursDraw(lv,nearView(spotView(lv.rg,lv.zn,lv.at),lv.at));landDay();
  // A longer chip or status can wrap: the map's clear part is measured again; a layout error never hides the hours.
  try{fitSheet()}catch(e){console.error('IN3-1 fitSheet',e)}
  windTick()}
function hoursDraw(lv,v){const day=v.iso!==lv.iso||v.tom!==lv.tom||(v.near||'')!==(lv.near||'');
  if(day){lvSet('hday',dayHead(v));const hr=$('hrows');if(hr)hr.innerHTML=rowsHtml(v);const mr=$('hmore');if(mr)mr.innerHTML=moreRows(v);lvSet('hend',v.ended);const he=$('hend');if(he)he.hidden=!v.ended;lvSet('hst','hst'+(v.tom?' tom':''),'class')}
  $('hlive').hidden=!v.chip;lvSet('hchip','chip '+v.cls,'class');lvSet('hchip',v.chip);lvSet('hline',v.line);lvSet('hsr',v.sr);lvSet('halt',altLine(v));
  v.st.forEach((x,i)=>{lvSet('hrs'+i,rowSt(v,i));const li=$('hli'+i);if(li)li.classList.toggle('done',x.startsWith('closed'))});lv.iso=v.iso;lv.tom=v.tom;lv.near=v.near}
function liveFail(e){console.error('IN3 liveTick',e);const h=$('hlive');if(h)h.hidden=true;try{if(SPOTLV&&h){if(SPOTLV.iso!=='')SPOTLV.iso=null;hoursDraw(SPOTLV,badView())}}catch(x){console.error('IN3 liveFail',x);if($('panel'))$('panel').innerHTML=`<p>${HOURS_BAD}</p>`}}
function liveArm(){clearTimeout(liveArm.t);liveArm.t=setTimeout(()=>{try{liveTick()}catch(e){liveFail(e)}finally{liveArm()}},60200-Date.now()%60000)}
liveArm();document.addEventListener('visibilitychange',()=>{if(!document.hidden){try{liveTick()}catch(e){liveFail(e)}finally{liveArm()}}});
// IN3b: a card that can't be made says so and has nothing of the last spot under the new pin; when only a part after the hours failed (DREW), the land says it couldn't be checked. A look-up still running for the last spot is dropped (landTok).
let DREW=false;
function show(lat,lng,why,acc){spotGen++;SPOTLV=null;DREW=false;LANDNO='';try{showSpot(lat,lng,why,acc)}catch(e){showBad(e,lat,lng)}}
function showBad(e,lat,lng){console.error('Spot card',e);const l=$('land');landTok++;if(DREW&&l){l.innerHTML=LANDBAD;try{highlight({})}catch(x){}return}
  SPOTLV=null;const had=/class="hours"/.test($('panel').innerHTML);$('panel').innerHTML=`<p><b>Couldn’t show this spot.</b></p><p>Tap it again, or reload the map.${had?" For shooting hours, check the DNR’s charts.":''}</p>`;spotHead('Spot not shown',`${lat.toFixed(4)}° N, ${(-lng).toFixed(4)}° W`);try{highlight({})}catch(x){}}
function showSpot(lat,lng,why,acc){
  // A distance in words, as on the hours page (its miTxt).
  const miTxt=k=>{const m=k/1.609344;if(m<0.1)return `${Math.max(100,Math.round(m*52.8)*100)} feet`;const v=m<3?Math.round(m*10)/10:Math.round(m);return `${v} mile${v===1?'':'s'}`};
  const lon=-lng,box=$('panel'),same=samePlace(lastShow,[lat,lng]);lastShow=[lat,lng,why,acc];if(!same)FOLD=false;
  // FT1: a saved spot (why 'saved spot', or 'saved GPS spot' for one marked from the phone's location; acc = its id).
  const mk=markOpen(why,acc,same),gps=why==='your location'||why==='saved GPS spot'||why===TYPED,saved=why==='saved spot'||why==='saved GPS spot';
  if(map){if(!pin){const el=document.createElement('div');el.className='pin';el.setAttribute('aria-hidden','true');pin=new maplibregl.Marker({element:el}).setLngLat([lng,lat]).addTo(map)}else pin.setLngLat([lng,lat])}
  const ll=`${lat.toFixed(4)}° N, ${lon.toFixed(4)}° W${why&&!mk?' ('+why+')':''}`;
  if(!inState(lat,lng)){const at=edgeSay(lat,lng),of=offSay(lat,lng),t=at&&isletAt(lat,lng)?'By a small island':of[0],g=spotGen;box.innerHTML=(at||of[1])+(mk?'<div id="mkbox"></div>':'');
    spotHead(t,ll);if(mk)markPanel(mk,t,ll);highlight({});if(at&&!at.includes('data-zoomin')&&!EDGEQ)landIdle(()=>{if(g===spotGen){EDGEQ=true;try{show(lat,lng,why,acc)}finally{EDGEQ=false}}},true);return}
  if(why==='your location')shutAcc(lat,lng,acc>0?acc:Infinity);else if(why==='saved GPS spot')shutAcc(lat,lng,mk&&mk.acc>0?mk.acc:Infinity);
  turk=turkNow();kind=kindNow();const rg=inNorth(lat,lon)?'N':'S',zn=zoneFor(lon),p=PLACES[nearest(lat,lon)],tol=Math.max(1,tolKm(lat)),
    zkm=Math.abs(lon-Math.round(lon))*79,akm=lineKm(lat,lon),me=why==='your location',
    // How far off the spot may be, for the duck and goose zones: 0.3 km at least, as on the hours page; what the phone says of its own fix (kept with a saved spot, markKm), or how far off a tap can be.
    at=[lat,lng,mk?markKm(mk):Math.max(.3,me?(acc||0)/1000:why===TYPED?0:tolKm(lat))],v=spotHours(rg,zn,at),
    area=`${rg==='N'?'Northern':'Southern'} Area`,
    use=`../?area=${rg}&zone=${zn}&type=${kind}&place=${encodeURIComponent('Near '+p[0])}`;
  // UX-TP2: the spot ("Near X", area · zone, coordinates) is the sheet's title (#sph, outside the live panel), so the panel
  // starts with the same facts as one visually hidden sentence for screen readers (ending with the IN3 state in #hsr). MP1: then what the land is and
  // whether you can hunt there (#lead, landLead), the hours, the wind, Land details (folded); the buttons stay at the bottom of the card.
  SPOTLV={rg,zn,at,iso:v.iso,tom:v.tom,near:v.near};
  // A CWD station that was tapped itself has its card over the fold; the nearest ones are in it.
  const cw=`<div id="cwdbox">${cwdHtml(lat,lng)}</div>`;
  box.innerHTML=`<p class="vh">${mk?'<span id="mksr"></span>. ':''}Near ${esc(p[0])}: ${area}, Zone ${zn}. ${ll}. <span id="hsr">${v.sr}</span></p><div id="lead"></div>`+
    `<div class="hours"><hgroup class="hst${v.tom?' tom':''}" id="hst"><h3 id="hday">${dayHead(v)}</h3><p class="live" id="hlive" aria-hidden="true"${v.chip?'':' hidden'}><span class="chip ${v.cls}" id="hchip">${v.chip}</span><span class="ln" id="hline">${v.line}</span></p></hgroup>`+
    `<ul class="hrs" id="hrows">${rowsHtml(v)}</ul>`+
    (zkm<tol&&lon>87.5&&lon<92.5?`<p class="warn">${zoneLine(lon,zkm)}</p>`:'')+
    (akm<tol?`<p class="warn">About ${miTxt(akm)} from the Northern/Southern Area line (a county line). Check which county you’re in.</p>`:'')+
    `</div>${windBox}${mk?'<div id="mkbox"></div>':''}${cwdHit?cw:''}<button type="button" class="row" id="landbtn" aria-expanded="${FOLD}" aria-controls="landmore"><span>Land details<small id="landsub"></small></span>${mkSvg(ICN.down)}</button>`+
    `<div id="landmore"${FOLD?'':' hidden'}><div id="land"></div><div class="facts" id="hmore">${moreRows(v)}</div><div class="facts"><h3>Hours area</h3><p>${area}, Zone ${zn}</p><h3>Coordinates</h3><p>${ll}</p><p class="wide" id="hend"${v.ended?'':' hidden'}>${v.ended}</p></div>${cwdHit?'':cw}</div>`+
    `<p class="nsv"><span>Not a survey. Signs on the ground override this map.</span> <button type="button" class="qbtn" id="credgo">Map credits</button></p>`+
    `<div class="go1">${mk?'':`<div id="svbox" hidden></div><button type="button" class="btn go" id="savespot">${mkSvg(ICN.spot)}<span>Save spot</span></button>`}<a class="btn" data-hrs href="${esc(use)}">${mkSvg(ICN.clock)}Use for hours</a></div>`;DREW=true;
  // A My location spot (UX IN3): "You are here", its GPS accuracy and Update (runs My location again) in the title row.
  spotHead((me?'You are here · near ':'Near ')+esc(p[0]),`${area} · Zone ${zn}${me?`${acc>0?` · GPS ±${Math.round(acc*YD).toLocaleString('en-US')} yd`:''} <button type="button" class="qbtn" id="gpsup">Update</button>`:''}<span class="ll"><br>${ll}</span>`);if(me)meHead();
  if(mk)markPanel(mk,`Near ${p[0]}`,ll,zn);else svDraw();
  try{windAt(lat,lng,rg,zn,iso=>{const d=dayRows(iso,rg,zn,at);return d.no?'deer':d.ks[0]})}catch(e){console.error('WX1 windAt',e)} // WX1 (wind.js)
  // Plain total only (AN2): that a tap opened a station's card (a tap or the cross-hair; not My location or the
  // automatic re-shows), never which station. The spot's own count is map-check-<kind> (landAt).
  if(cwdHit&&(why===''||why==='cross-hair'))countEv('cwd-card','CWD station card');
  // FT1: a saved spot of any kind is never looked up by itself (saved, even if it was removed meanwhile): only a tap on a
  // parcel is. gps: the place came from the phone's location, so its label tile isn't asked either (gpsHold).
  landAt(lat,lng,gps,saved);
}
