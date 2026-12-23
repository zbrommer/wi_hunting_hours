// ---- SPD2: does this connection give parts of files? Checked while the map already draws ----
// The map reads parts of big files (range reads). Some hosts and proxies answer with the whole file, or refuse. start() used to wait for one such read before it made the map (0.7 s
// on a slow line, for a county nobody looked at). Now the map opens as if parts work, and the check runs beside its first tiles, on a file those tiles need anyway (pieceFile; its
// start is read once and shared). A part that is coming, here or for any tile (PIECED, rangeRead), ends it, however slow the line is. No answer is no proof by itself: a lost signal looks the same, and in the
// iPhone app a refusal does too. So only when the site answers a plain request and then a part of another file fails as well (one bad file is lost.js's), the map goes on without
// parts (noPieces): the saved counties, or the county in view downloaded whole, as before SPD2. Until then lost.js says what is missing, and the check is made again.
const PIECE={ms:8e3,gap:[3e3,1e4,3e4,6e4]};let NOPIECE=false,PIECEG=0;
// A file whose start the opening view reads. A saved county's land file is not asked for because of the view: nothing says which county is saved.
function pieceFile(v,not){const l=lowOf(MAN),on=MAN.counties.filter(hasData),n=v&&countyAt(v[1],v[0]),c=v?on.find(x=>x.name===n):on[0],f=c&&!PACKS.has(c.overlays)?c.overlays:'',lo=l?l.overlays:'';
  return [v&&v[2]<(l?l.max+1:0)?lo:f,lo,...on.slice(0,2).map(x=>x.overlays)].find(x=>x&&x!==not)||not}
const askPiece=f=>{const pm=remote(f),p=pm.getHeader();p.catch(e=>reopen(f,pm,e));return within(p,PIECE.ms).then(()=>PIECED=true,()=>PIECED)};
const askPlain=async()=>{const ac=new AbortController();try{return (await within(fetch(DATA+'manifest.json',{cache:'no-store',signal:ac.signal}),PIECE.ms)).ok}catch(e){return false}finally{ac.abort()}};
async function pieceCheck(v){const g=++PIECEG,over=()=>PIECED||g!==PIECEG;PIECED=false;
  for(let i=0;!over();i++){
    if(onLine()&&!document.hidden){const f=pieceFile(v);if(await askPiece(f)||over())return;
      if(await askPlain()&&!over()){if(await askPiece(pieceFile(v,f))||over())return;return noPieces()}}
    await new Promise(r=>limit(r,PIECE.gap[Math.min(i,PIECE.gap.length-1)]))}}
async function noPieces(){if(!map)return;const st=styleOn();RANGE=false;NOPIECE=true;REMOTE.clear();console.warn('Land map: this connection gives no parts of files; whole counties instead');
  LOST.clear();lostDraw();retile();if(st){if(!styleOn()){DEMGEN++;APEND=0;topoMark(false);demNote(pickNote()||DEM_FAIL.norange,'fail')}demRestyle()}drawStyles();return wholeCounty()}
// What there is without parts: the saved counties, else the county in the middle of the map, downloaded whole. Try again comes back here (start()): there is a map already.
async function wholeCounty(){$('retry').hidden=true;while(SAVING)await new Promise(r=>limit(r,300));
  const on=MAN.counties.filter(hasData),names=on.filter(c=>PACKS.has(c.base)&&!SLOWC.has(c.fips)).map(c=>c.name);
  if(names.length){const t=$('mstat').textContent,dem=!!DEMSAID&&t===DEMSAID;OFFLEAD=savedMsg(names,true);OFFCN=null;say(t?OFFLEAD+' '+t:OFFLEAD);offNote();if(dem){DEMSAID=$('mstat').textContent;DEMSB=OFFLEAD}drawSave();return}
  if(SLOWALL||SLOWC.size){say(slowMsg(on.filter(c=>SLOWC.has(c.fips)).map(c=>c.name)));return}
  const m=map.getCenter(),n=countyAt(m.lat,m.lng);SAVING=true;DEMLATE=DEMNK==='fail';let ok=false;   // a style's own note comes after the download's last line
  try{ok=await saveCounty(on.find(c=>c.name===n)||on[0],true)}finally{SAVING=false;$('retry').hidden=ok}}
// ---- the end of the check ----
