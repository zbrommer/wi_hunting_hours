// ---- FT5: the phone's compass: Go's arrow, the dot's pointer and "ahead is up" (docs/land-map.md, Page: Compass) ----
// The sensor runs only while Go or "ahead is up" is on and the page is visible. iPhone asks for leave, from the hunter's tap on
// Go or the second tap on Here only (cmpAsk). A heading is a true one or none: nothing here is stored, sent, counted or
// logged, and turning the map asks for no owner name (its moves are following's own: lm1, fol). check.py check_ft5.
// CMOK: may listen. CMON: the event listened to. CMX, CMY: the smoothed heading as a vector. CMT: when the last good reading
// came (0: none). CMD: the last drawing. CMTM: goes off when the sensor falls silent. AHEAD: ahead is up. AHT: when the map
// last had a direction to turn to. AHL: its last turn. NUP: the glide back to north has begun. HANDS: fingers on the map.
const CM_OLD=2e3,CM_ACC=35,CM_FLAT=.2,CM_TAU=150,CM_DRAW=100,CM_STEP=2,AH_WAIT=1e4,AH_SAY=2e3,LBL_SPIN=15;
const AH_NOTE='No compass right now. Walk a few steps and the map turns the way you walk.';
let CMOK=false,CMON='',CMX=0,CMY=0,CMT=0,CMD=0,CMTM=0,AHEAD=false,AHT=0,AHL=0,NUP=false,HANDS=new Set();
const calm=()=>matchMedia('(prefers-reduced-motion: reduce)').matches,turnOf=(a,b)=>((a-b)%360+540)%360-180;
// Magnetic north is west of true north all over Wisconsin: true = magnetic + this (degrees, east positive, so always minus
// here: about -1.2 in Superior, -4.1 in Milwaukee). A plane fitted to NOAA's World Magnetic Model 2025 for 2028, within 0.2
// degrees of it from 2025 to 2030; held at the state's edges for a place outside. Fit it again when WMM2030 is out.
// Source: ncei.noaa.gov/products/world-magnetic-model. The model as worked out for the fit gives the declination of all 12 rows of
// NOAA's published test values (sites/default/files/2025-02/WMM2025_TEST_VALUES.txt there) to their 0.01 degree.
const declAt=(lat,lng)=>{const c=(v,a,b)=>Math.min(b,Math.max(a,v));return -2.69-.097*(c(lat,42.4,47.2)-44.5)-.773*(c(lng,-93,-86.7)+90)};
// Which way the top of the screen points, in degrees from magnetic north, or null. iPhone: webkitCompassHeading is for the
// phone's top edge, so the screen's turn is added (90: turned left, its top edge points left); accuracy below 0 is "unknown"
// (it then says 0, not a heading) and over CM_ACC too rough. Its alpha starts anywhere and is never read. Held upright or past it
// (CM_FLAT: the screen's face less than about 12 degrees up) the top edge can point behind the hunter: no heading there.
// Android: only a reading that says it is absolute. The middle of "up the screen" and "out of the phone's back", laid on the
// ground (W3C's Z-X'-Y'' matrix), is ahead whether the phone lies flat or is held upright.
function cmpRead(e){const num=Number.isFinite,r=Math.PI/180,so=screen.orientation&&screen.orientation.angle,wo=window.orientation;
  if(e.webkitCompassHeading!==undefined){const h=e.webkitCompassHeading,a=e.webkitCompassAccuracy,up=num(e.beta)&&num(e.gamma)?Math.cos(e.beta*r)*Math.cos(e.gamma*r):0;return num(h)&&h>=0&&num(a)&&a>=0&&a<=CM_ACC&&up>CM_FLAT?(h+(num(wo)?wo:so||0)+360)%360:null}
  if(e.absolute!==true||![e.alpha,e.beta,e.gamma].every(num))return null;
  const [ca,sa,cb,sb,cg,sg]=[e.alpha,e.beta,e.gamma].flatMap(v=>[Math.cos(v*r),Math.sin(v*r)]),t=(num(so)?so:wo||0)*r,s=Math.sin(t),c=Math.cos(t),
    x=s*(ca*cg-sa*sb*sg)-c*cb*sa-(cg*sa*sb+ca*sg),y=s*(cg*sa+ca*sb*sg)+c*ca*cb-(sa*sg-ca*cg*sb);
  return Math.hypot(x,y)<.2?null:(Math.atan2(x,y)/r+360)%360}
// The true heading now, or null: none, or silent for CM_OLD.
const cmpNow=()=>CMT&&Date.now()-CMT<CM_OLD?(Math.atan2(CMX,CMY)*180/Math.PI+(FIX?declAt(FIX.lat,FIX.lng):declAt(44.5,-90))+360)%360:null;
// The compass wins while it is live, walking too; without it, the way the hunter walks (GPS). Null with an old or no fix.
const facing=f=>{if(!f||Date.now()-f.t>=LV_OLD)return null;const k=cmpNow();return k!==null?k:course(f)};
// Every reading is smoothed (CM_TAU ms), but drawn at most every CM_DRAW ms, and never by drawing the map again.
function cmpEv(e){const d=cmpRead(e);if(d===null)return;const now=Date.now(),was=cmpNow()!==null,k=was?1-Math.exp(-(now-CMT)/CM_TAU):1,r=d*Math.PI/180;
  CMX+=(Math.sin(r)-CMX)*k;CMY+=(Math.cos(r)-CMY)*k;CMT=now;if(was&&now-CMD<CM_DRAW)return;CMD=now;clearTimeout(CMTM);CMTM=setTimeout(cmpDead,CM_OLD);
  if(!was){liveDraw();aheadStep();return}
  mePoint();const m=markBy(GOID),h=facing(FIX);if(m&&h!==null&&!$('goarr').hasAttribute('hidden'))goAim(FIX,m,h,calm()?15:CM_STEP);aheadStep()}
// The timer runs from the last drawing, so a later reading can still be live: looked at again until none is.
function cmpDead(){if(cmpNow()!==null){CMTM=setTimeout(cmpDead,CM_OLD);return}liveDraw()}
// Listens or stops, as Go, "ahead is up" and the page's being visible say. Called by liveDraw too, so by every change of Go.
function cmpSync(){const on=CMOK&&!document.hidden&&(!!GOID||AHEAD);if(on===!!CMON)return;if(!on){cmpOff();return}
  CMON='ondeviceorientationabsolute' in window?'deviceorientationabsolute':'deviceorientation';addEventListener(CMON,cmpEv)}
function cmpOff(){if(CMON)removeEventListener(CMON,cmpEv);CMON='';CMT=0;clearTimeout(CMTM)}
// Only from a tap (Safari gives leave only then). Refused, or no sensor: nothing listens, and the words of Go and AH_NOTE say what to do.
function cmpAsk(){const E=window.DeviceOrientationEvent;if(CMOK||!E)return;if(typeof E.requestPermission!=='function'){CMOK=true;return}
  try{E.requestPermission().then(s=>{CMOK=s==='granted';liveDraw()},()=>{})}catch(e){}}
document.addEventListener('visibilitychange',()=>{HANDS=new Set();cmpSync()});addEventListener('pagehide',cmpOff);addEventListener('pageshow',cmpSync);

// ---- ahead is up ----
// A tap on Here while the map follows a solid dot: ahead is up, or north is up again. True: the tap is used up (not counted, no
// sheet, no names asked for). On the way back without Here it turns Here on too, so Stop leaves the dot. With an old dot the tap still asks for a fresh fix, as before.
function aheadTap(){if(!FOL)return false;if(AHEAD){aheadEnd();mkSay('North is up');return true}if(!FIX||!goodFix(FIX)||fixAge()>=LV_OLD)return false;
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
const aheadNote=()=>AHEAD&&cmpNow()===null&&course(FIX)===null&&Date.now()-AHT>=AH_SAY?AH_NOTE:'';
// A turn must not take the map out of a finger that has just come down to move it.
$('mapwrap').addEventListener('pointerdown',e=>HANDS.add(e.pointerId));for(const k of ['pointerup','pointercancel'])addEventListener(k,e=>HANDS.delete(e.pointerId));
