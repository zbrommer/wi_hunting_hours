// HP9b: whether a waterfowl season, or spring turkey, is open at the tapped spot, by the hours page's own rule: src/ducks.js and src/season-zones.js, pasted into both pages, with the
// waterfowl rows and the goose zones' lines only (build.py). It is worked out on the phone, kept in memory for the spot that shows, and in no request, count or log.
// In a function of its own, because it reads the hours page's names: region, zone and the spot, lon in degrees west.
const mapCounty=countyAt,ducksAt=(()=>{const SEASONS=__BIRDS__;let region='N',zone='A',spotPt=null,spotKm=.3,was='';const place='',first=false,spotExact=true,
  countyAt=(la,lo)=>mapCounty(la,-lo),coShapes=()=>({C:(mapCounty(45,-90),CO)}),tealAs=iso=>tealFor('bird',iso),keptOld=()=>keptSay(+$('spot').dataset.kept||0);
__ZONES_JS__
__DUCKS_JS__
// at = [lat, lng, how far off the spot may be in km]. A day the hours page has a notice of its own for (no DNR chart yet, early teal not confirmed, a copy kept over 30 days) says it here in doubt.
// turk: what a spring turkey hunter has to check instead of the duck and goose dates.
return Object.assign((iso,rg,zn,at)=>{if(was!==at.join()){was=at.join();for(const k in zmemo)if(/\d/.test(k))delete zmemo[k]}
  region=rg;zone=zn;spotPt=[at[0],-at[1]];spotKm=at[2];const d=ducks(iso);
  const sp=spring(iso),old=keptOld();return {...d,sp,doubt:d.doubt||old||(EST.has(iso.slice(0,4))||tealAs(iso)==='maybe'?NODATES:''),turk:old||(sp==='maybe'?`We don’t have the ${iso.slice(0,4)} spring turkey dates yet. Check that your season is open.`:'')}},{spring})})();
// The day at the spot: shut (and why), only, doubt, hawk (falconry only), sp (spring turkey: 'yes', 'maybe' or ''). If it can't be worked out the times stay, with that said.
function birdDay(iso,rg,zn,at){try{return ducksAt(iso,rg,zn,at)}catch(e){console.error('HP9b',e);return {shut:false,why:'',only:'',hawk:false,sp:ducksAt.spring(iso),turk:'',doubt:'We can’t tell your duck and goose zones. Check that your season is open.'}}}
