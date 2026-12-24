// ---- FT7: a backup file of the saved spots (docs/land-map.md, Page: Backup file) ----
// Save a backup writes every spot to one GPX 1.1 file on the phone; Open a backup reads one back, ours or another map's.
// Nothing here is fetched, sent, counted or logged with a spot in it, and nothing opened moves the map or looks up an owner.
// The file is untrusted: bkRead takes text out of it and nothing else (no HTML or XML parser of the browser's sees it, no
// entity but the five of XML, no address in it is used), and every spot goes through markRec and is drawn as any other.
// Opening only ever adds: s.add never writes over a spot, and Undo deletes only what that opening added. check.py check_ft7.
// Walks (a later card) go in the same file as <trk>: bkGpx writes them after the spots, bkRead now only notes there are some.
const BK_NS='https://wishootinghours.com/gpx/1',BK_BYTES=1e7,BK_WPT=5000,BK_DEEP=64,BK_TEXT=1000;
// What other maps show and we read back when our own field is gone (Garmin's symbol names).
const BK_SYM={stand:'Tree Stand',truck:'Truck',camera:'Trail Camera',camp:'Campground',other:'Flag, Blue'};
const bkClean=v=>String(v).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]|\p{Cs}/gu,'\ufffd');
const bkXml=v=>bkClean(v).replace(/[&<>"']/g,c=>`&#${c.charCodeAt(0)};`);
const bkTime=t=>{const d=new Date(t);return t>0&&d.getFullYear()<1e4?d.toISOString():''};
function bkGpx(spots){return `<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="WI Shooting Hours" xmlns="http://www.topografix.com/GPX/1/1" xmlns:wi="${BK_NS}">\n<metadata><time>${bkTime(Date.now())}</time></metadata>\n`+
  spots.map(m=>{const t=bkTime(m.t);return `<wpt lat="${m.lat.toFixed(5)}" lon="${m.lon.toFixed(5)}">${t?`<time>${t}</time>`:''}<name>${bkXml(m.label)}</name><sym>${BK_SYM[m.kind]}</sym><type>${MKK[m.kind]}</type><extensions><wi:spot kind="${m.kind}" gps="${m.gps}"${m.acc===null?'':` acc="${m.acc}"`}${m.ring?` ring="${m.ring}"`:''}/></extensions></wpt>\n`}).join('')+'</gpx>\n'}

// ---- reading: the file's text -> {w: waypoints as plain strings, over: how many past BK_WPT, more: it has tracks or routes, cut: no end}, or null (not GPX) ----
const bkDec=t=>t.replace(/&(?:#(\d{1,7})|#x([0-9a-f]{1,6})|(lt|gt|amp|quot|apos));/gi,(_,d,h,n)=>{if(n)return {lt:'<',gt:'>',amp:'&',quot:'"',apos:"'"}[n.toLowerCase()];const c=d?+d:parseInt(h,16);return c>0&&c<=0x10ffff?String.fromCodePoint(c):''});
const bkAttrs=t=>{const o=Object.create(null);for(const m of t.matchAll(/([^\s=\/"']{1,60})\s*=\s*(?:"([^"]*)"|'([^']*)')/g))o[m[1]]=bkDec(m[2]===undefined?m[3]:m[2]);return o};
function bkText(buf){const b=new Uint8Array(buf),d=(e,x)=>new TextDecoder(e).decode(x);if(b[0]===255&&b[1]===254)return d('utf-16le',b);if(b[0]===254&&b[1]===255)return d('utf-16be',b);
  const m=/^[^>]{0,200}?encoding\s*=\s*["']([\w.:-]{1,40})["']/.exec(d('utf-8',b.subarray(0,300)));try{return d(m&&!/^utf-?16/i.test(m[1])?m[1]:'utf-8',b)}catch(e){return d('utf-8',b)}}
function bkRead(s){const out={w:[],over:0,more:false,cut:false},st=[],tag=/<(\/?)([^\s\/>"'<=]{1,80})((?:[^"'<>]|"[^"<]*"|'[^'<]*'){0,8000})>/y;let i=0,w=null,at=0,f='',ours='';
  const add=t=>{if(w&&f&&w[f].length<BK_TEXT)w[f]+=t.slice(0,BK_TEXT)},end=()=>{if(out.w.length<BK_WPT)out.w.push(w);else out.over++;w=null;f=''};
  for(;;){const a=s.indexOf('<',i);if(a<0)break;if(a>i)add(bkDec(s.slice(i,Math.min(a,i+BK_TEXT))));
    const skip=(x,n)=>{const e=s.indexOf(x,a+n);i=e<0?s.length:e+x.length;return e};
    if(s.startsWith('<!--',a)){skip('-->',4);continue}
    if(s.startsWith('<![CDATA[',a)){const e=skip(']]>',9);if(e>=0)add(s.slice(a+9,Math.min(e,a+9+BK_TEXT)));continue}
    if(s[a+1]==='?'){skip('?>',2);continue}
    // A DOCTYPE or an entity of its own: no hunting map writes one, so the file isn't opened.
    if(s[a+1]==='!')return null;
    tag.lastIndex=a;const m=tag.exec(s);if(!m){add('<');i=a+1;continue}i=tag.lastIndex;
    const q=m[2],c=q.indexOf(':'),l=q.slice(c+1),shut=m[1],lone=m[3].endsWith('/');
    if(shut){const n=st.lastIndexOf(q);f='';if(n<0)continue;st.length=n;if(w&&n<=at)end();if(!n)return out;continue}
    if(!st.length&&l!=='gpx'||st.length>=BK_DEEP)return null;
    const A=l==='wpt'||l==='spot'||m[3].includes('xmlns:')?bkAttrs(m[3]):{};for(const k in A)if(A[k]===BK_NS&&k.startsWith('xmlns:'))ours=k.slice(6);
    if(l==='trk'||l==='rte')out.more=true;
    if(l==='wpt'&&!w){w={lat:A.lat,lon:A.lon,name:'',sym:'',type:'',time:'',icon:'',our:null};at=st.length;if(lone)end()}
    else if(w){f=st.length===at+1&&['name','sym','type','time'].includes(l)||l==='icon'?l:'';if(l==='spot'&&ours&&q===ours+':spot')w.our=A}
    if(lone)f='';else st.push(q)}
  if(!st.length)return null;out.cut=true;return out}

// ---- a waypoint -> {r: the spot as stored, own: from a backup of ours, blank: it has no name, long: its name was cut}, or null (skipped) ----
// The kind: ours, else what its icon or symbol, then its name, says. gps: a spot of ours that was not marked from the phone says so; any other may have been.
const BK_WORDS=[['camera',/\b(trail ?cams?|cams?|cameras?)\b/i],['stand',/\b((tree ?)?stands?|blinds?)\b/i],['camp',/\b(camps?|camp ?(ground|site)s?|camping|tent|cabin)\b/i],['truck',/\b(truck|parking|parked|vehicle|car)\b/i]];
const bkKind=t=>(BK_WORDS.find(x=>x[1].test(t.replace(/[_-]/g,' ')))||[''])[0];
const bkNum=v=>/^\s*[+-]?(\d{1,3}(\.\d{0,20})?|\.\d{1,20})\s*$/.test(v||'')?+v:NaN,bkInt=v=>/^\d{1,5}$/.test(v||'')?+v:null;
const bkWhen=v=>{const t=/^\s*\d{4}-\d\d-\d\dT[\d:.]{5,16}(Z|[+-]\d\d:?\d\d)?\s*$/.test(v)?Date.parse(v.trim()):0;return t>0&&t<Date.now()+864e5?t:0};
function bkSpot(w){const o=w.our||{},k=ownKind(o.kind)?o.kind:bkKind([w.icon,w.sym,w.type].join(' '))||bkKind(w.name)||'other';
  const r=markRec({id:markId(),kind:k,label:w.name,lat:bkNum(w.lat),lon:bkNum(w.lon),t:bkWhen(w.time),gps:o.gps!=='false',acc:bkInt(o.acc),ring:bkInt(o.ring)});
  return r&&{r,own:!!w.our,blank:!markName(w.name),long:[...w.name.replace(/\s+/g,' ').trim()].length>MK_NAME}}
const bkSpotAt=m=>m.lat.toFixed(5)+','+m.lon.toFixed(5),bkKey=m=>bkSpotAt(m)+','+bkClean(m.label),BK_AUTO=new RegExp(`^(?:${Object.values(MKK).join('|')})(?: \\d+)?$`);

// ---- adding: all of it in one transaction, or none ----
// A spot is there already when one has the same place, name and kind. From another map's file, where the kind is our guess and
// the hunter may have changed it since: the same place and name, or with no name the same place and a name the page gave.
// Two of the file's own spots are the same only when their kinds are too, so a stand and a camera with one name both come back.
// It is compared with what the phone holds now, another tab's spots included, and with spots on the map it didn't keep.
// Read back before it is called added. A second try of marksTx finds the first one's spots by their ids.
async function bkAdd(list){const mine=new Set(list.map(x=>x.r.id));
  try{const v=await marksTx('readwrite',(s,out,t)=>{const go=(rows,ids)=>{try{const key=new Set(),loose=new Set(),has=m=>{key.add(bkKey(m)+m.kind);loose.add(bkKey(m));if(BK_AUTO.test(m.label))loose.add(bkSpotAt(m))};
        rows.map(r=>markSafe(r)).filter(m=>m&&!mine.has(m.id)).concat(MARKS.filter(m=>m.kept===false)).forEach(has);
        const v={add:[],dup:0,full:0};let room=MK_MAX-ids.filter(i=>!mine.has(i)).length;
        for(const {r,own,blank} of list){const k=bkKey(r)+r.kind,u=bkSpotAt(r)+r.kind;if(key.has(k)||!own&&loose.has(blank?bkSpotAt(r):bkKey(r))||blank&&key.has(u)){v.dup++;continue}if(room<=0){v.full++;continue}room--;key.add(k);if(blank)key.add(u);if(!ids.includes(r.id))s.add(r);v.add.push(r)}out.v=v}catch(e){out.e=e;t.abort()}};
      const k=s.getAllKeys(),g=s.getAll();g.onsuccess=()=>go(g.result,k.result);
      // A damaged row the phone can't hand over: the spots already read stand in for them.
      g.onerror=e=>{if(!k.result)return;e.preventDefault();e.stopPropagation();go(MARKS.filter(m=>m.kept!==false),k.result)}});
    const back=!v.add.length?[]:await marksTx('readonly',(s,out)=>{out.v=[];v.add.forEach((r,i)=>{const g=s.get(r.id);g.onsuccess=()=>{out.v[i]=g.result}})});
    if(v.add.some((r,i)=>JSON.stringify(markRec(back[i]))!==JSON.stringify(r)))throw mkErr('readback');return v}
  // A write that timed out may still land: what this opening made is deleted after it (e.clean: that worked).
  catch(x){const e=x||mkErr('idb');let clean=false;try{await marksTx('readwrite',s=>{for(const i of mine)s.delete(i)});clean=true}catch(y){}throw Object.assign(mkErr(e.name),{clean})}}

// ---- on screen, in the My spots panel ----
// BKNEW: the spots the last opening added, for Undo (the Remove button, there until another opening adds some). One of them changed since stays.
let BKNEW=null,BKBUSY=false;
const bkN=(n,a,b)=>n===1?'1 '+a:n.toLocaleString('en-US')+' '+b,bkSpots=n=>bkN(n,'spot','spots');
// The list above grows with what was added, so the words are brought back into view, then the Remove button under them.
function bkSay(t){const n=BKNEW?BKNEW.length:0;$('bknote').textContent=t;$('bkundo').hidden=!n;$('bkundo').textContent=n===1?'Remove the added spot':`Remove the ${n} added spots`;if(t)for(const i of n?['bknote','bkundo']:['bknote'])$(i).scrollIntoView({block:'nearest'})}
// marksList calls it with every list it draws.
function bkList(){$('bksave').hidden=!MARKS.length}
// The phone's share sheet for files (Save to Files is in it) on a phone or tablet, else a download. Chrome on Android refuses
// GPX there, so it downloads. The iPhone app can't download, so it never says it did.
// The spots are read from the phone first (another window may have saved some), so one that can't be read makes no backup.
async function bkSave(){if(BKBUSY)return;BKBUSY=true;let ok=false;try{ok=await marksLoad()}finally{BKBUSY=false}
  if(!ok){bkSay('Your spots couldn’t be read right now, so no backup was made. Try again.');return}
  const n=MARKS.length,D=new Date(),p=v=>String(v).padStart(2,'0'),nm=`wi-shooting-hours-spots-${D.getFullYear()}-${p(D.getMonth()+1)}-${p(D.getDate())}.gpx`,app=location.protocol==='capacitor:';if(!n)return;
  const made=`Backup file made: ${bkSpots(n)}.`,bad=MKBAD?` ${bkN(MKBAD,'spot on this phone couldn’t be read and isn’t in it.','spots on this phone couldn’t be read and aren’t in it.')}`:'';BKBUSY=true;bkSay('');
  try{const f=new File([bkGpx(MARKS)],nm,{type:'application/gpx+xml'}),touch=/iPhone|iPad|Android/.test(navigator.userAgent)||/Mac/.test(navigator.userAgent)&&navigator.maxTouchPoints>1;
    if((app||touch)&&navigator.canShare&&navigator.canShare({files:[f]}))try{await navigator.share({files:[f]});bkSay(made+bad);return}catch(e){if(e&&e.name==='AbortError'){bkSay('No backup was saved.');return}}
    if(app)throw mkErr('share');
    const a=document.createElement('a');a.href=URL.createObjectURL(f);a.download=nm;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),6e4);bkSay(`${made} Look for ${nm} in your downloads.${bad}`)}
  catch(e){console.warn('My spots: no backup:',e&&e.name);bkSay('The backup couldn’t be made. Try again.')}finally{BKBUSY=false}}
async function bkOpen(f){if(!f||BKBUSY)return;BKBUSY=true;bkSay('Opening the backup…');
  try{if(f.size>BK_BYTES){bkSay('That file is too big to open here (over 10 MB). Nothing was added.');return}
    let g=null;try{g=bkRead(bkText(await f.arrayBuffer()))}catch(e){console.warn('My spots: backup not read:',e&&e.name);bkSay('That file couldn’t be read. Nothing was added.');return}
    if(!g){bkSay('That file isn’t a backup or a GPX file. Nothing was added.');return}
    const all=g.w.map(bkSpot),l=all.filter(Boolean),bad=all.length-l.length,nx={};
    for(const x of l)if(x.blank){const k=x.r.kind,n=nx[k]||+(/ (\d+)$/.exec(autoName(k))||[0,1])[1];nx[k]=n+1;x.r.label=n>1?`${MKK[k]} ${n}`:MKK[k]}
    let v={add:[],dup:0,full:0};if(l.length)try{markPersist();v=await bkAdd(l)}catch(e){console.warn('My spots: backup not added:',e.name);marksLoad();bkSay(`The backup wasn’t added: ${markWhy(e)}. `+(e.clean?'Your spots are as they were.':'Open it again later. Spots already here aren’t added twice.'));return}
    const n=v.add.length,full=v.full+g.over,on=new Set(v.add.map(r=>r.id)),far=v.add.filter(r=>!inLand(r.lat,-r.lon)&&!countyAt(r.lat,r.lon)).length,cut=l.filter(x=>x.long&&on.has(x.r.id)).length;
    if(n){MKV++;v.add.forEach(markIn);BKNEW=v.add;marksDraw();marksList()}
    bkSay([n?bkSpots(n)+' added.':l.length||bad||g.over?'No spots added.':'There are no spots in that file.',v.dup&&bkN(v.dup,'was already here.','were already here.'),bad&&bkN(bad,'couldn’t be read and was skipped.','couldn’t be read and were skipped.'),
      full&&bkN(full,'didn’t fit','didn’t fit')+`: this phone keeps ${MK_MAX} spots at most.`,cut&&bkN(cut,'long name was','long names were')+` cut to ${MK_NAME} letters.`,far&&bkN(far,'is','are')+' off the edge of our land map, where this page has no hours.',
      g.more&&'Lines and tracks in the file weren’t added.',g.cut&&'The file is cut short, so some spots may be missing.'].filter(Boolean).join(' '))}
  finally{BKBUSY=false}}
async function bkUndo(){const a=BKNEW;if(!a||BKBUSY)return;BKBUSY=true;const cut=new Set();
  try{const kept=new Set(await marksTx('readwrite',(s,out)=>{out.v=[];for(const r of a){const g=s.get(r.id);g.onsuccess=()=>{if(g.result===undefined)return;if(JSON.stringify(markSafe(g.result))===JSON.stringify(r)){cut.add(r.id);s.delete(r.id)}else out.v.push(r.id)}}})),ids=a.map(r=>r.id).filter(i=>!kept.has(i));
    if((await marksTx('readonly',(s,out)=>{const g=s.getAllKeys();g.onsuccess=()=>{out.v=g.result}})).some(i=>ids.includes(i)))throw mkErr('readback');
    MKV++;BKNEW=null;MARKS=MARKS.filter(m=>!ids.includes(m.id));for(const i of ids)hoursKeep(i,null);if(ids.includes(MKSEL)){clearSpot();MKSEL=''}marksDraw();marksList();
    bkSay([cut.size&&bkSpots(cut.size)+' removed again.',kept.size&&bkN(kept.size,'that you changed since is still here.','that you changed since are still here.')].filter(Boolean).join(' ')||'Those spots were removed already.');$('bkopen').focus()}
  catch(e){console.warn('My spots: backup not undone:',e&&e.name);bkSay('The spots aren’t removed. Try again.')}finally{BKBUSY=false}}
$('bksave').addEventListener('click',bkSave);$('bkundo').addEventListener('click',bkUndo);$('bkopen').addEventListener('click',()=>$('bkfile').click());
$('bkfile').addEventListener('change',e=>{const i=e.currentTarget,f=i.files&&i.files[0];bkOpen(f);i.value=''});
