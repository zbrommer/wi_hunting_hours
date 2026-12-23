// ---- FT4: Measure, a line or a ring, and a ring kept on a spot (docs/land-map.md, Page: Measure) ----
// The bar is one of the bars that place something (BAR 'measure', markPlace): the map moves under the cross-hair and the
// number follows. Lines and rings are drawn as SVG over the map, not as map layers, and are gone with Done; only a ring kept
// on a saved spot is stored (its ring field, by markEdit). Nothing here is sent, counted or logged. check.py check_ft4.
// The rule at 100 yards, from the DNR's regulations (the PR quotes them). The ring is never called a legal check.
const MEA_RULE='On land you don’t own, public land and water included, state rules bar firing a gun within 100 yards of a building meant for people to be in, without permission from its owner or occupant. This ring is a guide; check the regulations.';
const MEA_NEAR=24,MEA_TAP=12,MEA_SIZES=[100,200,300];
// MEA: null, or {ring: a ring and not a line, pts: the line's points (the first can be the hunter's own fix, with its acc: me
// while it moves with the live dot, was once it stays put),
// yd: the ring's size, at: where a ring was set}. MSV: the drawing, one per map.
let MEA=null,MSV=null;
const meaYd=(a,b)=>cwdKm(a.lat,a.lon,b.lat,b.lon)*1000*YD;
const meaTxt=yd=>yd<100?`${Math.round(yd)} yd`:yd<3520?`${(Math.round(yd/5)*5).toLocaleString('en-US')} yd`:`${(yd/1760).toFixed(yd<17600?2:1)} mi`;
const meaAlso=yd=>yd<100?`${Math.round(yd*3)} ft`:yd>=880&&yd<3520?`${(yd/1760).toFixed(2)} mi`:'';
// aimAt: a tapped place counts at once, while the map is still gliding to it.
const meaMid=()=>{const c=aimAt();return {lat:c.lat,lon:c.lng}};
const meaSum=p=>p.reduce((s,x,i)=>i?s+meaYd(p[i-1],x):0,0);
// The saved spot under the cross-hair, or null.
const meaSpot=()=>{const q=map.project(aimAt());let b=null,d=MEA_NEAR;for(const m of MARKS){const p=map.project([m.lon,m.lat]),e=Math.hypot(p.x-q.x,p.y-q.y);if(e<=d){d=e;b=m}}return b};
// The line's start is the hunter's own fix (me): it goes with the live dot, so "from you" stays true. With a point added, the
// dot off or old (hollow, LV_OLD), it stays put for good, and the words say so. Called by liveDraw: each fix, and every 2 s.
const meaMe=f=>({lat:f.lat,lon:f.lng,acc:f.acc,me:true}),meaWeak=()=>{const a=MEA.pts.length?MEA.pts[0].acc:0;return a*YD>MK_WEAK?`GPS ±${Math.round(a*YD)} yd`:''};
function meaStay(){const a=MEA.pts[0];if(a&&a.me)MEA.pts[0]={lat:a.lat,lon:a.lon,acc:a.acc,was:true}}
function meaLive(){if(!MEA||!MEA.pts.length||!MEA.pts[0].me)return;if(liveOn()&&FIX&&goodFix(FIX)&&fixAge()<LV_OLD)MEA.pts[0]=meaMe(FIX);else meaStay();meaDraw()}
function meaOpen(){const l=liveNow();if(dlg)closeDlg(false);
  if(!markPlace('measure','<div class="seg two" role="group" aria-label="What to measure"><button type="button" class="btn" data-tb="line">Line</button><button type="button" class="btn" data-tb="ring">Ring</button></div>'+
    '<div class="mea"><b id="meabig"></b><span class="rul"><i id="measub"></i><i id="meaalso"></i></span></div>'+
    `<div class="seg mer" id="mearow" role="group" aria-label="Ring size in yards"><button type="button" class="btn" data-yd="-25" aria-label="25 yards smaller">−</button>${MEA_SIZES.map(y=>`<button type="button" class="btn" data-size="${y}">${y}</button>`).join('')}<button type="button" class="btn" data-yd="25" aria-label="25 yards larger">+</button></div>`+
    `<p class="mksub" id="mearule">${MEA_RULE}</p>`+
    '<div class="acts meab"><button type="button" class="btn" id="meaundo" data-tb="undo">Undo</button><button type="button" class="btn go" data-tb="add"><span class="rul"><span id="meaadd"></span></span></button><button type="button" class="btn" data-tb="done">Done</button></div>')){
    saidBar({k:'other',h:'The map isn’t open',s:'Measuring needs the map.',bad:true});return}
  MEA={ring:false,pts:l?[meaMe(l)]:[],yd:200,at:null};
  const f=barEnd;barEnd=()=>{f();MEA=null;meaDraw()};$('tbar').onclick=meaClick;meaShow();
  mkSay(`Measuring a line${l?' from where you are':''}. ${l&&meaWeak()?meaWeak()+'. ':''}Move the map; Enter adds a point at the cross-hair. Escape ends it.`)}
// The bar's parts for a line or a ring, then its words and the drawing. A taller or shorter bar moves the cross-hair on the
// screen, so the map moves with it: the place under it stays.
function meaShow(){const r=MEA.ring,c=aimAt();for(const b of $('tbar').querySelectorAll('[data-tb="line"],[data-tb="ring"]'))b.setAttribute('aria-pressed',String(b.dataset.tb==='ring'===r));
  for(const b of $('tbar').querySelectorAll('[data-size]'))b.setAttribute('aria-pressed',String(+b.dataset.size===MEA.yd));
  $('mearow').hidden=!r;$('mearule').hidden=!r||MEA.yd!==100;$('meaundo').hidden=r;fitSheet();const n=map.getCenter();if(!map.isMoving()&&(n.lat!==c.lat||n.lng!==c.lng))map.jumpTo({center:[c.lng,c.lat]},{lm1:true});meaDraw()}
// In the words beside the big number, a number never parts from its unit where they wrap.
function meaWords(){const p=MEA.pts,set=(id,s)=>{const t=id==='measub'||id==='meaalso'?s.replace(/(GPS|\d) (?=±|yd|ft|mi)/g,'$1\u00a0'):s;if($(id).textContent!==t)$(id).textContent=t};
  if(MEA.ring){const m=meaSpot();set('meabig',`${MEA.yd.toLocaleString('en-US')} yd`);set('meaalso','');set('measub',MEA.at?'every way from where you set it':m?'every way from this spot':'every way from the cross-hair');set('meaadd',m?`Keep on ${m.label}`:'Set ring here');return}
  set('meaadd','Add point');if(!p.length){set('meabig','0 yd');set('meaalso','');set('measub','Put the cross-hair on the start');return}
  const a=p[p.length-1],c=meaMid(),leg=meaYd(a,c),all=meaSum(p)+leg,dir=leg<1?'':cwdDir(a.lat,a.lon,c.lat,c.lon,true),w=a.me?'from you':'from where you started';
  set('meabig',meaTxt(all));set('meaalso',[meaAlso(all),meaWeak()].filter(Boolean).join(' · '));
  set('measub',p.length===1&&(a.me||a.was)?(dir?dir+' '+w:w):(p.length>1?`last leg ${meaTxt(leg)}`:'to the cross-hair')+(dir?', '+dir:''))}
// A point at the cross-hair, or where the map was tapped (the map then glides there, so the line ends in it); the second tap of a double tap adds none.
function meaAdd(c){const p=MEA.pts,l=p[p.length-1];if(l){const a=map.project([l.lon,l.lat]),b=map.project([c.lon,c.lat]);if(Math.hypot(a.x-b.x,a.y-b.y)<MEA_TAP)return}
  meaStay();p.push(c);meaDraw();mkSay(p.length>1?`Point added. ${meaTxt(meaSum(p))}.`:'The line starts here.')}
function meaTap(e){const p=MEA.pts,n=p.length;if(!MEA.ring){meaAdd({lat:e.lngLat.lat,lon:e.lngLat.lng});if(p.length===n)return}aimTo(e.lngLat);meaDraw()}
function meaGo(){if(!MEA.ring){meaAdd(meaMid());return}const m=meaSpot();if(m){meaKeep(m,MEA.yd);return}MEA.at=meaMid();meaDraw();mkSay(`${MEA.yd} yard ring set.`)}
function meaClick(e){const b=e.target.closest('button');if(!b||!MEA)return;const k=b.dataset.tb;
  if(k==='done'){barHide();$('menubtn').focus()}else if(k==='line'||k==='ring'){MEA.ring=k==='ring';meaShow()}else if(k==='undo'){MEA.pts.pop();meaDraw()}else if(k==='add')meaGo();
  else{MEA.yd=b.dataset.size?+b.dataset.size:Math.min(1000,Math.max(25,MEA.yd+ +b.dataset.yd));meaShow();mkSay(`${MEA.yd} yards`)}}
$('mapwrap').addEventListener('keydown',e=>{if(BAR==='measure'&&e.key==='Enter'&&map&&e.target===map.getCanvas()){e.preventDefault();meaGo()}});
$('measure').addEventListener('click',meaOpen);

// ---- a ring kept on a spot: stored with it (markEdit), so it moves and goes with it ----
async function meaKeep(m,yd){if(MKBUSY)return;MKBUSY=true;let n=null,err=null;try{n=await markEdit(m,{ring:yd})}catch(e){err=e||mkErr('idb')}finally{MKBUSY=false}
  if(BAR)barHide();if(err){saidBar({k:m.kind,h:`${m.label} has no new ring`,s:notChanged(m,err),bad:true});return}
  markSelect(n);saidBar({k:n.kind,h:yd?`${yd} yd ring on ${n.label}`:`No ring on ${n.label}`,s:n.kept===false?'':'Kept on this phone',undo:()=>meaKeep(n,m.ring)})}
const ringHtml='<h4 class="rgh" id="rgh"></h4><div class="seg rg" id="rgs" role="group" aria-labelledby="rgh">'+[0,...MEA_SIZES].map(y=>`<button type="button" class="btn" data-ring="${y}">${y?y+(y===300?' yd':''):'Off'}</button>`).join('')+'</div><p class="fine" id="rgn" role="status"></p>';
function ringSync(m){$('rgh').textContent='Distance ring'+(m.ring&&!MEA_SIZES.includes(m.ring)?`: ${m.ring} yd`:'');$('rgn').textContent=m.ring===100?MEA_RULE:'';for(const b of $('rgs').querySelectorAll('[data-ring]'))b.setAttribute('aria-pressed',String(+b.dataset.ring===(m.ring||0)))}
// The write can take seconds: its answer goes to the sheet only if that still shows this spot; a failed one is always said.
$('panel').addEventListener('click',async e=>{const b=e.target.closest('[data-ring]'),m=markBy(MKSEL),here=()=>MKSEL===m.id&&!$('spot').hidden&&$('rgn');if(!b||!m||MKBUSY)return;MKBUSY=true;
  try{const n=await markEdit(m,{ring:+b.dataset.ring||null});if(here())ringSync(n)}catch(x){const t=notChanged(m,x);if(here())$('rgn').textContent=t;else if($('spot').hidden&&!dlg)saidBar({k:m.kind,h:`${m.label} has no new ring`,s:t,bad:true});else mkSay(t)}finally{MKBUSY=false}});

// ---- drawing: every kept ring, and what is being measured; again on every map move ----
function meaDraw(){if(!map)return;if(MEA)meaWords();const rings=MARKS.filter(m=>m.ring).map(m=>[m,m.ring]);
  if(!MEA&&!rings.length&&!MSV)return;if(!MSV||MSV.map!==map){const w=document.createElement('div');w.innerHTML='<svg class="msv" aria-hidden="true"></svg>';MSV={map,el:w.firstElementChild,h:''};map.getCanvas().after(MSV.el)}
  if(MEA&&MEA.ring)rings.push([MEA.at||meaSpot()||meaMid(),MEA.yd]);
  const B=map.getContainer(),xy=p=>{const q=map.project([p.lon,p.lat]);return [+q.x.toFixed(1),+q.y.toFixed(1)]};let h='';
  for(const [p,yd] of rings){const [x,y]=xy(p),r=+(yd/YD/(40075016.7*Math.cos(p.lat*Math.PI/180)/(512*2**map.getZoom()))).toFixed(1),c=(k,q)=>`<circle class="${k}" cx="${x}" cy="${y}" r="${q}"/>`;
    if(r>=6&&x+r>0&&y+r>0&&x-r<B.clientWidth&&y-r<B.clientHeight)h+=c('k',r)+c('g',r)+c('h',r/2)}
  if(MEA&&!MEA.ring&&MEA.pts.length){const a=MEA.pts.map(xy),d='M'+[...a,xy(meaMid())].join('L');h+=`<path class="k" d="${d}"/><path class="g" d="${d}"/>`+a.map(([x,y])=>`<circle class="d" cx="${x}" cy="${y}" r="7"/>`).join('')}
  if(h!==MSV.h){MSV.h=h;MSV.el.innerHTML=h}}
