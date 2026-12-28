// A small DOM for running the hours page's own scripts in Node, without a browser (check_hp3_page in check.py): parses the HTML,
// simple selectors, events, a fake clock, storage, GPS and counter. No layout and no CSS: every element is 300 x 40.
// What one Node process does once (docs/checks.md, page_dom.js): reading a page's HTML (each page() gets its own copy of the elements), a script, a
// selector, a class list, an Intl formatter. Each is kept by its whole text, so a broken copy of the page is always read as itself, and nothing a case can change is shared.
const once=(max,make)=>{const M=new Map();return k=>{let v=M.get(k);if(v===undefined){if(M.size>=max)M.clear();M.set(k,v=make(k))}return v}};
const VOID=new Set('area base br col hr img input link meta source'.split(' '));
const dec=s=>s.replace(/&(amp|lt|gt|quot|nbsp|shy|#x27|#39);/g,(m,k)=>({amp:'&',lt:'<',gt:'>',quot:'"',nbsp:'\u00a0',shy:'\u00ad','#x27':"'",'#39':"'"})[k]);
class Ev{constructor(type,o={}){this.type=type;Object.assign(this,o)}preventDefault(){this.defaultPrevented=true}stopPropagation(){this.stop=true}}
class Node_{constructor(doc){this.doc=doc;this.parentNode=null;this.childNodes=[]}}
class Text_ extends Node_{constructor(d,v){super(d);this.data=v}get textContent(){return this.data}set textContent(v){this.data=v}}
class El extends Node_{
 constructor(doc,tag){super(doc);this.tagName=tag.toUpperCase();this.attrs={};this.L={};this.scrollTop=0;this._st=this._cl=this._ds=this._val=undefined}
 // Made when first asked for: most elements never are.
 get style(){return this._st??={removeProperty(k){delete this[k]},setProperty(k,v){this[k]=v}}}
 get classList(){const e=this;return this._cl??={has:c=>e.cl().includes(c),contains:c=>e.cl().includes(c),add:(...c)=>{for(const x of c)if(!e.cl().includes(x))e.className=[...e.cl(),x].join(' ')},remove:(...c)=>{e.className=e.cl().filter(x=>!c.includes(x)).join(' ')},toggle:(c,f)=>{const h=e.cl().includes(c),w=f===undefined?!h:!!f;w?e.classList.add(c):e.classList.remove(c);return w}}}
 get dataset(){const e=this;return this._ds??=new Proxy({},{get:(_,k)=>e.attrs['data-'+String(k).replace(/[A-Z]/g,m=>'-'+m.toLowerCase())],set:(_,k,v)=>{e.attrs['data-'+k]=String(v);return true}})}
 cl(){return [...classes(this.attrs.class||'')]}
 get className(){return this.attrs.class||''}set className(v){this.attrs.class=v}get id(){return this.attrs.id||''}set id(v){this.attrs.id=String(v)}
 get children(){const o=[];for(const n of this.childNodes)if(n instanceof El)o.push(n);return o}get firstChild(){return this.childNodes[0]||null}get lastChild(){return this.childNodes.at(-1)||null}
 get firstElementChild(){return this.children[0]||null}get lastElementChild(){return this.children.at(-1)||null}get rows(){return this.children.filter(c=>c.tagName==='TR')}
 getAttribute(k){return k in this.attrs?this.attrs[k]:null}setAttribute(k,v){this.attrs[k]=String(v)}removeAttribute(k){delete this.attrs[k]}hasAttribute(k){return k in this.attrs}toggleAttribute(k,f){f?this.attrs[k]='':delete this.attrs[k]}
 get textContent(){return this.childNodes.map(c=>c.textContent).join('')}set textContent(v){this.childNodes=[];if(v!=='')this.append(String(v))}
 get innerHTML(){return this.childNodes.map(ser).join('')}set innerHTML(v){this.childNodes=[];fill(this,String(v))}
 append(...xs){for(let x of xs){if(!(x instanceof Node_))x=new Text_(this.doc,String(x));x.remove?.();x.parentNode=this;this.childNodes.push(x)}}appendChild(x){this.append(x);return x}
 prepend(...xs){for(let x of xs.reverse()){if(!(x instanceof Node_))x=new Text_(this.doc,String(x));x.parentNode=this;this.childNodes.unshift(x)}}
 get nextElementSibling(){const s=this.parentNode?this.parentNode.children:[];return s[s.indexOf(this)+1]||null}
 after(x){x.remove();const p=this.parentNode;x.parentNode=p;p.childNodes.splice(p.childNodes.indexOf(this)+1,0,x)}
 remove(){if(this.parentNode){const p=this.parentNode;p.childNodes=p.childNodes.filter(c=>c!==this);this.parentNode=null}}
 insertAdjacentHTML(w,h){const t=new El(this.doc,'x');t.innerHTML=h;const p=this.parentNode,i=p.childNodes.indexOf(this);const k=t.childNodes;k.forEach(c=>c.parentNode=p);if(w==='beforebegin')p.childNodes.splice(i,0,...k);else throw w}
 contains(n){for(;n;n=n.parentNode)if(n===this)return true;return false}
 all(out=[]){for(const c of this.childNodes)if(c instanceof El){out.push(c);c.all(out)}return out}
 matches(s){for(const P of selector(s))if(m1(this,P))return true;return false}closest(s){for(let n=this;n instanceof El;n=n.parentNode)if(n.matches(s))return n;return null}
 querySelectorAll(s){return found(this,selector(s),[])}querySelector(s){for(const c of this.childNodes)if(c instanceof El){const f=c.matches(s)?c:c.querySelector(s);if(f)return f}return null}
 addEventListener(t,f){(this.L[t]??=[]).push(f)}removeEventListener(){}
 dispatchEvent(e){if(!e.target)e.target=this;for(const f of this.doc.C?.[e.type]||[])f(e);if(e.stop)return true;for(let n=this;n;n=n.parentNode){e.currentTarget=n;for(const f of n.L?.[e.type]||[])f.call(n,e);if(e.type==='close'||e.stop)break}return true}
 click(detail=0){if(this.disabled)return;this.dispatchEvent(new Ev('click',{clientX:0,clientY:0,detail}))}focus(){if(this.disabled)return;this.doc.activeElement=this;for(const f of this.L.focus||[])f.call(this,new Ev('focus'))}
 getBoundingClientRect(){return{left:0,top:0,right:100,bottom:20,width:0,height:20}}scrollIntoView(){this.doc.scrolled=this.id}setPointerCapture(){}
 showPicker(){}
 get offsetWidth(){return 300}get offsetHeight(){return 40}get offsetTop(){return 0}get clientWidth(){return 300}
 showModal(){if(this.open)throw new Error('already open');this.open=true;this.doc.back=this.doc.activeElement}close(){if(!this.open)return;this.open=false;const b=this.doc.back;if(b)this.doc.activeElement=b;this.dispatchEvent(new Ev('close'))}
}
for(const k of ['hidden','open','disabled'])Object.defineProperty(El.prototype,k,{get(){return k in this.attrs},set(v){v?this.attrs[k]='':delete this.attrs[k]}});
Object.defineProperty(El.prototype,'href',{get(){return this.attrs.href},set(v){this.attrs.href=v}});
Object.defineProperty(El.prototype,'content',{get(){return this.attrs.content},set(v){this.attrs.content=v}});
Object.defineProperty(El.prototype,'value',{get(){return this._val??this.attrs.value??''},set(v){this._val=String(v)}});
const ser=n=>n instanceof Text_?n.data.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'):`<${n.tagName.toLowerCase()}${Object.entries(n.attrs).map(([k,v])=>` ${k}="${String(v).replace(/"/g,'&quot;')}"`).join('')}>${VOID.has(n.tagName.toLowerCase())?'':n.childNodes.map(ser).join('')+`</${n.tagName.toLowerCase()}>`}`;
const classes=once(5000,s=>s.split(/\s+/).filter(Boolean));
// One step of a selector ("button.on[data-z]") as its tests; one that can't be read throws when an element gets that far.
const step=s=>{const re=/([a-zA-Z][\w-]*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)([$^*]?)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/y,T=[];let i=0;while(i<s.length){re.lastIndex=i;const m=re.exec(s);if(!m){T.push({bad:s});break}i=re.lastIndex;T.push({tag:m[1]&&m[1].toUpperCase(),id:m[2],cls:m[3],at:m[4],op:m[5],v:m[6]??m[7]??m[8]})}return T};
const selector=once(5000,s=>s.split(',').map(p=>p.trim().match(/(?:\[[^\]]*\]|[^\s])+/g).map(step)));
const found=(e,S,out)=>{const L=e.childNodes;for(let i=0;i<L.length;i++){const c=L[i];if(c instanceof El){for(let j=0;j<S.length;j++)if(m1(c,S[j])){out.push(c);break}if(c.childNodes.length)found(c,S,out)}}return out};
const simple=(e,T)=>{for(let i=0;i<T.length;i++){const t=T[i];if(t.bad)throw new Error('selector '+t.bad);
 if(t.tag&&e.tagName!==t.tag||t.id&&e.attrs.id!==t.id||t.cls&&!classes(e.attrs.class||'').includes(t.cls))return false;
 if(t.at){const v=t.v,a=e.attrs[t.at];if(a===undefined||v!==undefined&&!(t.op==='$'?a.endsWith(v):t.op==='^'?a.startsWith(v):t.op==='*'?a.includes(v):a===v))return false}}return true};
const m1=(e,P)=>{let i=P.length-1;if(!simple(e,P[i--]))return false;let n=e.parentNode;for(;i>=0;i--){while(n instanceof El&&!simple(n,P[i]))n=n.parentNode;if(!(n instanceof El))return false;n=n.parentNode}return true};
function parse(doc,h,root){let cur=root;const re=/<!--[\s\S]*?-->|<!doctype[^>]*>|<\/([\w-]+)\s*>|<([\w-]+)((?:\s+[^\s=>\/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|[^<]+|</gi;let m;
 while((m=re.exec(h))){if(m[0].startsWith('<!'))continue;
  if(m[1]){for(let n=cur;n&&n!==root;n=n.parentNode)if(n.tagName===m[1].toUpperCase()){cur=n.parentNode;break}continue}
  // A table row or cell without its end tag (/chart/) ends where the next one starts.
  if(m[2]&&/^t[rdh]$/i.test(m[2]))for(let n=cur;n&&n!==root&&!/^(TABLE|THEAD|TBODY)$/.test(n.tagName)&&(n.tagName!=='TR'||/^tr$/i.test(m[2]));n=n.parentNode)if(/^T[RDH]$/.test(n.tagName))cur=n.parentNode;
  if(m[2]){const e=new El(doc,m[2]);for(const a of m[3].matchAll(/([^\s=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|(\S+)))?/g))e.attrs[a[1]]=dec(a[2]??a[3]??a[4]??'');e.parentNode=cur;cur.childNodes.push(e);const t=m[2].toLowerCase();
   if(t==='script'||t==='style'){const j=h.indexOf('</'+m[2],re.lastIndex);e.append(h.slice(re.lastIndex,j));re.lastIndex=h.indexOf('>',j)+1;continue}
   if(!VOID.has(t)&&!m[4])cur=e;continue}
  const t=new Text_(doc,dec(m[0]));t.parentNode=cur;cur.childNodes.push(t)}}
// A page's elements, read once, and a copy of them for each page(): its own nodes and attributes, on its own document.
const read=once(24,html=>{const t=new El(null,'#root');parse(null,html,t);return t});
const copy=(n,doc)=>{if(n instanceof Text_)return new Text_(doc,n.data);const e=new El(doc,n.tagName);Object.assign(e.attrs,n.attrs);for(const c of n.childNodes){const k=copy(c,doc);k.parentNode=e;e.childNodes.push(k)}return e};
// The same for the text of an innerHTML: the page draws many lists again word for word. Only one that comes a second time is worth keeping.
const seen=once(5000,()=>({n:0})),made=once(500,h=>{const t=new El(null,'#set');parse(null,h,t);return t});
const fill=(e,h)=>{if(h.length<200||!seen(h).n++)return parse(e.doc,h,e);for(const c of made(h).childNodes){const k=copy(c,e.doc);k.parentNode=e;e.childNodes.push(k)}};
// Making an Intl formatter is slow, and one never changes: the page gets the same one for the same words. Only with a time zone given, so TZ can't matter.
const kept=once(500,k=>new Intl.DateTimeFormat(...JSON.parse(k))),fmtOf=(l,o)=>typeof l==='string'&&o&&typeof o.timeZone==='string'?kept(JSON.stringify([l,o])):new Intl.DateTimeFormat(l,o);
const Intl_=Object.create(Intl,{DateTimeFormat:{value:new Proxy(Intl.DateTimeFormat,{construct:(_,[l,o])=>fmtOf(l,o)})}});
const DAY_ONLY=/^(timeZone|weekday|year|month|day)$/,TIME_ONLY=/^(timeZone|hour|minute|second|hourCycle|hour12)$/,only=(o,re)=>o&&Object.keys(o).length>1&&Object.keys(o).every(k=>re.test(k)&&o[k]!==undefined);
// Date on a clock of our own (clock.t), with the formatters above.
const dateOn=clock=>class extends Date{constructor(...a){a.length?super(...a):super(clock.t)}static now(){return clock.t}
  toLocaleDateString(l,o){return isNaN(this)||!only(o,DAY_ONLY)?super.toLocaleDateString(l,o):fmtOf(l,o).format(this)}toLocaleTimeString(l,o){return isNaN(this)||!only(o,TIME_ONLY)||!o.hour?super.toLocaleTimeString(l,o):fmtOf(l,o).format(this)}};
// The names a script reads all the time. Found through with(W) each one is a slow search, so a script gets them as constants when it runs: set p.w.Date
// and the like before p.run(), never after (it throws). Everything else (history, setTimeout, URL...) is looked up in W each time, so a case may change it.
const FAST=['document','window','navigator','Date','Intl','Math','Promise','console','undefined','NaN','Infinity','isNaN','isFinite','parseInt','parseFloat','Object','Array','String','Number','Boolean','JSON','Map','Set','RegExp','Error','Symbol','encodeURIComponent','decodeURIComponent'];
// page scripts: `window.X` and globals share one object
const shared=once(40,c=>c.replace(/^var wiApp=/m,"W.wiApp=").replace(/^(\s*)var wiMoved=/m,"$1W.wiMoved="));
const script=once(40,c=>new Function('W','F',`with(W){const {${FAST.join()}}=F;{${c}}}`));
function page(html,{now,ls={},ua='Mozilla/5.0 (Windows NT 10.0) Chrome/140',search='',geo,native,notif='default',standalone=false,protocol='https:'}={}){
 const doc={activeElement:null,hidden:false,referrer:'',L:{}};const root=copy(read(html),doc);
 Object.assign(doc,{documentElement:root.querySelector('html'),head:root.querySelector('head'),body:root.querySelector('body'),getElementById:i=>map.get(i)||null,querySelector:s=>root.querySelector(s),querySelectorAll:s=>root.querySelectorAll(s),
  createElement:t=>{const e=new El(doc,t);if(t==='canvas')e.getContext=()=>({measureText:s=>({width:s.length*6})});return e},createTextNode:s=>new Text_(doc,s),C:{},addEventListener:(t,f,o)=>((o===true?doc.C:doc.L)[t]??=[]).push(f),fonts:{ready:Promise.resolve(),addEventListener(){}}});
 const map=new Map(root.all().filter(e=>e.id).map(e=>[e.id,e]));const store=new Map(Object.entries(ls)),mk=s=>({getItem:k=>s.has(k)?s.get(k):null,setItem:(k,v)=>s.set(k,String(v)),removeItem:k=>s.delete(k)});
 const clock={t:now},D2=dateOn(clock);
 const counts=[],timers=[];const w={};
 const nav={userAgent:ua,platform:/iPhone/.test(ua)?'iPhone':'Win32',maxTouchPoints:0,geolocation:geo,vibrate(){},standalone,serviceWorker:undefined,wakeLock:{request:async()=>({addEventListener(){},release:async()=>{}})}};delete nav.serviceWorker;
 const loc={protocol,search,hash:'',pathname:'/',origin:'https://wishootinghours.com',hostname:'wishootinghours.com',href:'https://wishootinghours.com/'+search};
 class Notification_{constructor(t){counts.push('N:'+t)}static permission=notif;static requestPermission=async()=>(Notification_.permission='granted')}
 Object.assign(w,{document:doc,navigator:nav,location:loc,history:{replaceState(){}},localStorage:mk(store),sessionStorage:mk(new Map()),Date:D2,setInterval:(f,ms)=>timers.push([f,ms]),setTimeout:(f,ms)=>{const x=setTimeout(f,Math.min(ms||0,20));x.unref?.();return x},clearTimeout,requestAnimationFrame:f=>{f(0);return 1},cancelAnimationFrame(){},
  matchMedia:q=>({matches:standalone&&/standalone/.test(q),addEventListener(){}}),addEventListener:(t,f)=>(doc.L['w'+t]??=[]).push(f),innerHeight:800,innerWidth:390,getComputedStyle:()=>({paddingRight:'16px',fontFamily:'x'}),scrollTo(){},performance:{now:()=>0},URL,URLSearchParams,console,Event:Ev,Intl:Intl_,Math,Promise,open:u=>{counts.push('OPEN:'+u);return {}},Capacitor:native,IntersectionObserver:class{constructor(f){w.io=f}observe(){}},ResizeObserver:class{observe(){}}});
 if(notif!==null)w.Notification=Notification_;w.window=w;w.self=w;w.wiGcQ=null;w.goatcounter={count:o=>counts.push(o.path)};
 const code=root.querySelectorAll('script').filter(s=>!/json/.test(s.attrs.type||'')).map(s=>s.textContent);
 let F;const fast=()=>{F={};for(const k of FAST){const v=F[k]=k in w?w[k]:globalThis[k];if(k in w)Object.defineProperty(w,k,{enumerable:true,get:()=>v,set(){throw new Error(`page_dom: set ${k} before the page's first run()`)}})}return F};
 const run=(c,extra="")=>script(`${shared(c)}\n${extra}`)(w,F||fast());
 return {w,doc,root,map,$:i=>map.get(i),clock,counts,store,timers,run,code,html:root}}
module.exports={page,El,Ev,dateOn,Intl:Intl_};
