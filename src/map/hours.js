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
// (~100 m borders, countyAt) or a parcel is under it.
const parcelUnder=(lat,lng)=>!!(map&&map.getZoom()>=PZ&&map.getLayer('hit-parcel')&&map.queryRenderedFeatures(map.project([lng,lat]),{layers:['hit-parcel']}).length);
function inState(lat,lng){return inLand(lat,-lng)||!!countyAt(lat,lng)||parcelUnder(lat,lng)}
// A date with no hours for either hunt type (past the last estimated year): one row saying so, never an empty block.
const NO_HOURS="<li>No shooting hours for this date in this version. Check the DNR's charts.</li>";
function hoursFor(k,iso,rg,zn){const keep=kind;kind=k;const t=hoursAt(iso,rg,zn);kind=keep;return t}
// IN3: the hours block is live. spotView(rg,zn) is its whole state at chi(), in the top bar's words: a chip and a line
// ("Not yet" · "Legal light in 14 min · 6:54 AM", "Legal now" / "Last light" · "Ends in …"; after the last close it is one
// line with the heading: "Tomorrow, Wed, Dec 23 · closed now", MP1) and a status per hunt-type row. Waterfowl saved first: in the 20 minutes after its close the chip says
// "Deer & small game legal" (deer saved first, that row is still "Legal now" / "Last light"). The words name the chart
// only (never a season: those come from season-dates.json). After the later close of the two rows it rolls to tomorrow
// (the home card rolls at the saved type's close; both only when tomorrow has hours; back to "Today's" at midnight
// Chicago). Times from hoursFor (hoursAt), spans from realLeft + hm (shared.js), never new time math.
const KSH={big:'deer & small game',bird:'waterfowl & spring turkey'},upf=s=>s[0].toUpperCase()+s.slice(1);
// Early teal on a waterfowl row, confirmed TEAL dates only (shared.js; teal() 'yes', not the usual-dates guess): geese are
// legal from the chart open, teal from open + 30 (sunrise), as on the home page; the row says "geese legal · teal in 20 min"
// and, when it is the first row, so do the chip and the line.
const tealFor=(k,iso)=>{const keep=kind;kind=k;const r=teal(iso);kind=keep;return r};
function spotView(rg,zn){const now=chi(),s=now.sec,ks=[kind,kind==='big'?'bird':'big'],td=ks.map(k=>hoursFor(k,now.iso,rg,zn)),
    have=td.filter(Boolean),endT=have.length?Math.max(...have.map(x=>x[1])):null,left=m=>hm(Math.max(1,Math.ceil(realLeft(m*60-s)/60))),
    geese=ks.map((k,i)=>!!(td[i]&&tealFor(k,now.iso)==='yes'&&s>=td[i][0]*60&&s<(td[i][0]+30)*60));
  if(endT!=null&&s>=endT*60){const tIso=addDays(now.iso,1),tm=ks.map(k=>hoursFor(k,tIso,rg,zn)),th=tm.filter(Boolean);
    if(th.length){const o=Math.min(...th.map(x=>x[0]));
      return {iso:tIso,tom:true,ks,t:tm,st:ks.map(()=>''),chip:'Closed now',cls:'closed',line:'',
        ended:`Today's hours ended at `+ks.map((k,i)=>td[i]?`${plain(td[i][1])} (${KSH[k]} hours)`:'').filter(Boolean).join(' and ')+'.',
        sr:`Closed now. Tomorrow, ${sname(tIso)}, legal light at ${plain(o)}.`}}}
  const st=td.map((x,i)=>!x?'':s<x[0]*60?`opens in ${left(x[0])}`:geese[i]?`geese legal · teal in ${left(x[0]+30)}`:s<x[1]*60?(s>=(x[1]-30)*60?`legal · ${left(x[1])} left`:'legal'):`closed at ${plain(x[1])}`),
    v={iso:now.iso,tom:false,ks,t:td,st,chip:'',cls:'',line:'',ended:'',sr:''};
  if(!have.length)return v;
  // sr: the state in one sentence for screen readers, without a countdown, so it changes only when the state does.
  const L=td.findIndex(x=>x&&s>=x[0]*60&&s<x[1]*60),shut=ks.map((k,i)=>td[i]&&s>=td[i][1]*60?` ${upf(KSH[k])} hours closed at ${plain(td[i][1])}.`:'').join(''),
    o=Math.min(Infinity,...have.filter(x=>s<x[0]*60).map(x=>x[0]));
  if(L===0&&geese[0]){const g=td[0][0]+30;v.cls='legal';v.chip='Geese legal';v.line=`Teal in ${left(g)} · ${plain(g)}`;v.sr=`Geese legal. Teal starts at ${plain(g)}.`}
  else if(L>=0){const c=td[L][1];v.cls='legal';v.chip=L?upf(KSH[ks[L]])+' legal':s>=(c-30)*60?'Last light':'Legal now';v.line=`Ends in ${left(c)} · ${plain(c)}`;
    v.sr=`${v.chip}. Ends at ${plain(c)}.`+shut}
  else if(isFinite(o)&&s<endT*60){v.cls='wait';v.chip='Not yet';v.line=`Legal light in ${left(o)} · ${plain(o)}`;v.sr=`Not yet. Legal light at ${plain(o)}.`}
  else{v.cls='closed';v.chip='Closed now';v.line=`Shooting hours ended at ${plain(endT)}`;v.sr=`Closed now. Shooting hours ended at ${plain(endT)}.`}
  return v}
// MP1: today's heading is on screen only when there is no live line to say it (page.css .hst).
const dayHead=v=>v.tom?`Tomorrow, ${sname(v.iso)}`:"Today's shooting hours here";
const rowsHtml=v=>{const est=EST.has(v.iso.slice(0,4))?' <small>(estimated)</small>':'';
  return v.ks.map((k,i)=>{const t=v.t[i];return t?`<li id="hli${i}"${v.st[i].startsWith('closed')?' class="done"':''}><span class="kr"><span class="k">${esc(KINDS[k])}${est}</span><span class="rs" id="hrs${i}" aria-hidden="true">${v.st[i]}</span></span><span class="t"><span>Opens <b>${fmt(t[0])}</b></span><span>Closes <b>${fmt(t[1])}</b></span></span></li>`:''}).join('')||NO_HOURS};
// The shown spot's area and zone and the day its rows are for (null while no spot shows: show() and clearSpot() reset it);
// liveTick() (each minute, and when the page shows again) rewrites only the chip, the line, the row statuses and a closed
// row's done class (aria-hidden), the hidden state sentence #hsr (no countdown, so the live region speaks only when the state
// changes), and the heading, rows and "ended" line only when the shown day changes. Never the whole #panel (the land
// section stays). A tick that throws hides the live line (never a stale "Legal now") and the timer still re-arms.
let SPOTLV=null;
const lvSet=(id,v,attr)=>{const e=$(id);if(!e)return;if(attr){if(e.getAttribute(attr)!==v)e.setAttribute(attr,v)}else if(e.textContent!==v)e.textContent=v};
function liveTick(){const lv=SPOTLV;if(!lv||!$('hlive'))return;const v=spotView(lv.rg,lv.zn);
  if(v.iso!==lv.iso||v.tom!==lv.tom){lv.iso=v.iso;lv.tom=v.tom;lvSet('hday',dayHead(v));const hr=$('hrows');if(hr)hr.innerHTML=rowsHtml(v);lvSet('hend',v.ended);const he=$('hend');if(he)he.hidden=!v.ended;lvSet('hst','hst'+(v.tom?' tom':''),'class')}
  $('hlive').hidden=!v.chip;lvSet('hchip','chip '+v.cls,'class');lvSet('hchip',v.chip);lvSet('hline',v.line);lvSet('hsr',v.sr);
  v.st.forEach((x,i)=>{lvSet('hrs'+i,x);const li=$('hli'+i);if(li)li.classList.toggle('done',x.startsWith('closed'))});
  // A longer chip or status can wrap: the map's clear part is measured again; a layout error never hides the hours.
  try{fitSheet()}catch(e){console.error('IN3-1 fitSheet',e)}
  windTick()}
function liveFail(e){console.error('IN3 liveTick',e);const h=$('hlive');if(h)h.hidden=true}
function liveArm(){clearTimeout(liveArm.t);liveArm.t=setTimeout(()=>{try{liveTick()}catch(e){liveFail(e)}finally{liveArm()}},60200-Date.now()%60000)}
liveArm();document.addEventListener('visibilitychange',()=>{if(!document.hidden){try{liveTick()}catch(e){liveFail(e)}finally{liveArm()}}});
function show(lat,lng,why,acc){spotGen++;SPOTLV=null;
  // A distance in words, as on the hours page (its miTxt).
  const miTxt=k=>{const m=k/1.609344;if(m<0.1)return `${Math.max(100,Math.round(m*52.8)*100)} feet`;const v=m<3?Math.round(m*10)/10:Math.round(m);return `${v} mile${v===1?'':'s'}`};
  const lon=-lng,box=$('panel'),same=samePlace(lastShow,[lat,lng]);lastShow=[lat,lng,why,acc];
  // FT1: a saved spot (why 'saved spot', or 'saved GPS spot' for one marked from the phone's location; acc = its id).
  const mk=markOpen(why,acc,same),gps=why==='your location'||why==='saved GPS spot'||why===TYPED,saved=why==='saved spot'||why==='saved GPS spot';
  if(map){if(!pin){const el=document.createElement('div');el.className='pin';el.setAttribute('aria-hidden','true');pin=new maplibregl.Marker({element:el}).setLngLat([lng,lat]).addTo(map)}else pin.setLngLat([lng,lat])}
  const ll=`${lat.toFixed(4)}° N, ${lon.toFixed(4)}° W${why&&!mk?' ('+why+')':''}`;
  if(!inState(lat,lng)){box.innerHTML='<p>That spot is outside Wisconsin.</p>'+(mk?'<div id="mkbox"></div>':'');spotHead('Outside Wisconsin',ll);if(mk)markPanel(mk,'Outside Wisconsin',ll);highlight({});return}
  kind=kindNow();const rg=inNorth(lat,lon)?'N':'S',zn=zoneFor(lon),p=PLACES[nearest(lat,lon)],tol=Math.max(1,tolKm(lat)),
    zkm=Math.abs(lon-Math.round(lon))*79,akm=lineKm(lat,lon),v=spotView(rg,zn),
    area=`${rg==='N'?'Northern':'Southern'} Area`,me=why==='your location',
    use=`../?area=${rg}&zone=${zn}&type=${kind}&place=${encodeURIComponent('Near '+p[0])}`;
  // UX-TP2: the spot ("Near X", area · zone, coordinates) is the sheet's title (#sph, outside the live panel), so the panel
  // starts with the same facts as one visually hidden sentence for screen readers (ending with the IN3 state in #hsr). MP1: then what the land is and
  // whether you can hunt there (#lead, landLead), the hours, the wind, the details; the buttons stay at the bottom of the card.
  SPOTLV={rg,zn,iso:v.iso,tom:v.tom};
  box.innerHTML=`<p class="vh">${mk?'<span id="mksr"></span>. ':''}Near ${esc(p[0])}: ${area}, Zone ${zn}. ${ll}. <span id="hsr">${v.sr}</span></p><div id="lead"></div>`+
    `<div class="hours"><hgroup class="hst${v.tom?' tom':''}" id="hst"><h3 id="hday">${dayHead(v)}</h3><p class="live" id="hlive" aria-hidden="true"${v.chip?'':' hidden'}><span class="chip ${v.cls}" id="hchip">${v.chip}</span><span class="ln" id="hline">${v.line}</span></p></hgroup>`+
    `<ul class="hrs" id="hrows">${rowsHtml(v)}</ul>`+
    (zkm<tol&&lon>87.5&&lon<92.5?`<p class="warn">About ${miTxt(zkm)} from the zone line at ${Math.round(lon)}° W. If you hunt on the other side, use that zone.</p>`:'')+
    (akm<tol?`<p class="warn">About ${miTxt(akm)} from the Northern/Southern Area line (a county line). Check which county you're in.</p>`:'')+
    `</div>${windBox}${mk?'<div id="mkbox"></div>':''}<div id="land"></div><div class="facts"><h3>Hours area</h3><p>${area}, Zone ${zn}</p><h3>Coordinates</h3><p>${ll}</p><p class="hend" id="hend"${v.ended?'':' hidden'}>${v.ended}</p></div><div id="cwdbox">`+cwdHtml(lat,lng)+'</div><button type="button" class="qbtn" id="credgo">Map credits</button>'+
    `<div class="go1">${mk?'':'<div id="svbox" hidden></div><button type="button" class="btn go" id="savespot">Save spot</button>'}<a class="btn" data-hrs href="${esc(use)}">Use for hours</a></div>`;
  // A My location spot (UX IN3): "You are here", its GPS accuracy and Update (runs My location again) in the title row.
  spotHead((me?'You are here · near ':'Near ')+esc(p[0]),`${area} · Zone ${zn}${me?`${acc>0?` · GPS ±${Math.round(acc*YD).toLocaleString('en-US')} yd`:''} <button type="button" class="qbtn" id="gpsup">Update</button>`:''}<span class="ll"><br>${ll}</span>`);if(me)meHead();
  if(mk)markPanel(mk,`Near ${p[0]}`,ll,zn);else svDraw();
  windAt(lat,lng,rg,zn,kind); // WX1 (wind.js)
  // Plain total only (AN2): that a tap opened a station's card (a tap or the cross-hair; not My location or the
  // automatic re-shows), never which station. The spot's own count is map-check-<kind> (landAt).
  if(cwdHit&&(why===''||why==='cross-hair'))countEv('cwd-card','CWD station card');
  // FT1: a saved spot of any kind is never looked up by itself (saved, even if it was removed meanwhile): only a tap on a
  // parcel is. gps: the place came from the phone's location, so its label tile isn't asked either (gpsHold).
  landAt(lat,lng,gps,saved);
}
