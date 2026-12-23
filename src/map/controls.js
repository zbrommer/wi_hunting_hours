function zoomHint(){if(!map)return;
  // LY6: the photos start at about the same zoom as the property lines (PHZ), so one button says both. LY6e: over photos the
  // lines start at PHPL, so the button stays until then.
  const b=$('zoomhint'),ph=photoOn(),pl=!off.has('parcel'),t=`Zoom in for ${ph&&map.getZoom()<PZ?(pl?'photos and property lines':'photos'):'property lines'}`;
  b.hidden=map.getZoom()>=(ph&&pl?PHPL:PZ)||!pl&&!ph;if(b.textContent!==t)b.textContent=t}
$('zoomhint').addEventListener('click',()=>{if(map){countEv('map-zoomhint','Map zoom hint');map.easeTo({zoom:photoOn()&&!off.has('parcel')?PHPL:PZ+2})}});
function setChecking(on){if(on)folEnd(true);if(!on&&checking&&$('panel').textContent.startsWith(CHECK_MSG))clearSpot();checking=on;document.documentElement.classList.toggle('checking',on);$('check').setAttribute('aria-pressed',on);$('cross').hidden=$('checkgo').hidden=!on;
  if(on&&map){map.getCanvas().focus();$('panel').innerHTML=`<p>${CHECK_MSG}</p>`;mkSay(CHECK_MSG)}}
const CHECK_MSG='Move the map under the cross-hair (drag, or arrow keys), then press Enter or Check the cross-hair spot. Esc ends it.';
// kb: from the keyboard, the focus goes to the card's title, a few Tabs from Save spot; Esc there goes back to the map with the check still on (sheets.js).
function checkCenter(kb){if(!map)return;const c=map.getCenter();show(c.lat,c.lng,'cross-hair');if(!kb)return;const g=spotGen;
  setTimeout(()=>{const h=$('sph').querySelector('h2');if(g===spotGen&&h){h.tabIndex=-1;h.focus({preventScroll:true})}},0)}
// In Tools: on closes the panel and puts the keyboard on the map; × on the card, Esc or this row again ends it.
$('check').addEventListener('click',()=>{const on=!checking;if(on)countEv('map-crosshair','Map check a spot');if(dlg)closeDlg(!on);setChecking(on)});
$('checkgo').addEventListener('click',()=>checkCenter(VIRT));
$('mapwrap').addEventListener('keydown',e=>{if(!checking||e.target.closest&&e.target.closest('.wtag'))return;if(e.key==='Enter'){e.preventDefault();checkCenter(true)}else if(e.key==='Escape'){e.preventDefault();setChecking(false);$('menubtn').focus()}});
// IN3 Update (e.fresh, from a My location spot's title row): the spot stays while it looks (a note under the hidden sentence)
// and on a failure, with the reason and Try again; a fresh fix (maximumAge 0). The reason follows the error code.
// FT2: Here also turns the live dot and following on (HERE, FOL; "Live location" below); once the dot is on, a tap uses its
// last fix. Off: center and open the hours sheet. Following: the same; with the compass on, ahead is up, or north again (FT5, aheadTap). The dot on but the map moved by hand: center only
// (hereBack). Counted (map-locate) only when the tap turns Here on, and for Update as before.
// hereAt(f, w): w, the tap this fix answers late (WANT). The squares around the fix are held and its county marked as already counted (AN2: the county you're in is
// never counted) before the map moves: it can settle (idle -> owner-label requests) before show() gets here. An answer that
// comes over a minute after its tap, or after a rough place had that tap's view, shuts the names gate first, good or rough. A rough
// place ends following, or the older good fix would pull the map back from it.
function hereAt(f,w){const good=fixIn(f);VGPS=true;if(w&&(w.r||Date.now()-w.at>=LBL_VIEW))lblGate(true);if(!good)folEnd(false);
  if(map)map.jumpTo({center:[f.lng,f.lat],zoom:Math.max(map.getZoom(),13)});
  folOn(good);MET=f.t;MEAWAY=false;show(f.lat,f.lng,'your location',f.acc);hereSet(good,!w||!w.r&&Date.now()-w.at<LBL_VIEW)}
$('loc').addEventListener('click',e=>{const up=!!(e&&e.fresh&&lastShow&&$('hlive')),lf=liveNow(),say=m=>{if(up)gpsNote(m);else $('panel').innerHTML=`<p>${m}</p>`};
  if(!up&&aheadTap())return;
  if(up||!HERE)countEv('map-locate','Map my location');
  if(!up&&hereBack())return;
  if(lf){hereAt(lf);return}
  if(!navigator.geolocation){say(wiApp?'Location isn’t available in this app. Tap the map to check a spot.':'This browser can’t share your location.');return}
  if(up)gpsNote('Finding your location…',true);else $('panel').innerHTML='<p>Finding your location…</p>';const gen=HEREQ=++spotGen;HEREMV=false;HEREAT=Date.now();
  navigator.geolocation.getCurrentPosition(g=>{if(gen!==spotGen)return;HEREQ=0;const f=fixOf(g);if(f)hereAt(f,{r:false,at:HEREAT});else{say('Your location isn’t available right now.');hereWait(2)}},
    err=>{if(gen!==spotGen)return;HEREQ=0;const c=err&&err.code;
      say(c===1?(window.wiApp?'Couldn’t get your location. Location is off for WI Shooting Hours: turn it on in your phone’s Settings.':'Couldn’t get your location. Check that location is allowed for this site.')
        :c===2?'Your location isn’t available right now.':c===3?'Finding your location took too long.':'Couldn’t get your location.');hereWait(c)},{enableHighAccuracy:true,timeout:15000,maximumAge:up?0:60000})});
// The dot tapped: the hours where you are, as "your location" (no owner lookup, nothing counted). An old, hollow dot: where
// you were, with Update.
function meShow(){const f=FIX;MET=f.t;MEAWAY=fixAge()>=LV_OLD;show(f.lat,f.lng,'your location',f.acc);liveDraw()}
// IN3: "Update" in a My location spot's title row, and Try again in its note, run My location again as an Update; focus
// goes to the panel first (the note there says what's happening). gpsNote writes that one note right after the panel's
// hidden sentence (so the title row keeps belonging to the spot) and replaces an earlier one.
function gpsNote(m,busy){const o=$('gpsnote');if(o)o.remove();const f=$('panel').firstElementChild;if(!f)return;
  f.insertAdjacentHTML('afterend',`<p class="warn" id="gpsnote">${m}${busy?'':' <button type="button" class="qbtn" id="gpsretry">Try again</button>'}</p>`);mkSay(m)}
function gpsUpdate(){$('panel').focus();const ev=new MouseEvent('click');ev.fresh=true;$('loc').dispatchEvent(ev)}
$('sph').addEventListener('click',e=>{if(e.target.closest('#gpsup'))gpsUpdate();else if(e.target.closest('#gpsoff')){liveOff(true);const b=$('gpsup');if(b)b.focus()}});
$('panel').addEventListener('click',e=>{if(e.target.closest('#gpsretry'))gpsUpdate()});

// Layer toggles and night mode.
function drawToggles(){const C=map?pal():COLORS[night()?'night':'day'];$('layers').classList.toggle('photo',!!map&&photoOn());
  $('layers').innerHTML=LAYERS.filter(l=>l.key!=='cwd'||CWD).map((l,i,a)=>`${l.g&&l.g!==(a[i-1]||{}).g?`<p class="gp">${l.g}</p>`:''}<button type="button" data-k="${l.key}" aria-pressed="${!off.has(l.key)}"><i style="--c:${C[l.key]}"></i><span>${esc(l.name)}<small>${esc(l.d)}</small></span><u aria-hidden="true"></u></button>`).join('')}
$('layers').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;const k=b.dataset.k,l=LAYERS.find(x=>x.key===k);if(!l)return;
  off.has(k)?off.delete(k):off.add(k);try{localStorage.setItem('wiMapLayers2',JSON.stringify([...off]))}catch(e){}
  b.setAttribute('aria-pressed',!off.has(k));
  if(map)for(const id of l.ids.flatMap(i=>[i,i+'-case']))if(map.getLayer(id))map.setLayoutProperty(id,'visibility',off.has(k)?'none':'visible');
  if(map&&k==='mfl'&&map.getLayer('parcel-line'))map.setPaintProperty('parcel-line','line-opacity',parcelOp());
  if(map&&k==='mfl'&&map.getLayer('parcel-line-case'))map.setPaintProperty('parcel-line-case','line-opacity',phOp(PH_EDGE));
  // IN2c: the CWD toggle redraws an open panel's CWD section (no count: cwdHtml itself sends nothing).
  if(k==='cwd'&&lastShow&&$('cwdbox'))$('cwdbox').innerHTML=cwdHtml(lastShow[0],lastShow[1]);
  zoomHint();
  countEv('map-layer-'+l.key,'Map layer: '+l.label)});
// The moon in the header: one tap, for the stand.
const THEMES=[...document.querySelectorAll('meta[name=theme-color]')],THEMED=THEMES.map(m=>m.content);// the address bar, black at night as on the hours page
function drawNight(){const n=night();$('nightbtn').setAttribute('aria-checked',n);THEMES.forEach((m,i)=>m.content=n?'#000000':THEMED[i])}
// LY7: a restyle that throws takes the switch back (class, stored setting, the switch), logs and says so; counted only
// once it worked.
function toggleNight(){const n=!night(),set=v=>{document.documentElement.classList.toggle('night',v);try{localStorage.setItem('wiNight',v?'1':'0')}catch(e){}drawNight();drawToggles()};
  set(n);try{if(map)map.setStyle(style())}catch(x){console.warn('Night mode: map not restyled:',x);set(!n);
    try{if(map)map.setStyle(style())}catch(y){console.warn('Night mode: map not restored:',y)}say('Night mode couldn’t change the map right now; try again.');return}
  if(n)countEv('map-night','Map night mode on')}
$('nightbtn').addEventListener('click',toggleNight);
drawToggles();drawNight();

