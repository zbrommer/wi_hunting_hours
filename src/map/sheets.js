// ---- LM1: full-screen layout (UI/UX spec 2026-12-06) ----
// The tap sheet #spot is shown while #panel has content (every writer of #panel sets its innerHTML; a MutationObserver
// watches it) and closed by ×, Esc or emptying it. While it is open the map gets padding under (phones) or beside
// (tablet / desktop) it, keeping the visible map still (the new padded center is the point already under that pixel), so
// the cross-hair (CSS --padb / --padl) and fitBounds use the clear part; a tapped spot left under the sheet is eased into
// view. These camera moves carry {lm1:true}: moveend never counts a county for them (AN2: a move the hunter didn't make,
// and My location's own county stays uncounted). The Layers and menu sheets are modal dialogs (focus to the title on
// open, back to the button on close, Tab stays inside, Esc / × / backdrop close); one sheet at a time: a dialog hides
// the tap sheet until it closes. Nothing here is stored or counted.
const WIDE=matchMedia('(min-width:768px)'),RS=document.documentElement.style;
let padNow=null,seen=null,pinDue=0,pinAim=0,dlg=null,dlgFrom=null,padWait=false,headOf=null;
// FT1: the short bar #tbar at the bottom, in the tap sheet's place (never both). BAR: '' closed, 'said' (what just happened,
// Undo), 'cross' (a new spot under the cross-hair), 'move'. barEnd / dlgEnd: run once when the bar / dialog closes. pinAt:
// the selected saved spot's place (its 48 px marker stands above the point), else null and the tapped pin counts.
let BAR='',barEnd=null,dlgEnd=null,pinAt=null;
// FT2: GOID, the id of the spot the hunter is going back to ('' = none), is its own state, never a BAR value, so no other bar
// or sheet ends it. Its bar #gobar is on top only when nothing else is (dialog, cross-hair / Move / Check a spot, tap sheet,
// "marked" bar, in that order); otherwise it is the pill #gopill in the county list's place. Only Stop and Turn off end it.
let GOID='';
const goUp=()=>!!GOID&&!BAR&&!checking&&!dlg&&$('spot').hidden;
function barShow(k,end){barHide();BAR=k;barEnd=end||null;$('tbar').hidden=false;$('cross').hidden=k==='said'&&!checking;fitSheet();panPin()}
function barHide(){if(!BAR)return;const f=barEnd;BAR='';barEnd=null;$('tbar').hidden=true;$('cross').hidden=!checking;if(f)f();fitSheet()}
// The lower column (Tools, Check, Mark, Here) keeps 8 px from the zoom buttons: over the bar on a phone it becomes a row
// (.low-row); where even that, or the column at rest, has no room, zoom steps aside (.zoom-off; pinch still zooms). Not
// for the tap sheet (peekFit's .spot-tall); a short landscape screen always has the row. Where the row itself comes up to
// Layers and Night (large text on a small phone) it gets .low-tight, and .low-icons if it takes two rows; the bar is then
// lower, so fitSheet() measures it again (true). FT2c: Check a spot's long button gets the icon form too where it would reach the
// top row over an open tap sheet (true: measure again), or, with nothing open, Layers and Night or the cross-hair itself (in a
// row, .low-row).
function lowFit(bar,open){const R=document.documentElement,lo=document.querySelector('.col.low');R.classList.remove('low-row','zoom-off','low-tight','low-icons');
  if(!lo||!lo.offsetHeight)return false;const wide=WIDE.matches,tb=$('toprow').getBoundingClientRect().bottom,top=()=>lo.getBoundingClientRect().top,hit=()=>top()<tb+120+zoomH+8,
    icons=()=>{if(lo.offsetHeight>60)R.classList.add('low-icons')},
    onCross=()=>{const g=$('checkgo');if(g.hidden)return false;const r=g.getBoundingClientRect(),y=innerHeight/2;return r.top<y+8&&r.bottom>y-8&&r.left<innerWidth/2+8};
  if(open&&!wide){if(top()>=tb+4)return false;icons();return true}
  if(innerHeight<=560&&!bar){if(!wide&&top()<tb+116)icons();return false}
  if(!wide&&innerHeight>560&&(bar?hit():top()<tb+116||onCross())){R.classList.add('low-row');if(!bar)icons()}if(hit())R.classList.add('zoom-off');
  if(!bar||wide||top()>=tb+116)return false;R.classList.add('low-tight');icons();return true}
// UX-TP2: show() writes the spot's title row (#sph) for the panel content it just wrote (headOf = that content's first
// node); any other writer of #panel (Check a spot's instructions, My location's messages, ×) replaces that node, and
// spotSync then empties the title, so a title never sits over another spot's or a message's content.
function spotHead(t,m){$('sph').innerHTML=`<h2>${t}</h2><p>${m}</p>`;headOf=$('panel').childNodes[0]||null;sendBtn()}
const mapSized=()=>{const c=map.getContainer(),v=map.getCanvas();return v.clientWidth===c.clientWidth&&v.clientHeight===c.clientHeight};
// IN3-1: the phone peek's height. need = the sheet's top to the bottom of "Use this spot", plus the panel's scrollTop
// and the sheet's bottom padding (independent of the sheet's own height, so setting it never feeds back); cap = what's
// left under the top row and the status column (lch = --lcolh) once the lower button row (a row while the sheet is open,
// raised by the help chip's height on screens over 560 px high, as .col.low's bottom is) and the credits fit; the CSS
// max height is max(45dvh, --peekh) (at least 60dvh on short landscape screens). .spot-tall: the lower row would reach
// the zoom buttons (toprow + 120 px mirrors their CSS top, st + 176; plus their height), so the upper buttons, zoom, help
// chip and zoom hint step aside as on short screens. The zoom and help chip heights are kept from the last time they
// showed (.spot-tall hides them, so a hidden one never flips the class back). Focus on a button it hides (the upper
// buttons, zoom, the zoom hint) moves to the panel. fitSheet() calls it in its own try: an error resets --peekh to 0.
let zoomH=90,mbH=0;
function peekFit(sp,open,wide,ch,lch){const R=document.documentElement,btn=open&&!wide&&!sp.classList.contains('full')&&$('panel').querySelector('a.btn.go'),
    lo=document.querySelector('.col.low'),mb=$('mbot'),tb=$('toprow').getBoundingClientRect().bottom,lowH=lo?lo.offsetHeight:0,
    z=document.querySelector('.maplibregl-ctrl-top-right'),mbn=mb?mb.offsetHeight:0,lowUp=innerHeight>560?mbn:0;
  if(z&&z.offsetHeight)zoomH=z.offsetHeight;if(mbn||!R.classList.contains('spot-tall'))mbH=mbn;
  let ph=0;if(btn){const t=sp.getBoundingClientRect().top,need=btn.getBoundingClientRect().bottom+$('panel').scrollTop-t+parseFloat(getComputedStyle(sp).paddingBottom),
    cap=innerHeight-tb-8-lch-lowH-lowUp-8-ch;ph=Math.ceil(Math.max(0,Math.min(need,cap)))}
  RS.setProperty('--peekh',ph+'px');
  const sh=open&&!wide?sp.getBoundingClientRect().height:0,tall=!!sh&&innerHeight-sh-ch-8-(innerHeight>560?mbH:0)-lowH<tb+120+zoomH+8;
  R.classList.toggle('spot-tall',tall);
  const a=document.activeElement;if(tall&&a&&a.closest&&a.closest('.col.up,.maplibregl-ctrl-top-right,.zoomhint'))$('panel').focus()}
function fitSheet(){const sp=$('spot'),open=!sp.hidden&&!dlg,wide=WIDE.matches,go=goUp();$('gobar').hidden=!go;$('gopill').hidden=!GOID||go;$('county').hidden=!!GOID&&!go;const HC=document.documentElement.classList,pt=$('panel').scrollTop,bt=$(go?'gobar':'tbar').scrollTop;HC.remove('low-tight','low-icons','place-tight','place-top','place-low');const lc=$('lcol').offsetHeight;
  document.documentElement.classList.toggle('spot-open',open);document.documentElement.classList.toggle('spot-full',open&&sp.classList.contains('full'));
  RS.setProperty('--lcolh',(lc?lc+8:0)+'px');
  try{peekFit(sp,open,wide,$('cbar').offsetHeight,lc?lc+8:0)}catch(e){console.error('IN3-1 peekFit',e);RS.setProperty('--peekh','0px')}
  const bar=(!!BAR||go)&&!open&&!dlg;document.documentElement.classList.toggle('bar-open',bar);document.documentElement.classList.toggle('go-bar',bar&&go);
  const be=bar?$(go?'gobar':'tbar'):null;
  const r=open?sp.getBoundingClientRect():be?be.getBoundingClientRect():null,pl=r&&wide?Math.ceil(r.right):0;let ch=$('cbar').offsetHeight,sh=r&&!wide?Math.ceil(r.height):0;
  RS.setProperty('--sheeth',sh+'px');RS.setProperty('--credh',ch+'px');RS.setProperty('--mboth',$('mbot').offsetHeight+'px');
  const again=()=>{sh=Math.ceil((open?sp:be).getBoundingClientRect().height);ch=$('cbar').offsetHeight;RS.setProperty('--sheeth',sh+'px');RS.setProperty('--credh',ch+'px')};
  try{if(lowFit(bar,open)){if(open)peekFit(sp,open,wide,ch,lc?lc+8:0);again();RS.setProperty('--mboth',(open?$('mbot').offsetHeight:0)+'px')}
    // FT2c: the cross-hair is the middle of the clear map (the padding below): it never sits behind the top row, a status line or the help chip and notes.
    if(HC.contains('bar-place')&&bar&&!wide){const tb=$('toprow').getBoundingClientRect().bottom,up=()=>(innerHeight-sh-ch)/2-25;if(up()<tb){HC.add('place-tight');again()}if(lc&&up()<tb+8+lc)HC.add('place-top')}
    if(HC.contains('bar-place')&&bar&&$('mbot').offsetHeight&&$('mbot').getBoundingClientRect().top<(innerHeight-(sh?sh+ch:0))/2+25)HC.add('place-low');
    if(be)be.scrollTop=bt;if(open&&$('panel').scrollTop!==pt)$('panel').scrollTop=pt}catch(e){console.error('FT1 lowFit',e)}
  const p={top:0,right:0,bottom:sh?sh+ch:0,left:pl};
  if(!map){RS.setProperty('--padb',p.bottom+'px');RS.setProperty('--padl',p.left+'px');return}
  if(!padNow)padNow={top:0,right:0,bottom:0,left:0};if(p.bottom===padNow.bottom&&p.left===padNow.left)return;
  // Rotation / window resize: MapLibre resizes its canvas after the page does; until then its pixels are stale, so wait for
  // its 'resize' event (start() hooks it to fitSheet).
  if(!mapSized())return;
  // A jump would stop a move in progress (the pin ease, "Show it on the map", a drag): wait for its moveend (one listener).
  if(map.isMoving()){if(!padWait){padWait=true;map.once('moveend',()=>{padWait=false;fitSheet();panPin()})}return}
  // FT4: while something is measured the place under the cross-hair stays there and the map moves instead: the bar's height
  // changes with its words. A fix from the phone can change them, so this move asks for no owner labels of its own (lblHold).
  const c=map.getContainer(),mea=BAR==='measure'&&MEA,at=mea?aimAt():map.unproject([(c.clientWidth+p.left-p.right)/2,(c.clientHeight+p.top-p.bottom)/2]);if(mea)lblHold();
  padNow=p;RS.setProperty('--padb',p.bottom+'px');RS.setProperty('--padl',p.left+'px');map.jumpTo({center:at,padding:p},{lm1:true})}
// A newly shown spot (show() at new coordinates) whose pin is under the sheet, the top row, a floating button (FT1: at
// 320 x 568 it could sit under Check a spot) or off screen is eased into the clear part: only within 3 s of the show (the
// sheet grows when the land section arrives) and never during a move, so a map the hunter moved afterwards is left alone.
// A saved spot's marker counts with its full height (up), also over the "marked" bar.
// WX1c: dn = the room under the pin, more for the wind arrow (windDn). Only the first look at a spot moves the map for it
// (pinAim). The same room is left above; where both don't fit the pin rests as without wind. WX1d: g = how far the sheet and
// the lower row will still rise when the wind line comes (windGrow); that first look already clears them, if it can.
const lowRects=()=>[...document.querySelectorAll('.col>*,.maplibregl-ctrl-top-right,.lcol>*')].filter(e=>e.getClientRects().length).map(e=>e.getBoundingClientRect());
function panPin(){const p=dlg?null:$('spot').hidden?(BAR==='said'?pinAt:null):pinAt||pin&&pin.getLngLat();
  if(!p||!pinDue||Date.now()-pinDue>3000||!map||map.isMoving()||!mapSized())return;
  let g=0;const c=map.getContainer(),q=map.project(p),pd=padNow||{top:0,right:0,bottom:0,left:0},tb=$('toprow').getBoundingClientRect().bottom,up=pinAt?50:16,hw=pinAt?26:16,R=lowRects(),
    end=c.clientHeight-pd.bottom,first=pinAim!==pinDue,dn=windDn(),low=r=>r.top>=end/2?g:0,x0=pd.left+24,x1=c.clientWidth-pd.right-24,y0=tb+up,y1=end-24,
    clear=(x,y,d=12)=>x>=x0&&x<=x1&&y>=y0&&y<=y1&&y+Math.max(d,24)<=end-g&&!R.some(r=>x+hw>r.left&&x-hw<r.right&&y-up<r.bottom-low(r)&&y+d>r.top-low(r));
  // The middle of the clear band: under the top row (and a status line over the middle), above the lower row where it reaches the middle.
  const cx=(c.clientWidth+pd.left-pd.right)/2,mid=R.filter(r=>cx+hw>r.left&&cx-hw<r.right),t=Math.max(tb,...mid.filter(r=>r.top<end/2).map(r=>r.bottom)),b=()=>Math.min(end,...mid.filter(r=>r.top>=end/2).map(r=>r.top))-g,
    midY=(d,u)=>Math.round(Math.max(t+u+4,Math.min(b()-d-2,(t+b()+u-d)/2))-end/2);
  if(first)g=windGrow();if(g&&!clear(cx,end/2+midY(12,up)))g=0;
  pinAim=pinDue;if(clear(q.x,q.y,first?dn:12))return;
  let dy=midY(dn,Math.max(up,dn>12?dn:0));if(dn>12&&!clear(cx,end/2+dy,dn)){if(clear(q.x,q.y))return;dy=midY(12,up)}
  // No clear band in the middle (320 x 568 with a tall peek or Check a spot on): the nearest clear place, beside the buttons.
  let to=[0,dy];if(!clear(cx,end/2+dy)){let best=1e9;for(let y=Math.ceil(y0);y<=y1;y+=2)for(let x=Math.ceil(x0);x<=x1;x+=2){const d=Math.hypot(x-cx,y-end/2-dy);if(d<best&&clear(x,y)){best=d;to=[x-cx,y-end/2]}}}
  if(pinGps())VGPS=true;map.easeTo({center:p,offset:to},{lm1:true})}
function spotSync(){if(!headOf||$('panel').childNodes[0]!==headOf){headOf=null;$('sph').innerHTML=''}
  const has=$('panel').childNodes.length>0,fresh=has&&!!lastShow&&!(seen&&seen[0]===lastShow[0]&&seen[1]===lastShow[1]);
  if(has&&lastShow)seen=lastShow;if(!has)seen=null;
  if(fresh||!has)spotFull(false);if(fresh)pinDue=Date.now();
  if(has&&BAR)barHide();if(!has&&!pinAt)pinDue=0;$('spot').hidden=!has;if(has)$('maphelp').classList.add('used');fitSheet();panPin()}
new MutationObserver(spotSync).observe($('panel'),{childList:true});
if(window.ResizeObserver){const ro=new ResizeObserver(()=>{fitSheet();panPin()});for(const id of ['spot','tbar','gobar','cbar','mbot','lcol'])ro.observe($(id))}
// Before the map exists the page's own resize is enough; after, MapLibre's 'resize' (start()) reruns fitSheet and reopens
// the pin check, so a rotation never leaves the spot under the sheet or the docked card.
addEventListener('resize',()=>{if(!map)fitSheet()});
function mapResized(){if(pin&&lastShow&&!$('spot').hidden&&!FOL)pinDue=Date.now();fitSheet();panPin()}
// Peek (phones: max(45dvh, --peekh), IN3-1) or full height; a new spot opens at peek. Back to peek (Show less, a new spot) scrolls the panel to its top
// so the hours and "Use this spot" show (BUG-TP2-1); More keeps the scroll.
function spotFull(f){if(!f)$('panel').scrollTop=0;$('spot').classList.toggle('full',f);$('spotmore').setAttribute('aria-expanded',f);$('spotmore').setAttribute('aria-label',f?'Show less':'More about this spot');fitSheet()}
$('spotmore').addEventListener('click',()=>spotFull(!$('spot').classList.contains('full')));
// × / Esc: back to the state before a tap (no panel, pin or highlight; Check a spot ends).
// spotGen drops a re-show already queued by the panel ("Zoom in here", "Show it on the map").
function clearSpot(){landTok++;spotGen++;lastShow=null;SPOTLV=null;$('panel').innerHTML='';markOpen(null);if(pin){pin.remove();pin=null}if(map)highlight({})}
function closeSpot(){const inSheet=$('spot').contains(document.activeElement);if(checking)setChecking(false);clearSpot();if(inSheet)(map?map.getCanvas():$('check')).focus()}
$('spotx').addEventListener('click',closeSpot);
function openDlg(id,btn){if(dlg)closeDlg(false);dlg=$(id);dlgFrom=btn;dlg.hidden=$('backdrop').hidden=false;btn.setAttribute('aria-expanded','true');
  document.documentElement.classList.add('dlg-open');fitSheet();dlg.querySelector('h2').focus()}
function closeDlg(back){if(!dlg)return;const b=dlgFrom;dlg.hidden=$('backdrop').hidden=true;b.setAttribute('aria-expanded','false');dlg=dlgFrom=null;{const f=dlgEnd;dlgEnd=null;if(f)f()}
  document.documentElement.classList.remove('dlg-open');fitSheet();if(back!==false)b.focus()}
for(const [b,d] of [['laybtn','laysheet'],['menubtn','menusheet']])$(b).addEventListener('click',e=>{if(dlg&&dlg.id===d)closeDlg();else openDlg(d,e.currentTarget)});
for(const d of ['laysheet','menusheet','marksheet','namesheet'])$(d).addEventListener('click',e=>{if(e.target.closest('[data-close]'))closeDlg()});
$('backdrop').addEventListener('click',()=>closeDlg());
document.addEventListener('keydown',e=>{
  if(e.key==='Tab'&&dlg){const f=[...dlg.querySelectorAll('a[href],button,select,summary,input')].filter(x=>!x.disabled&&x.getClientRects().length);
    if(!f.length)return;const i=f.indexOf(document.activeElement);
    if(e.shiftKey&&i<=0){e.preventDefault();f[f.length-1].focus()}else if(!e.shiftKey&&(i<0||i===f.length-1)){e.preventDefault();f[0].focus()}return}
  if(e.key!=='Escape'||e.defaultPrevented)return;
  if(dlg){e.preventDefault();closeDlg()}else if(checking){e.preventDefault();setChecking(false);$('check').focus()}else if(BAR){e.preventDefault();if(BAR==='measure')folEnd(true);barHide();$('mark').focus()}else if(!$('spot').hidden){e.preventDefault();closeSpot()}});

// County picker: every county; the ones without land data yet are listed but can't be picked.
function drawPicker(have){const on=new Set(have.map(c=>c.name)),all=COUNTIES.c.map(c=>c[0]).sort(),
    o=(n,d)=>`<option value="${esc(n)}"${d?' disabled':''}>${esc(n)}${d?' (no land data yet)':''}</option>`;
  $('county').innerHTML='<option value="">Go to a county…</option><optgroup label="Land data">'+all.filter(n=>on.has(n)).map(n=>o(n,false)).join('')+
    '</optgroup><optgroup label="No land data yet">'+all.filter(n=>!on.has(n)).map(n=>o(n,true)).join('')+'</optgroup>'}
$('county').addEventListener('change',e=>{const n=e.target.value;if(!n||!map)return;folEnd(true);viewAway();countEv('map-picker','Map county picker');countyAt(0,0);const c=CO.find(x=>x[0]===n);
  if(c)map.fitBounds([[c[2][0],c[2][2]],[c[2][1],c[2][3]]],{padding:10})});
