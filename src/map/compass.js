// ---- FT5: the phone's compass: Go's arrow, the dot's pointer and "ahead is up" (docs/land-map.md, Page: Compass) ----
// The sensor runs only while Go or "ahead is up" is on and the page is visible. iPhone asks for leave, from the hunter's tap on
// Go or the second tap on Here only (cmpAsk). A heading is a true one or none: nothing here is stored, sent, counted or
// logged, and turning the map asks for no owner name (its moves are following's own: lm1, fol). check.py check_ft5.
// CMOK: may listen. CMON: the event listened to. CMX, CMY: the smoothed heading as a vector. CMT: when the last good reading
// came (0: none). CMD: the last drawing. CMTM: goes off when the sensor falls silent. AHEAD: ahead is up. AHT: when the map
// last had a direction to turn to. AHL: its last turn. NUP: the glide back to north has begun. HANDS: fingers on the map.
// CMBAD: since when the compass is out (0: it isn't), because it didn't agree with the way he walked; CMW, CMJ: the walking time for and against, and up to which fix (cmpJudge).
// CML: since when there has been a live heading (one reading without, as from a hand that shakes at the edge, is no break: the arrow stays too); CMR: since when it is held as it is read.
// On only when the map is opened as /map/?try=compass, for a walk with real phones first; not stored, so closing the page ends it.
// Off, the page is as without this file. For everyone: make this line `const COMPASS=true;` and put the sentence kept in
// docs/land-map.md (Page: Compass) into src/privacy.html; check_ft5 asks for both together.
const COMPASS=/[?&]try=compass(&|$)/.test(location.search);
const CM_OLD=2e3,CM_ACC=35,CM_FLAT=.2,CM_TAU=150,CM_DRAW=100,CM_STEP=2,AH_WAIT=1e4,AH_SAY=2e3,LBL_SPIN=15,CM_NEAR=30,CM_FAR=60,CM_BAD=8e3,CM_BACK=2e4,CM_GAP=11e3,CM_ONE=4e3,CM_LOOK=.34;
const AH_WALK='Walk a few steps and the map turns the way you walk.',AH_NOTE='No compass right now. '+AH_WALK,CM_SAY='Your compass looks off. ',AH_OFF=CM_SAY+'The map turns the way you walk.';
const GO_OFF=CM_SAY+'The arrow follows the way you walk.',GO_MAG='A magnetic phone case can throw the arrow off. Check it against the direction letters.';
let CMOK=false,CMON='',CMX=0,CMY=0,CMT=0,CMD=0,CMTM=0,AHEAD=false,AHT=0,AHL=0,NUP=false,HANDS=new Set(),CMBAD=0,CMW=0,CMJ=0,CML=0,CMR=0;
const calm=()=>matchMedia('(prefers-reduced-motion: reduce)').matches,turnOf=(a,b)=>((a-b)%360+540)%360-180;
// Magnetic north is west of true north all over Wisconsin: true = magnetic + this (degrees, east positive, so always minus
// here: about -1.2 in Superior, -4.1 in Milwaukee). A plane fitted to NOAA's World Magnetic Model 2025 for 2028, within 0.2
// degrees of it from 2025 to 2030; held at the state's edges for a place outside. Fit it again when WMM2030 is out.
// Source: ncei.noaa.gov/products/world-magnetic-model. The model as worked out for the fit gives the declination of all 12 rows of
// NOAA's published test values (sites/default/files/2025-02/WMM2025_TEST_VALUES.txt there) to their 0.01 degree.
const declAt=(lat,lng)=>{const c=(v,a,b)=>Math.min(b,Math.max(a,v));return -2.69-.097*(c(lat,42.4,47.2)-44.5)-.773*(c(lng,-93,-86.7)+90)};
// How the phone is held, from the tilt alone, which no magnet changes. 0: its top points down (over about 10 degrees), it is
// tipped over 45 degrees to the side, or its face points down (over about 10 degrees past upright): hanging at the side, not
// looked at, so no heading. Any other way it has one, and it is judged (cmpJudge). 2: tilted up to 70 degrees (CM_LOOK), as
// when it is read; 1: more upright than that, as in a pocket with its top up too.
const cmpHeld=e=>{const r=Math.PI/180,t=scrTurn(e.webkitCompassHeading!==undefined),s=Math.sin(t),c=Math.cos(t),x=-Math.cos(e.beta*r)*Math.sin(e.gamma*r),y=Math.sin(e.beta*r),n=Math.cos(e.beta*r)*Math.cos(e.gamma*r);
  return s*x+c*y<=-.17||Math.abs(c*x-s*y)>=.71||n<=-.2?0:n>CM_LOOK?2:1};
// The screen's turn, in radians.
const scrTurn=ios=>{const num=Number.isFinite,so=screen.orientation&&screen.orientation.angle,wo=window.orientation;return (ios?num(wo)?wo:so||0:num(so)?so:wo||0)*Math.PI/180};
// Which way the hunter faces, in degrees from magnetic north, or null: square to the screen's left-right axis, laid on the ground
// (W3C's Z-X'-Y'' matrix and the screen's turn; 90: turned left, the phone's top edge points left). So it is the same flat, held
// upright, or tipped to the side. None at all where cmpHeld says 0. Android: only a reading that says it is absolute.
// iPhone: its alpha starts anywhere and is never read; webkitCompassHeading (where the phone's top edge points) is put in its place.
// Accuracy below 0 is "unknown" (it then says 0, not a heading) and over CM_ACC too rough. Held upright or past it (CM_FLAT: the
// screen's face less than about 12 degrees up) the top edge can point behind the hunter: no heading there.
function cmpRead(e){const num=Number.isFinite,r=Math.PI/180,h=e.webkitCompassHeading,a=e.webkitCompassAccuracy,ios=h!==undefined;
  if(![ios?h:e.alpha,e.beta,e.gamma].every(num)||(ios?!(h>=0&&num(a)&&a>=0&&a<=CM_ACC&&Math.cos(e.beta*r)*Math.cos(e.gamma*r)>CM_FLAT):e.absolute!==true))return null;
  const t=scrTurn(ios),[ca,sa,cb,sb,cg,sg]=[ios?-h:e.alpha,e.beta,e.gamma].flatMap(v=>[Math.cos(v*r),Math.sin(v*r)]),s=Math.sin(t),c=Math.cos(t),
    x=c*(ca*cg-sa*sb*sg)+s*cb*sa,y=c*(cg*sa+ca*sb*sg)-s*ca*cb;
  return cmpHeld(e)?(Math.atan2(-y,x)/r+360)%360:null}
// The true heading the phone says, or null: none, or silent for CM_OLD. And the one to use (cmpNow): none while CMBAD either.
const cmpLive=()=>CMT&&Date.now()-CMT<CM_OLD?(Math.atan2(CMX,CMY)*180/Math.PI+(FIX?declAt(FIX.lat,FIX.lng):declAt(44.5,-90))+360)%360:null,cmpNow=()=>CMBAD?null:cmpLive();
// The compass wins while it is live, walking too; without it, the way the hunter walks (GPS). Null with an old or no fix.
const facing=f=>{if(!f||Date.now()-f.t>=LV_OLD)return null;const k=cmpNow();return k!==null?k:course(f)};
// A magnet in a case, or a compass not calibrated, reads like a good one: only walking shows it. Every new fix with a course is
// held against the phone's heading, and CMW adds up the walking time (ms, from one walking fix to the next, at most CM_ONE for each, so one look around never
// does it with slow GPS), and only while the phone gives a heading (CML), so whatever can turn the arrow is judged: over CM_FAR
// degrees apart in full, over CM_NEAR a quarter, closer takes off double. At CM_BAD (so 8 s, or 32 s of a smaller error) the
// compass is out for Go's arrow, the dot and the map (CMBAD), and it says so; a look around or a few steps back don't get there.
// Out, it stays out: standing still, hidden, or with Go started again; back only after CM_BACK of walking within CM_NEAR,
// with the phone held as it is read (CMR): turned round in a pocket, or hanging, a bad one can seem right.
function cmpJudge(f){const k=cmpLive(),c=course(f),dt=f.t-CMJ;CMJ=c===null?0:f.t;if(k===null||c===null||dt<=0||dt>CM_GAP)return;const h=CMBAD?CMR:CML;if(!h)return;const d=Math.abs(turnOf(k,c));
  CMW=Math.max(0,CMW+Math.min(dt,CM_ONE,Date.now()-h)*(CMBAD?d<=CM_NEAR?1:-2:d>CM_FAR?1:d>CM_NEAR?.25:-2));if(CMW>=(CMBAD?CM_BACK:CM_BAD)){CMBAD=CMBAD?0:Date.now();CMW=0}}
// Every reading is smoothed (CM_TAU ms), but drawn at most every CM_DRAW ms, and never by drawing the map again.
function cmpEv(e){const d=cmpRead(e);if(d===null){CMR=0;return}const now=Date.now(),was=cmpLive()!==null,k=was?1-Math.exp(-(now-CMT)/CM_TAU):1,r=d*Math.PI/180;
  CML=was&&CML||now;CMR=cmpHeld(e)>1?was&&CMR||now:0;CMX+=(Math.sin(r)-CMX)*k;CMY+=(Math.cos(r)-CMY)*k;CMT=now;if(was&&now-CMD<CM_DRAW)return;CMD=now;clearTimeout(CMTM);CMTM=setTimeout(cmpDead,CM_OLD);
  if(!was){liveDraw();aheadStep();return}
  mePoint();const m=markBy(GOID),h=facing(FIX);if(m&&h!==null&&!$('goarr').hasAttribute('hidden'))goAim(FIX,m,h,calm()?15:CM_STEP);aheadStep()}
// The timer runs from the last drawing, so a later reading can still be live: looked at again until none is.
function cmpDead(){if(cmpLive()!==null){CMTM=setTimeout(cmpDead,CM_OLD);return}liveDraw()}
// Listens or stops, as Go, "ahead is up" and the page's being visible say. Called by liveDraw too, so by every change of Go.
function cmpSync(){const on=CMOK&&!document.hidden&&(!!GOID||AHEAD);if(on===!!CMON)return;if(!on){cmpOff();return}
  CMON='ondeviceorientationabsolute' in window?'deviceorientationabsolute':'deviceorientation';addEventListener(CMON,cmpEv)}
function cmpOff(){if(CMON)removeEventListener(CMON,cmpEv);CMON='';CMT=0;clearTimeout(CMTM)}
// Only from a tap (Safari gives leave only then). Refused, or no sensor: nothing listens, and the words of Go and AH_NOTE say what to do.
function cmpAsk(){const E=window.DeviceOrientationEvent;if(!COMPASS||CMOK||!E)return;if(typeof E.requestPermission!=='function'){CMOK=true;return}
  try{E.requestPermission().then(s=>{CMOK=s==='granted';liveDraw()},()=>{})}catch(e){}}
if(COMPASS){document.documentElement.classList.add('cmp-on');document.addEventListener('visibilitychange',()=>{HANDS=new Set();cmpSync()});addEventListener('pagehide',cmpOff);addEventListener('pageshow',cmpSync)}
// For each map (liveHooks): what turns with it.
function cmpHooks(){if(!COMPASS)return;map.on('move',()=>{mePoint();windTurn()});windTurn();map.on('moveend',()=>{northUp();lblSpin()})}

// ---- ahead is up ----
// A tap on Here while the map follows a solid dot: ahead is up, or north is up again. True: the tap is used up (not counted, no
// sheet, no names asked for). On the way back without Here it turns Here on too, so Stop leaves the dot. With an old dot the tap still asks for a fresh fix, as before.
function aheadTap(){if(!COMPASS||!FOL)return false;if(AHEAD){aheadEnd();mkSay('North is up');return true}if(!FIX||!goodFix(FIX)||fixAge()>=LV_OLD)return false;
  HERE=AHEAD=true;AHT=Date.now();cmpAsk();mkSay('Ahead is up');liveDraw();aheadStep();return true}
// By that tap, or because following ended (folEnd). The map goes back to north up: now, or once the hunter's own move is over.
function aheadEnd(){if(!AHEAD)return;AHEAD=false;NUP=false;cmpSync();hereBtn();northUp()}
// Not north up with "ahead is up" off never stays: also run at every moveend. A glide back cut short by another move ends in a jump,
// before that move begins.
function northUp(){if(AHEAD||!map||map.isMoving())return;if(Math.abs(map.getBearing())<.01){if(NUP){NUP=false;panPin()}return}const tag={lm1:true,fol:FOL};
  if(NUP||calm()){NUP=false;map.jumpTo({bearing:0},tag)}else{NUP=true;FOLE=FOL;map.easeTo({bearing:0,duration:300},tag)}}
// One turn of the map, with the dot in the middle: only from 4 degrees off, one glide of 300 ms at a time (Reduce Motion: a jump,
// from 15 degrees, once a second), never under a finger or during another move. No direction for AH_WAIT: north up, until there is one.
function aheadStep(){const f=FIX,now=Date.now();if(!AHEAD||!FOL||!map||GOJ||!f||HANDS.size||checking||dlg||map.isMoving()||!mapSized()||!inMap(f))return;
  const k=cmpNow(),h=k!==null?k:course(f),c=calm();if(h!==null)AHT=now;else if(now-AHT<AH_WAIT)return;
  if(Math.abs(turnOf(h||0,map.getBearing()))<(c?15:4)&&(h!==null||Math.abs(map.getBearing())<.01)||now-AHL<(c?1e3:250))return;AHL=now;VGPS=true;
  const o={bearing:h||0,...goodFix(f)&&fixAge()<LV_OLD?{center:[f.lng,f.lat]}:{}},tag={lm1:true,fol:true};if(c)map.jumpTo(o,tag);else{FOLE=true;map.easeTo({...o,duration:300,easing:t=>t},tag)}}
// The owner's names half round, where the turn has put them on their head (lblTurned): looked at again only LBL_SPIN degrees on
// from the last time, so a hand that shakes at the switch doesn't flip them, and north up at once. Only the map's own copy of
// the names already on it is written again, and only if one flips: nothing is looked up.
function lblSpin(){if(!map)return;const b=map.getBearing(),n=Math.abs(b)<.01;if(n?!LBLB:Math.abs(turnOf(b,LBLB))<LBL_SPIN)return;
  const set=()=>lblTurned().features.map((f,i)=>f===LBL.features[i]?0:1).join(''),was=set();LBLB=n?0:b;const s=map.getSource('ownlbl');if(s&&set()!==was)s.setData(lblTurned())}
const aheadNote=()=>AHEAD&&CMBAD?course(FIX)!==null||Date.now()-AHT<AH_SAY?AH_OFF:CM_SAY+AH_WALK:AHEAD&&cmpNow()===null&&course(FIX)===null&&Date.now()-AHT>=AH_SAY?AH_NOTE:'';
// The wind arrows in an open sheet (WX1, "You are here") turn with the map beside them, so both show the same way on the ground;
// the letters stay. The arrow on the map is turned by MapLibre (rotationAlignment: map).
let WAT=0;
function windTurn(){const b=map.getBearing();if(b===WAT)return;WAT=b;$('panel').style.setProperty('--turn',-b+'deg')}
// A turn must not take the map out of a finger that has just come down to move it.
if(COMPASS){$('mapwrap').addEventListener('pointerdown',e=>HANDS.add(e.pointerId));for(const k of ['pointerup','pointercancel'])addEventListener(k,e=>HANDS.delete(e.pointerId))}
