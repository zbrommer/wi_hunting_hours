// ---- FT3: send a spot, and open one that was sent (docs/land-map.md, Page: Send a spot) ----
// A link holds the place, the zoom and a kind from the fixed list (MKK), all after the #, which browsers send to no server.
// The spot's name is only in the message text. Nothing here is fetched, counted or logged, and the only thing stored is
// that the first-use line was read (wiSendOk). check.py check_ft3.
const SEND_URL='https://wishootinghours.com/map/#',SEND_Z=15,SENT_ID='sent';
const SENDP='M12 15V3.5M7.5 8 12 3.5 16.5 8M5 12.5V20h14v-7.5',SAVEP='M4 3.5h16v13h-5l-3 4-3-4H4zM12 6.8v6.4M8.8 10h6.4';
const ownKind=k=>Object.prototype.hasOwnProperty.call(MKK,k);
// "Spot" for a place with no kind of its own (a tapped one goes as other).
const kindName=k=>k==='other'?'Spot':MKK[k];
const sendLink=p=>`${SEND_URL}${p.lat.toFixed(5)},${p.lon.toFixed(5)},${SEND_Z},${ownKind(p.kind)?p.kind:'other'}`;
const sendText=p=>`${p.label}: ${p.lat.toFixed(5)}, ${p.lon.toFixed(5)}\n${sendLink(p)}`;
// The open sheet's place: a saved spot, the spot a link brought, or any other place.
const sendFrom=()=>{const m=markBy(MKSEL);if(m)return m;if(!lastShow||lastShow[2]==='your location')return null;const [lat,lon,,id]=lastShow,k=id===SENT_ID&&SPOTIN?SPOTIN.kind:'other';return {kind:k,label:kindName(k),lat,lon}};
// Every sheet's action row gets Send (spotHead calls it), but not "You are here" (privacy.html: the phone's own position is
// never sent; the hunter can mark it, then send that), nor a place a link can't open (outside Wisconsin).
function sendBtn(){const g=$('panel').querySelector('.go1');if(g&&lastShow&&lastShow[2]!=='your location'&&linkIn(lastShow[0],lastShow[1])&&!g.querySelector('[data-snd="send"]'))g.insertAdjacentHTML('beforeend',`<button type="button" class="btn sv" data-snd="send">${mkSvg(SENDP)}<span>Send</span></button>`)}
// The first Send says who can see the link before anything is made to leave the page; after that Send goes straight on.
let SENDING=null;
function sendSpot(p,b){let ok=false;try{ok=localStorage.getItem('wiSendOk')==='1'}catch(e){}if(ok)sendGo(p,b);else sendSheet(p,b,'Anyone with this link can see this spot.',true)}
function sendSheet(p,b,note,go){SENDING=[p,b];$('sendnote').textContent=note;$('sendtxt').textContent=sendText(p);$('sendgo').hidden=!go;openDlg('sendsheet',b.isConnected?b:$('mark'))}
// The phone's share sheet; closed without sending, nothing is said. None, or one that fails: the text is copied, or shown to
// be copied by hand. Works with no signal.
async function sendGo(p,b){const t=sendText(p);
  if(navigator.share)try{await navigator.share({text:t});return}catch(e){if(e&&e.name==='AbortError')return}
  let ok=false;try{await navigator.clipboard.writeText(t);ok=true}catch(e){}
  if(!ok)sendSheet(p,b,'Press and hold the text to copy it.',false);
  else if(b.isConnected&&b.dataset.snd==='send'){b.querySelector('span').textContent='Link copied';mkSay('Link copied')}
  else if(!dlg&&$('spot').hidden)saidBar({k:p.kind,h:'Link copied'})}
$('sendsheet').addEventListener('click',e=>{if(e.target.closest('[data-close]')){closeDlg();return}
  if(!e.target.closest('#sendgo')||!SENDING)return;const [p,b]=SENDING;try{localStorage.setItem('wiSendOk','1')}catch(x){}closeDlg();sendGo(p,b)});
$('panel').addEventListener('click',e=>{const b=e.target.closest('[data-snd]');if(!b)return;if(b.dataset.snd==='save'){sentSave();return}const p=sendFrom();if(p)sendSpot(p,b)});

// SPOTIN: the spot this page's link brought ({kind, lat, lon}, set by hashView), in memory only, until the hunter saves it.
// It is shown as a spot marked from the sender's phone, which it can be: no owner lookup by itself, its label squares held
// (hashView holds them before there is a map), its view and county never kept or counted.
let SPOTIN=null;
const sentMark=()=>SPOTIN&&{...SPOTIN,id:SENT_ID,label:`${kindName(SPOTIN.kind)}, sent to you`,gps:true,acc:null,sent:true};
// By itself it opens once (sentAuto), and again on the map that Try again brings only if its sheet was still open (plainEnd),
// so it never takes the place of the way back. With no map its hours, numbers and Save show all the same. Until it is saved
// it is also in Tools (sentRow), so a closed sheet or a full list of spots doesn't lose it.
function sentAuto(){if(SPOTIN&&!SPOTIN.shown)sentShow()}
function sentShow(far){if(!SPOTIN)return;SPOTIN.shown=true;markGo(SPOTIN.lat,SPOTIN.lon,far||0,true);show(SPOTIN.lat,SPOTIN.lon,'saved GPS spot',SENT_ID)}
function sentRow(box){if(SPOTIN)box.insertAdjacentHTML('beforeend',`<p class="fine" style="margin:8px 0 0">Not saved: <button type="button" class="qbtn" data-sent>${kindName(SPOTIN.kind)}, sent to you</button></p>`)}
$('mklist').addEventListener('click',e=>{if(e.target.closest('[data-sent]')&&SPOTIN){closeDlg(false);folEnd(true);if(BAR)barHide();if(checking)setChecking(false);sentShow(2);$('panel').focus({preventScroll:true})}});
// back: Undo right after Save.
async function sentSave(){const s=SPOTIN;if(!s)return;const ok=await markSave(s.kind,{lat:s.lat,lon:s.lon,gps:true,acc:null,back:()=>{SPOTIN=s}});if(ok&&SPOTIN===s){SPOTIN=null;marksList()}}
// A sent link opened in a page that already shows the map: the browser changes only the part after the #. Any other link
// there changes nothing; both are cleared from the address. Before start() has read the address, it reads this one too.
addEventListener('hashchange',()=>{if(!location.hash||HASHV===undefined)return;const was=SPOTIN;SPOTIN=null;const v=hashView();try{history.replaceState(null,'',location.pathname+location.search)}catch(e){}
  if(!v||!SPOTIN){SPOTIN=was;return}HASHV=v;if(!map){if(lastShow&&lastShow[3]===SENT_ID)sentShow();return}folEnd(true);if(dlg)closeDlg(false);if(BAR)barHide();if(checking)setChecking(false);sentShow(2)});
