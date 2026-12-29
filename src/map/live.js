// ---- FT2: live location and the way back (docs/land-map.md "Page: Live location"; design read Dec 22) ----
// Here (HERE) turns the live dot on; following (FOL) keeps it in the middle of the clear map. Go (GOID) shows the way back to
// a saved spot. One watch (LVW) runs while either is on and the page is visible: it starts from a tap on Here or Go only,
// stops when the page is hidden and starts again when it is shown. Position, course and the running Go live in memory only
// (FIX, GOID): nothing here is stored, sent, logged or counted, and after a reload all of it is off. The dot, its circle and
// the line to the spot are HTML over the map, not map layers: a fix without a camera move never makes the map go idle.
// What the phone's position may never cause: an owner-name request (gpsHold, lblGate, lblFreeze: "one view per act").
// LVAT: when the last fix came (or the watch began). LVRE: this silence already had its one restart. LVROUGH: the last fix was
// worse than 110 yd. LVERR: the phone said it can't find us yet. LVMSG: why it stopped. WANT: a tap on Here still waiting for
// its first fix ({g: spotGen then, r: a rough place is shown meanwhile, at: when}). FOLT / FOLE: the last follow move, one is running.
// ME: the dot's marker. GOT: when Go had its first fresh fix (0: not yet). GOJ: its first camera move is due. GONEAR: "about there" has been said.
const LV_OLD=2e4,LV_BEAT=2e3,LV_MOVE=2e3,LV_STILL=1e4,LV_STEADY=1e4,LV_PX=60,LV_FAR=300,LV_AWAY=100,GO_NEAR=30,GO_SUM=60,GO_SPEED=.67,GO_WARN=15e3;
const GOP='M12 3.5 18.5 19.5 12 16 5.5 19.5z';
const LV_LOOK='Still looking for your location. GPS can take a few minutes with no signal.',LV_ROUGH='Your phone is only sharing a rough location. Turn on Precise Location for a real dot.',
  LV_OUT='You’re off this map, so it stopped following you.',LV_PLAIN='This part of the map isn’t saved on your phone.',LV_SLOW='Any map saved on your phone couldn’t be opened. Reload the page to try again.',
  FOL_NOTE='Owner names don’t load while the map follows you. Move the map to load them, or tap a property.';
let HERE=false,HEREQ=0,HEREMV=false,HEREAT=0,FOL=false,LVW=null,LVT=0,LVAT=0,LVRE=false,LVROUGH=false,LVERR=false,LVMSG='',WANT=null,FOLT=0,FOLB=null,FOLE=false,FOLSAID=false,folTm=0,ME=null,GOT=0,GOJ=false,GONEAR=false,GOA=0,GOSAY=0;
const goodFix=f=>Math.round(f.acc*YD)<=MK_ROUGH,fixAge=()=>Date.now()-FIX.t,liveOn=()=>HERE||!!GOID;
// A phone whose clock runs ahead of GPS time gives every fix the same false age. Once the fixes of 10 seconds (by their own
// times) have all come late by the same amount (within 2 s), that amount is the clock's (CLK), not their age: an old position
// the phone hands over again keeps its time, so it falls further behind, and saved-up ones handed over faster than they were
// made catch up; both stay old.
let CLK=0,CLKR=null;
function liveClock(ts){const d=Date.now()-ts;if(!(d>1e4&&d<864e5)){CLK=d<864e5?Math.min(CLK,Math.max(0,d)):0;CLKR=null;return}
  if(!CLKR||Math.abs(d-CLKR.d)>2e3||ts<CLKR.ts)CLKR={ts,d};else if(ts-CLKR.ts>=LV_STEADY)CLK=CLKR.d;CLK=Math.min(CLK,d)}
// A position from the phone: its own time (the arrival time when that can't be right: missing, in the future, over a day
// old), accuracy in m (unknown = very rough), course and speed (null when missing or negative). null = no position.
function fixOf(p){liveClock(p&&p.timestamp);const c=p&&p.coords||{},now=Date.now(),t=p&&p.timestamp,n=v=>Number.isFinite(v)&&v>=0?v:null;
  return Number.isFinite(c.latitude)&&Number.isFinite(c.longitude)?{lat:c.latitude,lng:c.longitude,acc:n(c.accuracy)===null?1e4:c.accuracy,t:Number.isFinite(t)&&t<=now+5e3&&now-t<864e5?Math.min(t+CLK,now):now,h:n(c.heading),s:n(c.speed)}:null}
// Every position goes through here first, before any camera move: its squares are held, its county is never counted, and FIX
// takes it, unless it is an older one of the same quality or a rough one that would replace a good one (that one just ages); a
// good one always replaces a rough one. True = good.
function fixIn(f){gpsHold(f.lng,f.lat,f.acc);const n=countyAt(f.lat,f.lng),c=n&&MAN&&MAN.counties.find(x=>x.name===n);if(c)CSEEN.add(c.fips);
  const g=goodFix(f),h=!!FIX&&goodFix(FIX);if(!FIX||g&&!h||g===h&&(f.t>=FIX.t||FIX.t>Date.now()))FIX=f;return g}
// The live dot's fix, when it is good enough to mark a spot from or to center on: at most MK_FRESH old, 110 yd or better.
const liveNow=()=>LVW&&FIX&&goodFix(FIX)&&fixAge()<=MK_FRESH?FIX:null;

// ---- the watch ----
function watchOn(){if(LVW||!liveOn()||document.hidden||!navigator.geolocation)return;const w=LVW={id:0};LVAT=Date.now();LVRE=false;
  w.id=navigator.geolocation.watchPosition(p=>{if(LVW===w)liveFix(p)},e=>{if(LVW===w)liveErr(e)},{enableHighAccuracy:true,timeout:27000,maximumAge:0});
  if(LVW!==w){navigator.geolocation.clearWatch(w.id);return}clearInterval(LVT);LVT=setInterval(liveBeat,LV_BEAT)}
function watchOff(){const w=LVW;LVW=null;clearInterval(LVT);LVT=0;if(w)navigator.geolocation.clearWatch(w.id)}
function liveFix(p){const f=fixOf(p);if(!f)return;LVAT=Date.now();LVRE=LVERR=false;const g=fixIn(f);LVROUGH=!g;
  if(WANT&&WANT.g!==spotGen)WANT=null;if(WANT&&(g||!WANT.r)){hereAt(f,WANT);return}
  if(g)cmpJudge(FIX);liveDraw();folStep();aheadStep()}
// Refused: everything off, and why. Anything else (no fix yet, a time-out): the watch goes on, and the page says so.
function liveErr(e){if(e&&e.code===1){const m=markBy(GOID);liveOff(false);LVMSG=m?`Turn on location to see the way back. ${m.label} is still on the map.`:location.protocol==='capacitor:'||wiApp?'Location is off for WI Shooting Hours: turn it on in your phone’s Settings.':'Location is off for this site.'}else LVERR=true;liveDraw()}
// Every 2 seconds: ages, the hours line, a move that couldn't happen yet; after 20 seconds without a fix, one fresh start.
function liveBeat(){if(document.hidden)return;if(Date.now()-LVAT>LV_OLD&&!LVRE){const a=LVAT;watchOff();watchOn();LVAT=a;LVRE=true}liveDraw();folStep();aheadStep()}
document.addEventListener('visibilitychange',()=>{if(document.hidden)watchOff();else{watchOn();liveDraw()}});
addEventListener('pagehide',watchOff);addEventListener('pageshow',()=>{watchOn();liveDraw()});
// Turn off (act: the hunter's own tap), or refused: no watch, dot, circle, line or Go. A request of Here or Update still
// waiting for its answer (HEREQ, its spotGen) is dropped too, so nothing turns it on again; without one spotGen stays, for a
// land block that is being read again.
function liveOff(act){HERE=false;GOID='';watchOff();WANT=null;if(HEREQ===spotGen)spotGen++;HEREQ=0;{const n=$('gpsnote'),F='Finding your location';if(n&&n.textContent.startsWith(F))n.remove();if($('panel').textContent.startsWith(F))clearSpot()}folEnd(act);LVROUGH=LVERR=GOJ=false;LVMSG='';fitSheet();liveDraw()}

// ---- Here ----
// After hereAt() has moved the map and opened the sheet: the dot goes to the middle of what the sheet leaves clear, and that
// view is the one whose owner names this tap may ask for (ask: not when a rough place already had that view, nor when the
// first fix came over a minute after the tap). A rough place shows its hours, with no dot and no following.
function hereSet(good,ask){HERE=true;LVMSG='';LVROUGH=!good;LVERR=false;WANT=good?null:{g:spotGen,r:true,at:Date.now()};spotSync();
  if(map&&good&&FOL){pinDue=0;map.jumpTo({center:[FIX.lng,FIX.lat]},{lm1:true,fol:true})}if(ask)lblFreeze();
  if(!good)gpsNote(LV_ROUGH,true);watchOn();liveDraw()}
// The first request failed (c, its code): refused ends it, with the
// names gate as it was (a refusal is no act of the hunter's); otherwise the dot comes when the phone has found us,
// and the map goes there unless the hunter moved it, or began another thing, since the tap (HEREMV).
function hereWait(c){if(c===1){liveOff(false);return}HERE=true;LVMSG='';LVERR=true;WANT=HEREMV?null:{g:spotGen,r:false,at:HEREAT};watchOn();liveDraw()}
// The dot is on, still solid, and the map was moved by hand: center on it again, no sheet (another place's closes), nothing counted.
// On the way back without Here, the tap turns Here on (counted once, as ever), so Stop leaves the dot.
// A glide to a CWD station is ended first: its moveend opens the station's sheet, which then closes like any other place's.
function hereBack(){const f=FIX;if(!LVW||!f||!goodFix(f)||fixAge()>=LV_OLD||FOL||!map||checking)return false;VGPS=true;if(map.isMoving())map.stop();if(!$('spot').hidden&&!(lastShow&&lastShow[2]==='your location'&&$('hlive'))){clearSpot();spotSync()}
  HERE=true;LVMSG='';VGPS=true;map.jumpTo({center:[f.lng,f.lat],zoom:Math.max(map.getZoom(),13)},{lm1:true,fol:true});folOn(true);lblFreeze();liveDraw();return true}

// ---- following ----
const folOn=ok=>{if(!ok||checking)return;if(!FOL)FOLSAID=false;FOL=true;lblGate(true)};
// act: the hunter did something (moved the map, opened a place); then owner names load as they always do.
function folEnd(act){WANT=null;if(act)HEREMV=true;GOJ=false;if(FOL){FOL=false;if(FOLE&&map)map.stop();aheadEnd();hereBtn();folQuiet()}if(act){lblGate(false);if(LVMSG)LVMSG=$('livenote').textContent=''}}
// Following's own moves: its steps (fol) and, meanwhile, the padding jumps when Go's bar grows or shrinks.
const folMove=e=>!!e.fol||!!e.lm1&&FOL;
const inMap=f=>{const b=map.getMaxBounds&&map.getMaxBounds();return !b||b.contains([f.lng,f.lat])};
// How far the dot may leave the middle (y) of the clear map before a step: LV_PX, less where a tall sheet leaves only a strip,
// so it is brought back before it goes under the top row (the dot's own 14 px counted). Never less than 8 px.
const folPx=y=>Math.min(LV_PX,Math.max(8,y-topY()-14));
// What GPS noise alone can move the dot, in px: 2.5 times the fix's accuracy, 40 at most; 0 for a fix that says we walk. A step
// that short waits LV_STILL, so standing still in such a strip at zoom 17 doesn't step the map every 2 seconds; not when the dot's middle is behind the top row.
const folNoise=f=>f.s!==null&&f.s>=GO_SPEED?0:Math.min(40,2.5*f.acc/(40075016.7*Math.cos(f.lat*Math.PI/180)/(512*2**map.getZoom())));
// One camera step, only when the dot has left the middle of the clear map: at most every 2 seconds, 300 ms (a jump with
// Reduce Motion), never during another move, with an old or rough fix, or while a spot is being placed. Where the last step
// could not move the map (FOLB: the map and the dot as it began; the edge of the map), not again until the dot has moved on.
function folStep(){const f=FIX,now=Date.now();if(!FOL||!map||!f||!goodFix(f)||fixAge()>=LV_OLD||checking||dlg||BAR==='cross'||BAR==='move'||map.isMoving()||!mapSized())return;
  if(!inMap(f)){folEnd(false);LVMSG=LV_OUT;liveDraw();return}
  const c=[f.lng,f.lat],tag={lm1:true,fol:true};if(GOJ){GOJ=false;VGPS=true;FOLT=now;map.jumpTo({center:c,zoom:Math.max(map.getZoom(),13)},tag);return}
  if(now-FOLT<LV_MOVE)return;const p=padNow||{top:0,right:0,bottom:0,left:0},b=map.getContainer(),q=map.project(c),y=(b.clientHeight+p.top-p.bottom)/2,far=folPx(y),d=Math.hypot(q.x-(b.clientWidth+p.left-p.right)/2,q.y-y);
  if(d<=far||now-FOLT<LV_STILL&&d<=folNoise(f)&&q.y>=topY())return;
  const m=map.getCenter(),z=map.getZoom(),l=FOLB;if(l&&l.z===z&&Math.hypot(m.lng-l.lng,m.lat-l.lat)<1e-7&&Math.hypot(q.x-l.x,q.y-l.y)<=far)return;FOLB={lng:m.lng,lat:m.lat,z,x:q.x,y:q.y};
  FOLT=now;VGPS=true;if(matchMedia('(prefers-reduced-motion: reduce)').matches)map.jumpTo({center:c},tag);else{FOLE=true;map.easeTo({center:c,duration:300},tag)}}
// A zoom button or key keeps following; every other move by hand (drag, pinch, wheel, arrow keys) ends it.
const handZoom=o=>!!o&&(o.type==='click'||o.type==='keydown'&&/^[-+=_]$/.test(o.key));
// On both maps (the real one, the plain one), as soon as they exist.
// VGPS ends only once the hunter has panned the map by hand LV_PX on the screen and LV_FAR yards on the ground: VGPS adds up
// just those steps (yards e, n; pixels x, y). A zoom, even off the middle, and our own moves (padding, follow) add nothing.
let VAT=null;
function handPan(e){const c=map.getCenter(),z=map.getZoom(),l=VAT,o=e.originalEvent;VAT={lat:c.lat,lng:c.lng,z};
  if(!l||!VGPS||VGPS===true||!o||handZoom(o)||Math.abs(z-l.z)>1e-6)return;
  const k=111320*YD,s=512*2**z/360/k,n=(c.lat-l.lat)*k,w=(c.lng-l.lng)*k,q=Math.cos(c.lat*Math.PI/180),v=VGPS;v.e+=w*q;v.n+=n;v.x+=w*s;v.y+=n*s/q;
  if(Math.hypot(v.x,v.y)>LV_PX&&Math.hypot(v.e,v.n)>LV_FAR)VGPS=false}
// The hunter chose another place (a search, CWD station, Zoom in here): VGPS ends when that move has come as far as handPan
// asks (seen at its moveend, viewSave), not when it starts: cut short by a finger or Here, the map is still at the phone.
function viewAway(){if(!VGPS)return;if(map.isMoving())map.stop();VGPS={e:0,n:0,x:0,y:0,from:map.getCenter()}}
function viewCame(){const f=VGPS.from,c=map.getCenter(),a=map.project(f),b=map.project(c);delete VGPS.from;
  if(Math.hypot(a.x-b.x,a.y-b.y)>LV_PX&&cwdKm(f.lat,f.lng,c.lat,c.lng)*1e3*YD>LV_FAR)VGPS=false}
// A map made while following (Try again) opens at its own view: the first step jumps to the dot, zoom 13 or closer (GOJ).
function liveHooks(){map.on('movestart',e=>{const o=e.originalEvent;if(!o||handZoom(o))return;if(VGPS===true)VGPS={e:0,n:0,x:0,y:0};folEnd(true)});VAT=null;if(FOL)GOJ=true;map.on('move',handPan);
  map.on('moveend',e=>{if(e.fol)FOLE=false;else if(handZoom(e.originalEvent))lblFreeze()});
  map.on('move',()=>{meSize();goLine();meaDraw()});map.on('idle',folSay);cmpHooks()}
// The last view, for the next open (localStorage wiMapView): only one the hunter chose by hand. Never the phone's position:
// not a view Here, following, Go or a jump to a spot marked from GPS made, nor a zoom of one, nor our own moves after it,
// nor one the hunter's own moves brought within LV_FAR yards of the phone's last position, or of a link's place (HASHV) or typed
// numbers (FINDAT), which can be someone's position too (panned away and back).
function viewSave(e){if(VGPS&&VGPS.from&&!(e&&e.lm1))viewCame();if(VGPS||e&&e.lm1)return;const c=map.getCenter();if([FIX,HASHV&&{lat:HASHV[1],lng:HASHV[0]},FINDAT].some(p=>p&&cwdKm(p.lat,p.lng,c.lat,c.lng)*1e3*YD<=LV_FAR))return;try{localStorage.setItem('wiMapView',JSON.stringify([+c.lng.toFixed(4),+c.lat.toFixed(4),+map.getZoom().toFixed(2)]))}catch(x){}}
// Why owner names are missing, once each time following starts, for 10 seconds; the "paused" line wins. Tools keeps it. On the
// way back it is said in Go's bar, after its warning (GOSAY: until when), so the clear map stays as tall.
function folSay(){if(!FOL||FOLSAID||off.has('parcel')||!lblSkipped())return;FOLSAID=true;if(goUp()){GOSAY=Math.max(Date.now(),(GOT||Date.now())+GO_WARN)+1e4;return}$('lblnote').textContent=FOL_NOTE;clearTimeout(folTm);folTm=setTimeout(folQuiet,1e4)}
function folQuiet(){clearTimeout(folTm);if($('lblnote').textContent===FOL_NOTE)$('lblnote').textContent=''}

// ---- drawing ----
const ago=t=>{const m=Math.floor((Date.now()-t)/6e4);return m<1?'just now':m<60?m+' min ago':Math.floor(m/60)+' hr ago'};
// Which way the hunter is walking, from GPS only: a fresh fix good to 30 yd, at about 1.5 mph or more. Else null: no arrow.
const course=f=>f&&Date.now()-f.t<LV_OLD&&f.acc*YD<=MK_WEAK&&f.s!==null&&f.s>=GO_SPEED&&f.h!==null&&f.h<=360?f.h%360:null;
const bearTo=(a,m)=>{const r=Math.PI/180,d=(m.lon-a.lng)*r,y=Math.sin(d)*Math.cos(m.lat*r),x=Math.cos(a.lat*r)*Math.sin(m.lat*r)-Math.sin(a.lat*r)*Math.cos(m.lat*r)*Math.cos(d);return (Math.atan2(y,x)/r+360)%360};
function meGone(){if(ME){ME.mk.remove();ME.ln.remove();ME=null}}
function meSize(){if(ME&&FIX)ME.c.style.width=ME.c.style.height=2*FIX.acc/(40075016.7*Math.cos(FIX.lat*Math.PI/180)/(512*2**map.getZoom()))+'px'}
function meMake(){const el=document.createElement('div');el.className='me';el.setAttribute('aria-hidden','true');el.innerHTML='<i class="mc"></i><i class="mh"></i><i class="md"></i><b class="mt"></b>';
  const w=document.createElement('div');w.innerHTML='<svg class="goline" aria-hidden="true"><line/><line/></svg>';const ln=w.firstElementChild;map.getCanvas().after(ln);
  return {map,el,ln,c:el.children[0],h:el.children[1],t:el.children[3],mk:new maplibregl.Marker({element:el}).setLngLat([FIX.lng,FIX.lat]).addTo(map)}}
// The pointer: ahead (facing), on a map that can be turned.
function mePoint(){if(!ME)return;const h=facing(FIX);ME.h.hidden=h===null;if(h!==null)ME.h.style.transform=`rotate(${h-map.getBearing()}deg)`}
// Everything the last fix shows: the dot (solid; hollow, with no arrow, after 20 seconds; its age after a minute), the circle
// to scale, the line, the bar, the sheet's title, the Here button and the one line of trouble.
function liveDraw(){cmpSync();const f=liveOn()&&FIX&&goodFix(FIX)?FIX:null,age=f?fixAge():0;if(!f||!map||ME&&ME.map!==map)meGone();
  if(f&&map){if(!ME)ME=meMake();ME.mk.setLngLat([f.lng,f.lat]);ME.el.classList.toggle('old',age>=LV_OLD);mePoint();ME.t.textContent=age>=6e4?ago(f.t):'';meSize()}
  meHead();goDraw();goLine();hereBtn();liveBox();meaLive();
  const t=LVMSG||(!liveOn()||GOID&&goUp()?'':f&&age<(LVROUGH?LV_OLD/4:LV_OLD)?aheadNote()||(PLAIN?SLOWALL||SLOWC.size?LV_SLOW:LV_PLAIN:''):LVROUGH?LV_ROUGH:LVERR||Date.now()-LVAT>LV_OLD?LV_LOOK:'');if($('livenote').textContent!==t)$('livenote').textContent=t;
  if(dlg&&dlg.id==='marksheet'&&MKM==='here'&&!MKA&&!MKW){const l=liveNow();if(l&&l!==MKF){MKF=l;markAcc(l.acc,true)}}}
// A tap within 24 px of the dot.
const meAt=p=>{if(!ME||!map)return false;const q=map.project([FIX.lng,FIX.lat]);return Math.hypot(q.x-p.x,q.y-p.y)<=24};
// No orange pin over the dot; it comes back once the hunter has walked away from the place the sheet is for.
const meMark=()=>document.documentElement.classList.toggle('me-dot',!!ME&&!!lastShow&&lastShow[2]==='your location'&&ydOf({lat:lastShow[0],lon:lastShow[1]})<=LV_AWAY);
// The "You are here" title row: Turn off while the dot is on; over 100 yd away it is where you were, with Update.
function meHead(){const h=$('sph').querySelector('h2'),b=$('sph').querySelector('.qbtn');
  if(lastShow&&lastShow[2]==='your location'&&h){if(liveOn()&&FIX&&FIX.t>MET&&goodFix(FIX)&&ydOf({lat:lastShow[0],lon:lastShow[1]})>LV_AWAY)MEAWAY=true;
    if(MEAWAY){const t='You were here · '+ago(MET);if(h.textContent!==t)h.textContent=t}
    if(b){const off=HERE&&!MEAWAY;b.id=off?'gpsoff':'gpsup';const t=off?'Turn off':'Update';if(b.textContent!==t)b.textContent=t}}meMark()}
function hereBtn(){const b=$('loc');b.classList.toggle('go',FOL);b.classList.toggle('ahead',AHEAD);const t=AHEAD?'Here, following you, ahead is up':FOL?'Here, following you':liveOn()&&FIX?'Here, your dot is on: center on it':'Here: use my location';if(b.getAttribute('aria-label')!==t)b.setAttribute('aria-label',t)}
function liveBox(){$('livebox').hidden=!liveOn();$('livehrs').hidden=!COMPASS||!ME;$('livelbl').textContent=lblNames()?FOL_NOTE:''}
// FT5: what a tap on the dot does, for a keyboard or a screen reader (Here turns the map now).
$('livehrs').addEventListener('click',()=>{if(!ME)return;closeDlg(false);meShow();$('panel').focus({preventScroll:true})});
$('liveend').addEventListener('click',()=>{closeDlg();liveOff(true)});

// ---- the way back (Go) ----
// Its spot is looked up by its id each time, so a moved one is followed to its new place and a removed one ends it (goCheck).
// Nothing is looked up and no owner name asked for: the camera follows with the gate shut and no view to ask for.
function goStart(m){LVMSG='';if(!navigator.geolocation){if(dlg)closeDlg(false);LVMSG=wiApp?'Location isn’t available in this app.':'This browser can’t share your location.';clearSpot();liveDraw();return}
  cmpAsk();if(m.gps)gpsHold(m.lon,m.lat,m.acc);if(dlg)closeDlg(false);if(checking)setChecking(false);if(BAR)barHide();clearSpot();
  GOID=m.id;GOT=0;GONEAR=false;GOSAY=0;$('maphelp').classList.add('used');lblGate(false);folOn(true);folQuiet();FOLSAID=false;GOJ=true;watchOn();spotSync();liveDraw();folStep();$('got').focus({preventScroll:true});
  mkSay(`${goName(m)}. ${$('god').textContent}. Straight line. Watch for water, cliffs and private land.`)}
// said: the caller says why. auto: it ended by itself (no act of the hunter: the names gate stays shut). Without Here the dot goes too; a Here tap
// still waiting for its answer goes on, and starts the watch itself.
function goStop(said,auto){GOID='';GOJ=false;GOSAY=0;if(!HERE&&HEREQ!==spotGen)liveOff(!auto);else{if(!HERE){watchOff();folEnd(!auto)}fitSheet();liveDraw()}if(!said){mkSay('Stopped');$('loc').focus({preventScroll:true})}}
$('gostop').addEventListener('click',()=>goStop());
$('gopill').addEventListener('click',()=>{if(checking)setChecking(false);if(BAR)barHide();if(!$('spot').hidden)clearSpot();spotSync();liveDraw();$('got').focus({preventScroll:true})});
function goCheck(){if(GOID&&MKREAD==='ok'&&!markBy(GOID)){goStop(true,true);LVMSG='That spot was removed, so the way back stopped.'}liveDraw()}
const goName=m=>{const n=new RegExp(`^${MKK[m.kind]}( \\d+)?$`).test(m.label)?m.label.toLowerCase():m.label;return (m.kind==='truck'||m.kind==='camp'?'Back to ':'To ')+n};
// The chosen hunt's hours at the spot, in the sheet's own words and from its own rows (spotView); '' outside Wisconsin.
function goHours(m){if(!inState(m.lat,m.lon))return '';const keep=kind,kt=turk;let v;try{if(m.gps)shutAcc(m.lat,m.lon,m.acc>0?m.acc:Infinity);shutSeen(m.lat,m.lon);kind=kindNow();turk=turkNow();v=spotHours(inNorth(m.lat,-m.lon)?'N':'S',zoneFor(-m.lon),[m.lat,m.lon,markKm(m)])}finally{kind=keep;turk=kt}
  if(v.near==='no'){const t=v.t[0]||v.t[1],n=v.ks[0]==='bird'&&!v.no?v.b:{};return `No hunting there ${v.tom?'tomorrow':'today'}`+(t?` · ${v.no?'deer ':''}hours nearby ${plain(t[0])} to ${plain(t[1])}`:'')+(n.only?' · '+n.only:'')+(n.doubt?' · check your season':'')}
  if(v.no)return 'Waterfowl: not open here'+(v.tom?' tomorrow':'');const t=v.t[0];if(!t)return '';const s=chi().sec,left=x=>hm(Math.max(1,Math.ceil(realLeft(x*60-s)/60))),st=v.st[0];
  // LM8: a closure read on an earlier day has ended and the land isn't read for this one: plain hours. Land not read at all (started from the list) counts down as ever.
  const b=v.ks[0]==='bird'?v.b:{};return (b.only?b.only+' · ':'')+(v.near?`Hours nearby ${v.tom?'tomorrow':'today'} ${plain(t[0])} to ${plain(t[1])}`:v.tom?`${v.was?'Not open today':'Hours ended'} · opens ${plain(t[0])} tomorrow`:st.startsWith('opens')?`Legal light in ${left(t[0])} · ${plain(t[0])}`:st.startsWith('geese')?st[0].toUpperCase()+st.slice(1):st.startsWith('legal')?`Hours end in ${left(t[1])} · ${plain(t[1])}`:`Hours ended at ${plain(t[1])}`)+(b.doubt?' · check your season':'')}
// The arrow: the way to the spot, seen from the way the hunter faces (c); not moved for less than min degrees.
function goAim(f,m,c,min){const d=((bearTo(f,m)-c-GOA)%360+540)%360-180;if(Math.abs(d)<min)return;GOA+=d;$('goarr').style.transform=`rotate(${GOA}deg)`}
function goDraw(){const m=markBy(GOID);if(!m)return;const f=FIX&&goodFix(FIX)?FIX:null,old=!!f&&fixAge()>=LV_OLD,yd=f?ydOf(m):0,sum=f?(f.acc+(m.acc||0))*YD:0,near=!!f&&!old&&(yd<=GO_NEAR||yd<=sum),
    k=near||old||!f?null:cmpNow(),c=near?null:k!==null?k:course(f),bad=!near&&!!GOT&&CMBAD>GOT,dir=f?cwdDir(f.lat,f.lng,m.lat,m.lon,true):'',set=(id,t)=>{if($(id).textContent!==t)$(id).textContent=t};
  if(f&&!old&&!GOT)GOT=Date.now();
  const d=!f?'Finding you…':near?(sum>GO_SUM?`Within ${(Math.ceil(sum/5)*5).toLocaleString('en-US')} yd`:'You’re about there'):`${distTxt(yd)} ${dir}`;
  set('gonm',goName(m));set('god',d);$('god').classList.toggle('txt',!f||near);set('goh',goHours(m).replace(/ (AM|PM)/g,'\u00a0$1'));set('gopilt',(f?d:'Finding you')+' · '+m.label);
  $('gopill').setAttribute('aria-label',`${goName(m)}: ${d}. Show the way back`);
  set('goi',!f?(LVROUGH?LV_ROUGH:'GPS can take a few minutes with no signal.'):old?`Last known ${fixAge()<6e4?'less than a minute ago':ago(f.t)}`+(LVROUGH?'. '+LV_ROUGH:''):Date.now()-GOT<GO_WARN&&!bad?'Straight line. Watch for water, cliffs and private land.'
    :FOL&&GOSAY>Date.now()&&!bad?FOL_NOTE:near?(sum>GO_SUM?'GPS can’t say closer.':''):c!==null&&k===null?(CMBAD?GO_OFF:'Arrow assumes you’re facing the way you walk.'):(f.acc*YD>MK_WEAK?`GPS is only good to ±${Math.round(f.acc*YD)} yd here. `:'')+(k!==null&&Date.now()<Math.max(GOT+GO_WARN,GOSAY)+GO_WARN?GO_MAG:'')+(k!==null?'':(CMBAD?CM_SAY:'')+'Walk a few steps and the arrow shows the way.'));
  $('goarr').toggleAttribute('hidden',c===null);set('godir',near?'✓':c===null?dir:'');if(c!==null)goAim(f,m,c,0);
  if(near&&!GONEAR)mkSay(d+'. '+m.label);GONEAR=near}
// The line from the dot's edge to the spot's marker, clipped to the screen (a spot can be far outside it).
function goLine(){if(!ME)return;const m=markBy(GOID);ME.ln.style.display=m?'':'none';if(!m)return;const b=map.getContainer(),a=map.project([FIX.lng,FIX.lat]),z=map.project([m.lon,m.lat]),dx=z.x-a.x,dy=z.y-a.y,L=Math.hypot(dx,dy);
  let u=L>16?16/L:1,v=1;const B=dx*(a.x-z.x)+dy*(a.y-z.y+20),D=B*B-L*L*((a.x-z.x)**2+(a.y-z.y+20)**2-676);if(D>0&&B<0)v=Math.min(1,Math.max(0,(-B-Math.sqrt(D))/(L*L)));for(const [p,q] of [[-dx,a.x+20],[dx,b.clientWidth+20-a.x],[-dy,a.y+20],[dy,b.clientHeight+20-a.y]]){if(!p){if(q<0)u=2;continue}const t=q/p;if(p<0)u=Math.max(u,t);else v=Math.min(v,t)}
  for(const l of ME.ln.children){l.style.display=u<v?'':'none';if(u<v)for(const [k,n] of [['x1',a.x+dx*u],['y1',a.y+dy*u],['x2',a.x+dx*v],['y2',a.y+dy*v]])l.setAttribute(k,n.toFixed(1))}}

