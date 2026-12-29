// ---- LM1: full-screen layout (MP1: the owner's design of Dec 22, docs/land-map.md "Page: layout") ----
// The tap card #spot is shown while #panel has content (every writer of #panel sets its innerHTML; a MutationObserver
// watches it) and closed by ×, Esc or emptying it. While it is open the map gets padding under (phones) or beside
// (WIDE) it, keeping the visible map still (the new padded center is the point already under that pixel), so
// the cross-hair (CSS --padb / --padl) and fitBounds use the clear part; a tapped spot left under the card is eased into
// view. These camera moves carry {lm1:true}: moveend never counts a county for them (AN2: a move the hunter didn't make,
// and My location's own county stays uncounted). The panels (Layers, Map style, Mark, My spots, Tools, a name, Share) are modal dialogs (focus to the
// title on open, back to the button on close, Tab stays inside, Esc / × / backdrop close); one at a time: on a phone a panel hides
// the tap card until it closes, on a wide or short screen they stand side by side. Nothing here is stored or counted.
// DOCK: a computer (the bars stand at the left, the four buttons at the right). WIDE: that, or a phone on its side: the card is docked at the left.
const DOCK=matchMedia('(min-width:900px) and (min-height:620px)'),WIDE=matchMedia('(min-width:900px) and (min-height:620px),(min-width:560px) and (max-height:619.98px)'),RS=document.documentElement.style;
let padNow=null,seen=null,pinDue=0,pinAim=0,dlg=null,dlgFrom=null,padWait=false,headOf=null;
// FT1: the short bar #tbar at the bottom, in the tap sheet's place (never both). BAR: '' closed, 'said' (what just happened,
// Undo), 'cross' (a new spot under the cross-hair), 'move'. barEnd / dlgEnd: run once when the bar / dialog closes. pinAt:
// the selected saved spot's place (its 48 px marker stands above the point), else null and the tapped pin counts.
let BAR='',barEnd=null,dlgEnd=null,pinAt=null;
// FT2: GOID, the id of the spot the hunter is going back to ('' = none), is its own state, never a BAR value, so no other bar
// or sheet ends it. Its bar #gobar is on top only when nothing else is (dialog, cross-hair / Move / Check a spot, tap sheet,
// "marked" bar, in that order); otherwise it is the pill #gopill in the search box's place. Only Stop and Turn off end it.
let GOID='';
const goUp=()=>!!GOID&&!BAR&&!checking&&!dlg&&$('spot').hidden;
function barShow(k,end){barHide();BAR=k;barEnd=end||null;$('tbar').hidden=false;if(k!=='said')credSet(false);$('cross').hidden=k==='said'&&!checking;fitSheet();panPin()}
function barHide(){if(!BAR)return;const f=barEnd;BAR='';barEnd=null;$('tbar').hidden=true;$('cross').hidden=!checking;if(f)f();fitSheet()}
// The bottom of what stands at the top: the search box's row, or the header where that row is hidden (a cross-hair on a short screen).
const topY=()=>$('toprow').getBoundingClientRect().bottom||$('hd').getBoundingClientRect().bottom;
// Where the lower buttons come up to the search box over a bar, the style button goes and the bar scrolls in the height that is
// left (.low-tight); the answer true: measure the bar again.
function lowFit(bar){const lo=document.querySelector('.col.low');if(!bar||!lo||!lo.offsetHeight||lo.getBoundingClientRect().top>=topY()+8)return false;document.documentElement.classList.add('low-tight');return true}
// UX-TP2: show() writes the spot's title row (#sph) for the panel content it just wrote (headOf = that content's first
// node); any other writer of #panel (Check a spot's instructions, My location's messages, ×) replaces that node, and
// spotSync then empties the title, so a title never sits over another spot's or a message's content.
const headFocus=()=>{const h=$('sph').querySelector('h2');if(h){h.tabIndex=-1;h.focus({preventScroll:true})}};
function spotHead(t,m){const s=$('sph'),on=s.querySelector('h2:focus');s.innerHTML=`<h2>${t}</h2><p>${m}</p>`;headOf=$('panel').childNodes[0]||null;sendBtn();if(on)headFocus()}
const mapSized=()=>{const c=map.getContainer(),v=map.getCanvas();return v.clientWidth===c.clientWidth&&v.clientHeight===c.clientHeight};
// The tap card's height on a phone: 60 % of the screen (the design), less where that would leave no room for the search box, the pin and Here
// over it; with Check a spot on, at most what keeps the cross-hair, in the clear map's middle, under the search box. The land comes first
// in the card and its buttons stay at its bottom, so both always show. That height never ends in the middle of a line: where one of the card's rows would be cut, the card is up to
// 40 px taller, or a little lower, so it ends between two rows (PEEKX; measured at the top of the card only, so a card being scrolled keeps its size). On a phone on its side
// the card has the whole height, and is up to 60 px lower for the same reason (--cutw). Where large text would leave the land's first line under the buttons, they go to the end of the card (.golow; not decided while the save box is open in them, which would take it out of sight).
// The land's first line is never one of them: the card doesn't end over that one (golow).
// HP9b: "Waterfowl, today" and "Not open here" under it are one row (pair), so the card never ends between them.
function peekRows(p){const one=lineOne(),L=[...leadLines().filter(q=>q.top>one-3).map(q=>({textContent:'land',getBoundingClientRect:()=>q})),...p.querySelectorAll('.hours h3,#hst,.hrs .t>span,.hrs .nop,.hrs .alt,.wl .wx,#landbtn>span,.nsv>span')],n=p.querySelector('.hrs .nop'),h=n&&p.querySelector('.hours h3');if(!h)return L;
  const a=h.getBoundingClientRect(),b=n.getBoundingClientRect(),q={top:a.top,bottom:b.bottom,height:b.bottom-a.top,pair:true};return L.filter(e=>e!==n&&e!==h&&e.id!=='hst').concat({textContent:'hours heading and '+n.textContent,getBoundingClientRect:()=>q})}
// The lines of a text, as they stand on the screen. Each piece of text is asked by itself: a range over a whole paragraph also gives the box of a block in it (.rl), and six lines would count as one.
function txtLines(e){const w=document.createTreeWalker(e,4),o=[];for(let n;n=w.nextNode();){if(n.parentNode.closest('.vh'))continue;const g=document.createRange();g.selectNodeContents(n);o.push(...[...g.getClientRects()].filter(x=>x.width>2&&x.height>2))}return o}
// The lines of the land's answer (where it is no card yet, its buttons too).
function leadLines(){const l=$('lead'),a=l?[...l.querySelectorAll('.lc p,.ld')].filter(x=>!x.classList.contains('vh')):[];return a.length||!l?a.flatMap(txtLines):[...txtLines(l),...[...l.querySelectorAll('button')].map(b=>b.getBoundingClientRect())]}
// Where the first line of the land's answer ends, in px from the top of the screen.
function lineOne(){const q=leadLines();return q.length?Math.min(...q.map(x=>x.bottom)):0}
// Where the first line of the rule under a bold answer ends ("No hunting here", then why); 0: there is none.
function ruleOne(){const e=$('lead')&&$('lead').querySelector('.lc .rl'),q=e?txtLines(e):[];return q.length?Math.min(...q.map(x=>x.bottom)):0}
let PEEKX=0,PEEKH=0,TOP0=false,SVW=false,SVB=null;
// top: the most the card may ever be, whatever asked for more (large text, a card left scrolled while the keyboard opens): what the search box
// leaves free. cap: what it takes by itself, in Check a spot also what keeps the cross-hair in the clear. Past cap go only the land's first line, where large text needs it, and,
// without a cross-hair, the first line of a rule and "Not open here" (LM7).
function peekFit(open,wide){if(!open){RS.setProperty('--peekh','60vh');return}const H=innerHeight,tb=topY(),top=H-tb-8,cap=Math.min(H-tb-120,checking?H-2*(tb+25):H),h=Math.round(Math.max(180,Math.min(.6*H,cap))),set=v=>RS.setProperty('--peekh',wide?v:Math.max(96,Math.min(v,top))+'px'),p=$('panel'),g=p.querySelector('.go1'),
    edge=()=>Math.min(g.getBoundingClientRect().top,p.getBoundingClientRect().bottom),C=$('spot').classList,row=y=>{for(const e of peekRows(p)){const q=e.getBoundingClientRect();if(q.height&&q.top<y-1&&q.bottom>y-2)return q}return null};
  PEEKH=Math.min(h,top);if(!g||p.scrollTop||C.contains('full')){set(wide?'60vh':h+(g?PEEKX:0));return}
  PEEKX=0;set(wide?'60vh':h);RS.setProperty('--cutw','0px');if(!($('svbox')&&!$('svbox').hidden)){C.remove('golow');C.toggle('golow',lineOne()>edge()-6)}
  // Still not in sight (large text makes the header and the title tall too): the card is as much taller as the line needs, up to the search box. In steps: a title taller than the card leaves the panel no height to measure.
  if(!wide&&C.contains('golow')){let i=0;for(let n;i<5&&(n=Math.ceil(lineOne()-edge())+10)>4;i++){PEEKX=Math.max(0,Math.min(PEEKX+n,top-h));set(h+PEEKX)}if(i)return}
  // Never the bold answer alone when up to 40 px more show the first line of its rule (past cap too, but never over the cross-hair).
  const y=edge(),q=row(y),n=wide?0:Math.ceil(ruleOne()-y)+2;if(n>0&&n<=40&&h+n<=(checking?cap:top)){PEEKX=n;set(h+n);return}
  if(!q)return;
  if(wide){const d=Math.ceil(y-q.top)+2;if(d<=(q.pair?80:60))RS.setProperty('--cutw',d+'px');return}
  // Taller by what that row needs, if no other row is cut then; else it ends over the row. The hours heading with "Not open here" (pair) is the answer: up to 72 px for it, past cap too but for a cross-hair; set() stops at the search box.
  const up=Math.ceil(q.bottom-y)+(q.pair?4:8);if(up<=(q.pair?72:40)&&(q.pair&&!checking||h+up<=cap)){set(h+up);if(!row(edge())){PEEKX=up;return}}
  PEEKX=Math.max(180-h,Math.floor(q.top-y)-2);set(h+PEEKX)}
// The "Spot saved" box stands over the buttons, unless it would then cover the land's first line at the card's first height, or push the buttons out of
// sight in their bar: there it is the last thing in the card, right over the bar, and scrolls with it (a tap on Saved brings it up). Decided when it opens
// (anew), so nothing moves under a finger; once more only when the land's answer comes in after that (landLead), and then the buttons stay where they are.
function svPlace(anew){const x=$('svbox'),p=$('panel'),g=x&&!x.hidden&&p.querySelector('.go1'),sp=$('spot');if(!g)return;if(anew&&x.parentNode!==g)g.prepend(x);if(x.parentNode!==g||sp.classList.contains('golow'))return;
  const a=document.activeElement,full=()=>g.scrollHeight>g.clientHeight+1,out=()=>{g.before(x);if(a&&x.contains(a))a.focus({preventScroll:true})},y=lineOne(),h=WIDE.matches?parseFloat(getComputedStyle(sp).maxHeight)+(parseFloat(RS.getPropertyValue('--cutw'))||0):PEEKH;if(full()||y&&y+p.scrollTop-sp.getBoundingClientRect().top+g.offsetHeight>h-6)out();else if(!anew)return;
  fitSheet();if(x.parentNode===g&&full()){out();fitSheet()}}
// Where the box is not over the buttons (it scrolls with the card, or they stand at the card's end) it can be under the fold. all: the box comes up; always
// its warning of a weak place, if it has one. The card opens in full where the box needs that.
function svShow(all){const x=$('svbox'),p=$('panel');if(!x)return;const g=p.querySelector('.go1'),inb=!!g&&x.parentNode===g,w=x.querySelector('.weak:not([role])');if(!g||!all&&!w||inb&&!$('spot').classList.contains('golow'))return;
  if(!WIDE.matches&&p.clientHeight-(inb?0:g.offsetHeight)<x.offsetHeight&&!$('spot').classList.contains('full')){spotFull(true);if(SVB)SVB.full=true}const q=p.getBoundingClientRect(),foot=inb?q.bottom:g.getBoundingClientRect().top;if(all)p.scrollTop+=x.getBoundingClientRect().top-q.top;
  if(w){const t=w.getBoundingClientRect();p.scrollTop+=Math.min(Math.max(0,t.bottom+8-foot),t.top-8-q.top)}}
// The land's answer came in (landLead; led: land cards are there, not only "still loading" or "didn't load"). SVW: a weak place was saved before it: what is written over its warning pushes it down, so it comes up again,
// until the land's cards are in or the hunter touches the card.
function svLate(){svPlace();if(!SVW)return;if((($('land')||{}).classList||{contains:()=>false}).contains('led'))SVW=false;svShow();svAt()}
// Where our own moves left the card (SVB.at): Undo puts back only those, never what the hunter scrolled or opened since.
function svAt(){if(SVB)SVB.at=$('panel').scrollTop}
for(const e of ['pointerdown','wheel','keydown'])$('spot').addEventListener(e,()=>{SVW=false},{passive:true});
function fitSheet(){const sp=$('spot'),wide=WIDE.matches,open=!sp.hidden&&(!dlg||wide),go=goUp();$('gobar').hidden=!go;$('gopill').hidden=!GOID||go;$('find').hidden=!!GOID&&!go;if(TOP0&&open){TOP0=false;$('panel').scrollTop=0}const HC=document.documentElement.classList,pt=$('panel').scrollTop,bt=$(go?'gobar':'tbar').scrollTop;HC.remove('low-tight','place-tight','place-top','place-low');const lc=$('lcol').offsetHeight;
  const bar=(!!BAR||go)&&!open&&!dlg,be=bar?$(go?'gobar':'tbar'):null,side=bar?DOCK.matches:wide,low=DOCK.matches?0:$('lowbar').offsetHeight;
  HC.toggle('spot-open',open);HC.toggle('spot-full',open&&sp.classList.contains('full'));HC.toggle('bar-open',bar);HC.toggle('go-bar',bar&&go);
  RS.setProperty('--lcolh',(lc?lc+8:0)+'px');RS.setProperty('--barh',low+'px');if($('hd').offsetHeight)RS.setProperty('--hdh',$('hd').offsetHeight+'px');peekFit(open,wide);
  const r=open?sp.getBoundingClientRect():be?be.getBoundingClientRect():null,pl=r&&side?Math.ceil(r.right):0;let sh=0;
  // up: what covers the map's bottom: the card (over the bottom bar), or a tool bar and the bottom bar under it.
  const up=()=>{sh=r&&!side?Math.ceil((open?sp:be).getBoundingClientRect().height)+(open?0:low):0;RS.setProperty('--base',(sh||low)+'px')};up();
  try{if(lowFit(bar))up();
    // FT2c: the cross-hair is the middle of the clear map (the padding below): it never sits behind the top row, a status line or the notes.
    if(HC.contains('bar-place')&&bar&&!side){const tb=topY(),at=()=>(innerHeight-sh)/2-25;if(at()<tb){HC.add('place-tight');up()}if(lc&&at()<tb+8+lc)HC.add('place-top')}
    if(HC.contains('bar-place')&&bar&&$('mbot').offsetHeight&&$('mbot').getBoundingClientRect().top<(innerHeight-sh)/2+25)HC.add('place-low');
    if(be)be.scrollTop=bt;if(open&&$('panel').scrollTop!==pt)$('panel').scrollTop=pt}catch(e){console.error('FT1 lowFit',e)}
  const p={top:0,right:0,bottom:sh,left:pl};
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
// 320 x 568 it could sit under Here) or off screen is eased into the clear part: only within 3 s of the show (the
// sheet grows when the land section arrives) and never during a move, so a map the hunter moved afterwards is left alone.
// A saved spot's marker counts with its full height (up), also over the "marked" bar.
// WX1c: dn = the room under the pin, more for the wind tag beside it (windDn). Only the first look at a spot moves the map for it
// (pinAim), so wind that comes late never does. The same room is left above; where both don't fit the pin rests as without wind.
const lowRects=()=>[...document.querySelectorAll('.col>*,.maplibregl-ctrl-top-right,.lcol>*,#cbar')].filter(e=>e.getClientRects().length).map(e=>e.getBoundingClientRect());
// The part of the map nothing covers, less a label's half width: [west, south, east, north], or null where that is too small to matter.
function sightPx(){const m=map.getContainer(),p=padNow||{left:0,right:0,bottom:0},x0=p.left+50,x1=m.clientWidth-p.right-50,y0=topY()+20,y1=m.clientHeight-p.bottom-20;return x1>x0&&y1>y0?[x0,y0,x1,y1]:null}
function lblSight(){const q=sightPx();if(!q)return null;const [x0,y0,x1,y1]=q,a=map.unproject([x0,y1]),b=map.unproject([x1,y0]);return [a.lng,a.lat,b.lng,b.lat]}
// The number of the ownership shape drawn at a place in sight, or null: lblThin tells one block of public land from the next by it.
function blockAt(x,y){try{const f=map.queryRenderedFeatures(map.project([x,y]),{layers:['hit-own']})[0];return f?f.properties.o:null}catch(e){return null}}
// What the wind tag must not go behind (windPlace): those, the header, the search box's row, and a panel that stands beside the map.
const tagRects=()=>[...lowRects(),...[$('hd'),$('toprow'),WIDE.matches?dlg:null].filter(e=>e&&e.getClientRects().length).map(e=>e.getBoundingClientRect())];
function panPin(){const p=dlg?null:$('spot').hidden?(BAR==='said'?pinAt:null):pinAt||pin&&pin.getLngLat();
  if(!p||!pinDue||Date.now()-pinDue>3000||!map||map.isMoving()||!mapSized())return;
  const c=map.getContainer(),q=map.project(p),pd=padNow||{top:0,right:0,bottom:0,left:0},tb=topY(),up=pinAt?50:16,hw=pinAt?26:16,R=lowRects(),
    end=c.clientHeight-pd.bottom,first=pinAim!==pinDue,dn=windDn(),x0=pd.left+24,x1=c.clientWidth-pd.right-24,y0=tb+up,y1=end-24,
    clear=(x,y,d=12)=>x>=x0&&x<=x1&&y>=y0&&y<=y1&&y+d<=end&&!R.some(r=>x+hw>r.left&&x-hw<r.right&&y-up<r.bottom&&y+d>r.top);
  pinAim=pinDue;if(clear(q.x,q.y,first?dn:12))return;
  // The middle of the clear band: under the top row (and a status line over the middle), above the lower row where it reaches the middle.
  const cx=(c.clientWidth+pd.left-pd.right)/2,mid=R.filter(r=>cx+hw>r.left&&cx-hw<r.right),t=Math.max(tb,...mid.filter(r=>r.top<end/2).map(r=>r.bottom)),b=Math.min(end,...mid.filter(r=>r.top>=end/2).map(r=>r.top)),
    midY=(d,u)=>Math.round(Math.max(t+u+4,Math.min(b-d-2,(t+b+u-d)/2))-end/2);
  let dy=midY(dn,Math.max(up,dn>12?dn:0));if(dn>12&&!clear(cx,end/2+dy,dn)){if(clear(q.x,q.y))return;dy=midY(12,up)}
  // No clear band in the middle (320 x 568 with a tall peek or Check a spot on): the nearest clear place, beside the buttons.
  let to=[0,dy];if(!clear(cx,end/2+dy)){let best=1e9;for(let y=Math.ceil(y0);y<=y1;y+=2)for(let x=Math.ceil(x0);x<=x1;x+=2){const d=Math.hypot(x-cx,y-end/2-dy);if(d<best&&clear(x,y)){best=d;to=[x-cx,y-end/2]}}}
  if(pinGps())VGPS=true;map.easeTo({center:p,offset:to},{lm1:true})}
function spotSync(){if(!headOf||$('panel').childNodes[0]!==headOf){headOf=null;$('sph').innerHTML=''}
  const has=$('panel').childNodes.length>0,fresh=has&&!!lastShow&&!(seen&&seen[0]===lastShow[0]&&seen[1]===lastShow[1]);
  if(has&&lastShow)seen=lastShow;if(!has)seen=null;
  if(fresh)credBegin();if(fresh||!has)spotFull(false);if(fresh)pinDue=Date.now();
  if(has&&BAR)barHide();if(!has&&!pinAt)pinDue=0;$('spot').hidden=!has;if(has)$('maphelp').classList.add('used');fitSheet();panPin();windPlace()}
new MutationObserver(spotSync).observe($('panel'),{childList:true});
// The website's font arrives after the first words are drawn (swap): the tag and the card are measured again.
try{document.fonts.addEventListener('loadingdone',()=>{fitSheet();windPlace()})}catch(e){}
if(window.ResizeObserver){const ro=new ResizeObserver(()=>{fitSheet();panPin();windPlace()});for(const id of ['spot','tbar','gobar','hd','lowbar','mbot','lcol','toprow','cbar'])ro.observe($(id))}
// Before the map exists the page's own resize is enough; after, MapLibre's 'resize' (start()) reruns fitSheet and reopens
// the pin check, so a rotation never leaves the spot under the sheet or the docked card.
addEventListener('resize',()=>{if(!map)fitSheet()});
function mapResized(){if(pin&&lastShow&&!$('spot').hidden&&!FOL)pinDue=Date.now();fitSheet();panPin()}
// The card's first height (peekFit) or full height, by the handle at its top; a new spot opens at the first. Back to it (Show less, a new spot) scrolls the
// panel to its top so the land and the hours show (BUG-TP2-1); Show more keeps the scroll. A panel nobody can see doesn't take a new scroll (closed, or under another
// panel), so fitSheet does it once the card is on screen (TOP0), whatever opened it.
function spotFull(f){if(!f)TOP0=true;if(SVB)SVB.full=false;$('spot').classList.toggle('full',f);$('spotmore').setAttribute('aria-expanded',f);$('spotmore').setAttribute('aria-label',f?'Show less':'Show more');fitSheet()}
$('spotmore').addEventListener('click',()=>spotFull(!$('spot').classList.contains('full')));
// × / Esc: back to the state before a tap (no panel, pin or highlight; Check a spot ends).
// spotGen drops a re-show already queued by the panel ("Zoom in here", "Show it on the map").
function clearSpot(){landTok++;spotGen++;lastShow=null;SPOTLV=null;LANDNO='';$('panel').innerHTML='';markOpen(null);if(pin){pin.remove();pin=null}if(map)highlight({})}
function closeSpot(){const inSheet=$('spot').contains(document.activeElement);if(checking)setChecking(false);clearSpot();if(inSheet)(map?map.getCanvas():$('mark')).focus()}
$('spotx').addEventListener('click',closeSpot);
function openDlg(id,btn){if(dlg)closeDlg(false);dlg=$(id);dlgFrom=btn;dlg.hidden=$('backdrop').hidden=false;btn.setAttribute('aria-expanded','true');
  document.documentElement.classList.add('dlg-open');fitSheet();windPlace();dlg.querySelector('h2').focus()}
function closeDlg(back){if(!dlg)return;const b=dlgFrom;dlg.hidden=$('backdrop').hidden=true;b.setAttribute('aria-expanded','false');dlg=dlgFrom=null;{const f=dlgEnd;dlgEnd=null;if(f)f()}
  document.documentElement.classList.remove('dlg-open');fitSheet();windPlace();if(back!==false)b.focus()}
for(const [b,d] of [['laybtn','laysheet'],['stybtn','stysheet'],['spotsbtn','spotsheet'],['menubtn','menusheet']])$(b).addEventListener('click',e=>{if(dlg&&dlg.id===d)closeDlg();else openDlg(d,e.currentTarget)});
for(const d of ['laysheet','stysheet','spotsheet','menusheet','marksheet','namesheet'])$(d).addEventListener('click',e=>{if(e.target.closest('[data-close]'))closeDlg()});
$('backdrop').addEventListener('click',()=>closeDlg());
document.addEventListener('keydown',e=>{
  if(e.key==='Tab'&&dlg){const f=[...dlg.querySelectorAll('a[href],button,select,summary,input')].filter(x=>!x.disabled&&x.getClientRects().length);
    if(!f.length)return;const i=f.indexOf(document.activeElement);
    if(e.shiftKey&&i<=0){e.preventDefault();f[f.length-1].focus()}else if(!e.shiftKey&&(i<0||i===f.length-1)){e.preventDefault();f[0].focus()}return}
  if(e.key!=='Escape'||e.defaultPrevented)return;
  if(dlg){e.preventDefault();closeDlg()}else if(checking&&map&&!$('spot').hidden&&$('spot').contains(document.activeElement)){e.preventDefault();map.getCanvas().focus({preventScroll:true})}else if(checking){e.preventDefault();setChecking(false);$('menubtn').focus()}else if(BAR){e.preventDefault();if(BAR==='measure')folEnd(true);barHide();$('mark').focus()}else if(!$('spot').hidden){e.preventDefault();closeSpot()}});

// ---- the map's credits and notices ----
// Open when the map loads (credMap), then folded into the "i" after the hunter's first move or tap (credBegin) or 8 seconds, not while the keyboard is in them, and at once
// when a cross-hair needs the room;
// one tap on the "i" shows them again, and the full card, which covers it, has "Map credits".
// .begun: that first move or tap. One tip at a time: "Tap any spot" before it, then the zoom button where the map is zoomed out (page.css).
let CREDT=0,credOnce=()=>{};
const credBegin=()=>{document.documentElement.classList.add('begun');credOnce()};
function credSet(on){clearTimeout(CREDT);$('cbar').classList.toggle('open',on);$('credbtn').setAttribute('aria-expanded',on)}
const credFold=()=>{if($('cbar').contains(document.activeElement)){clearTimeout(CREDT);CREDT=setTimeout(credFold,4e3);return}credSet(false)};
function credMap(){credSet(true);let on=true;const f=credOnce=()=>{if(on){on=false;credFold()}};map.once('load',()=>{if(on)CREDT=setTimeout(f,8e3)});map.on('movestart',e=>{if(e.originalEvent)credBegin()});map.on('click',credBegin)}
$('credbtn').addEventListener('click',()=>credSet(!$('cbar').classList.contains('open')));
$('panel').addEventListener('click',e=>{if(!e.target.closest('#credgo'))return;spotFull(false);credSet(true);$('credbtn').focus()});
// Land details, opened or closed; on a phone the card is made tall and the row goes to its top, as for the wind's hours.
$('panel').addEventListener('click',e=>{const b=e.target.closest('#landbtn');if(!b)return;FOLD=!FOLD;foldSet();if(!FOLD)$('ownsay').textContent='';if(FOLD&&!WIDE.matches){spotFull(true);b.scrollIntoView({block:'start'})}else fitSheet()});

// ---- the card, read aloud once ----
// The card is written several times while its answer comes in, and again by Save, so it is no live region itself. #landsay says it once for every spot shown (the place, the hours, that they are
// an estimate or a zone or area line is near, the land), and is empty from the moment another card opens: a moment after the land's
// answer is in (the last write). One that takes long is said as it stands. After that only what changed is said: the land's words, or the hours' own sentence (#hsr: legal time
// starts or ends). A card without a land block (a message) is said when its words or its place change.
// SAYG: the card said last, by its first element (new for every spot; a note or a button put in the card later leaves it). SAYX, SAYH: its words; SAYP: a message's place.
let SAYT=0,SAYG=null,SAYX='',SAYH='',SAYP=null,SAYL=null;const SAY_IN=200,SAY_LATE=6e3,SAY_WAIT=/^Reading the land data/;
// The words of a piece of the card, without its buttons.
function cardWords(e){if(!e)return '';const d=document.createElement('div');d.innerHTML=e.innerHTML.replace(/<(button|svg)[\s\S]*?<\/\1>/g,'').replace(/<\/(?:p|div|h\d|li|b|small|summary)>/g,'$& ');return d.textContent.replace(/\s+/g,' ').trim()}
// SAYL: the spot whose land is still being read has its timer running; other writes don't put it off.
function cardSay(){const p=$('panel'),l=$('land'),g=p.firstChild,w=!!l&&(LANDW||SAY_WAIT.test(l.textContent||''));if(g&&w&&SAYL===g)return;clearTimeout(SAYT);SAYL=w?g:null;if(g!==SAYG){$('landsay').textContent='';$('ownsay').textContent=OWSX=''}
  if(!g){SAYG=null;SAYX='';return}if(!l&&cardWords(p)!==SAYX)SAYX='';
  SAYT=setTimeout(()=>{SAYL=null;if(g!==p.firstChild)return;const t=cardWords($('land')?$('lead'):p),h=cardWords($('hsr')),again=SAYG===g;let s=t;
    if($('land'))s=again?[t!==SAYX&&t,h!==SAYH&&h].filter(Boolean).join(' '):[p.querySelector('.vh'),...p.querySelectorAll('.hours .chk,.hours .est,.hours .warn')].map(cardWords).concat(t).filter(Boolean).join(' ');else if(t===CHECK_MSG||t===SAYX&&samePlace(SAYP,lastShow))s='';
    SAYG=g;SAYX=t;SAYH=h;SAYP=lastShow;ownSay();if(!s)return;const n=$('landsay');n.textContent='';setTimeout(()=>{if(g===p.firstChild)n.textContent=s},60)},w?SAY_LATE:SAY_IN)}
// LF1: the owner has a line of its own (#ownsay), so it never cuts the land off: once the land was said and the lookup has ended, once a card, and only while Land details,
// where the owner stands, is open (closed: nothing, also not when it is opened later: then it is read there). Never for the phone's own place or a saved spot, nor for a parcel the card has left meanwhile (a repaired tile can put another one under the spot). OWSX: the words of this card.
let OWSX='';
function ownSay(){const g=$('panel').firstChild,b=OWNB,n=$('ownsay');if(!g||SAYG!==g)return;const k=!!b&&napiKnown(b.pid),s=b&&ownEl()&&!NAPI.mine&&(k||!NAPI.w.has(b.pid))?(k?'Owner: ':'')+ownerOf(b.pid)+'.':'';
  if(s===OWSX)return;OWSX=s;n.textContent='';if(s)setTimeout(()=>{if(g===$('panel').firstChild&&OWSX===s&&FOLD){if(OWNB&&OWNB.pid===b.pid)n.textContent=s;else{OWSX='';ownSay()}}},150)}
new MutationObserver(cardSay).observe($('panel'),{childList:true,subtree:true,characterData:true});
