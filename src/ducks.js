// Which waterfowl seasons are open at a spot on a day (HP9), and whether spring turkey is: the hours page's panel and the land map's card (HP9b) both paste this
// in (build.py), with src/season-zones.js, so the two can't disagree. It reads the page's SEASONS, EST and the spot (region, zone, place, first, spotPt,
// spotExact, spotKm), tealAs(iso) (early teal that day) and keptOld() (what an old kept copy of the page says, or '').
// Whether spring turkey is open that day: "yes" by the table; in a year it has no spring dates for, "maybe" around when the season always is (the third
// Wednesday of April and six weeks, youth hunt before), because the deer hours a turkey hunter would see instead run 20 min too long.
const spring=iso=>{const y=iso.slice(0,4),md=iso.slice(5),S=SEASONS.filter(r=>r.mode==='turkey'&&r.open.slice(0,4)===y);
  return S.length?S.some(r=>r.open<=iso&&iso<=r.close)?'yes':'':md>='04-10'&&md<='06-10'?'maybe':''};
// Waterfowl at the spot on a day (HP9): shut = surely nothing open, with why and what is next; only = the one season open; doubt = what the hunter has
// to check; tag = its word in the next days. "Not open" hides hours, so it needs all of it: no season in any zone the spot may be in, a day in the stretch for which the table was checked
// against the DNR's whole list (WF, data/waterfowl-list.json, with the seasons the table leaves out), DNR times, no old kept copy. Else the times stay.
const WF=__WATERFOWL__,fowl=r=>r.kind==='bird'&&r.mode!=='turkey',NODATES='We don’t have every duck and goose date for this day. Check the DNR’s season dates.';
function ducks(iso){
  const old=!!keptOld(),key=[region,zone,place,first,spotPt,spotExact,spotKm,old].join('|'),was=[hid,spent];
  if(ducks.k!==key){ducks.k=key;ducks.m={}}if(ducks.m[iso])return ducks.m[iso];
  try{const all=hereRows(iso,fowl),L=all.filter(r=>r.status==='published'&&r.open<=iso&&iso<=r.close),any=!!L.length,s=spotFor(),Z=s?[...zonesAt('goose',s)]:['N','S','M'],zoned=Z.length===1,
      list=iso>=WF.from&&iso<=WF.to,own=first||old||EST.has(iso.slice(0,4))||tealAs(iso),late=all.some(r=>r.status!=='published'&&r.open<=iso&&iso<=r.close),also=WF.also.find(r=>r.open<=iso&&iso<=r.close),
      // Nothing open in any zone the spot may be in is as sure as nothing open in its own.
      sure=!own&&list&&!late&&(zoned||!any),low=x=>x[0].toLowerCase()+x.slice(1),
      names=[...new Set(L.map(r=>r.zone==='duck:O'?'Open Water ducks':r.season.replace(/ \((.+)\)$/,' $1')))],open=zoned?any||also:Z.every(z=>L.some(r=>r.zone==='goose:'+z)),hawk=sure&&!any&&also,
      // What opens next, the falconers' days too. Where the zone isn't sure, its name says for which one.
      n=all.find(r=>r.open>iso),f=WF.also.find(r=>r.open>iso),nx=f&&(!n||f.open<n.open)?f:n,side=nx&&nx!==f&&nx.zone&&!nx.yours?` (${{...ZWORD,O:'Open Water'}[nx.zone.split(':')[1]]} zone)`:'';
    // own: the notice of an estimated, a teal or an old-copy day says it already, and the first visit's example is nobody's spot.
    const doubt=own||open||sure?'':any?s?'A duck or goose zone line runs close by. Check that your season is open on your side.':/^Around /.test(place)?'Zoom in on the map or pick a town, so we can tell your duck and goose zones.':'We can’t tell your duck and goose zones. Pick a town or spot, or check that your season is open.'
      :late?'The DNR hasn’t published these season dates yet. Check that yours is open.':NODATES;
    return ducks.m[iso]={shut:sure&&!any&&!also,only:!sure?'':names.length===1?names[0]+' only':hawk?also.say:'',hawk,doubt,tag:doubt?'check<span class="vh"> that your season is open</span>':hawk?also.tag:'',
      why:'No duck or goose season open at your spot'+(nx?`. Next: ${nx.name||low(nx.season)}${side}, ${nx!==f&&nx.status!=='published'?'expected ':''}${sname(nx.open).replace(/^\w+, /,'')}${nx.open<addDays(iso,180)?'':', '+nx.open.slice(0,4)}.`:', and no later dates in our list.')}}
  finally{[hid,spent]=was}}
