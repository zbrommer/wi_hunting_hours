// ---- MP1: the search box: a town, a county or coordinates (docs/land-map.md, Page: Search) ----
// Matched on the phone, against the town and county lists that are in the page. What is typed is never in a request, a count or a log, and never
// stored; there is no owner-name search of any kind. check.py check_mp1.
// A county and a town act as the county list did before (the hunter chose another place). A place opened by typed numbers can be somebody's own
// spot, so it is as quiet as "Land map here" from the hours page: its label squares are held before the map moves, no owner is looked up
// by itself, its county is never counted and the view is not kept (FINDAT, viewSave).
const FIND_MAX=6,TYPED='typed numbers';
// The same spelling rules as the hours page's town search, with the USPS short names (PLACES' 6th field).
const findNorm=s=>s.toLowerCase().replace(/\bst\.?\s+/g,'saint ').replace(/\bmt\.?\s+/g,'mount ').replace(/[^a-z]/g,'');
let FINDON=null,FINDNP=null,FINDL=[],FINDI=-1,FINDAT=null;
// The counties with land data (start()); null before that, or with no map data: nothing is refused then.
function findHave(have){FINDON=new Set(have.map(c=>c.name));if($('findq').value)findDraw()}
const findNo=n=>!!FINDON&&!FINDON.has(n);
// What a text can mean: [{k: 'county' | 'town' | 'at', t: its name, s: the small words, no: can't be chosen, n / i / lat, lng}].
function findHits(raw){const v=raw.trim(),m=/^(-?\d{2}(?:\.\d+)?)\s*[, ]\s*(-?\d{2}(?:\.\d+)?)$/.exec(v);
  if(m){let a=Math.abs(+m[1]),b=Math.abs(+m[2]);if(a>b)[a,b]=[b,a];const ok=linkIn(a,-b);
    return [{k:'at',t:`${a}, -${b}`,s:ok?'near '+PLACES[nearest(a,b)][0]:inLake(a,-b)?'off the edge of our land map':atEdge(a,-b)?'at the state line':'outside Wisconsin',no:!ok,lat:a,lng:-b}]}
  const q=findNorm(v.replace(/\s+(county|co\.?)$/i,''));if(q.length<2)return [];
  if(!FINDNP)FINDNP=PLACES.map(p=>[p[0],...(p[5]||'').split('|').filter(Boolean)].map(findNorm));
  const only=/\s(county|co\.?)$/i.test(v),rank=n=>n.some(x=>x.startsWith(q))?0:n.some(x=>x.includes(q))?1:2,by=(a,b)=>a.r-b.r||a.t.localeCompare(b.t);
  const cs=COUNTIES.c.map(([n])=>({k:'county',t:n+' County',s:findNo(n)?'no land data yet':'county',no:findNo(n),n,r:rank([findNorm(n)])})),
    ts=only?[]:PLACES.map((p,i)=>{const c=townAt(p)[1],no=findNo(c);return {k:'town',t:p[0],s:c+' County'+(no?', no land data yet':''),no,i,r:rank(FINDNP[i])}});
  return cs.filter(x=>!x.r).sort(by).slice(0,3).concat(ts.filter(x=>x.r<2).sort(by),cs.filter(x=>x.r===1).sort(by)).slice(0,FIND_MAX)}
const findOpen=on=>{$('findbox').hidden=!on;$('findq').setAttribute('aria-expanded',on)};
function findSel(i){FINDI=i;[...$('findlist').children].forEach((e,j)=>e.setAttribute('aria-selected',String(j===i)));if(i>=0)$('findq').setAttribute('aria-activedescendant','find'+i);else $('findq').removeAttribute('aria-activedescendant')}
function findDraw(){const v=$('findq').value;$('findx').hidden=!v;FINDL=findHits(v);
  $('findlist').innerHTML=FINDL.map((h,i)=>`<li role="option" id="find${i}" data-f="${i}" aria-selected="false"${h.no?' aria-disabled="true"':''}>${esc(h.t)}<small>${esc(h.s)}</small></li>`).join('');findSel(-1);
  $('findno').textContent=FINDL.length||findNorm(v).length<2&&!/\d/.test(v)?'':/\d/.test(v)?'Type both numbers, like 44.51234, -90.12345.':'No town or county by that name. Try a nearby town.';findOpen(FINDL.length>0||!!$('findno').textContent)}
function findClear(){$('findq').value='';findDraw()}
function findGo(h){if(!h||h.no)return;if(!map){$('findno').textContent='The map isn’t open yet.';findOpen(true);return}
  findClear();if(BAR)barHide();if(checking)setChecking(false);folEnd(true);map.getCanvas().focus({preventScroll:true});
  if(h.k==='at'){FINDAT={lat:h.lat,lng:h.lng};gpsHold(h.lng,h.lat,HOLD_M);markGo(h.lat,h.lng,2,true);show(h.lat,h.lng,TYPED);return}
  if(!$('spot').hidden)clearSpot();viewAway();countyAt(0,0);
  if(h.k==='county'){countEv('map-picker','Map county picker');const c=CO.find(x=>x[0]===h.n);if(c)map.fitBounds([[c[2][0],c[2][2]],[c[2][1],c[2][3]]],{padding:10})}
  // A town counts nothing: its county is taken as seen before the flight (as markGo does), and no moveend of the flight itself (town) is counted, also one cut short.
  else{const p=townAt(PLACES[h.i]),n=countyAt(p[2],-p[3]),c=n&&MAN&&MAN.counties.find(x=>x.name===n);if(c)CSEEN.add(c.fips);map.flyTo({center:[-p[3],p[2]],zoom:12},{town:true})}
  mkSay(`The map shows ${h.t}`)}
$('findq').addEventListener('input',findDraw);$('findq').addEventListener('focus',()=>{if($('findq').value)findDraw()});
$('findq').addEventListener('keydown',e=>{const n=FINDL.length;
  if((e.key==='ArrowDown'||e.key==='ArrowUp')&&n){e.preventDefault();findSel(FINDI<0?(e.key==='ArrowDown'?0:n-1):(FINDI+(e.key==='ArrowDown'?1:n-1))%n)}
  else if(e.key==='Enter'&&!e.isComposing){e.preventDefault();findGo(FINDL[FINDI<0?0:FINDI])}
  else if(e.key==='Escape'&&($('findq').value||!$('findbox').hidden)){e.preventDefault();findClear()}});
$('findlist').addEventListener('mousedown',e=>e.preventDefault());
$('findlist').addEventListener('click',e=>{const l=e.target.closest('[data-f]');if(l)findGo(FINDL[+l.dataset.f])});
$('findx').addEventListener('click',()=>{findClear();$('findq').focus()});
$('toprow').addEventListener('focusout',e=>{if(!$('toprow').contains(e.relatedTarget))findOpen(false)});
