// Towns whose hours come from another zone or area since they go by the town itself (build.py HOURS_AT_CENTRES), [name, area and zone before, now].
// A phone that has one saved by its name gets the new ones here, before anything on the page reads them, and so does a link made before. A spot from
// the phone's location, the map or typed numbers is never saved as a town's plain name ("Near <town>", numbers), and an area or zone picked by hand has none.
// The link comes first and apart: it needs no storage, which a browser may block. wiMoved = the town and the line that says so, for the page that made
// the change (#mvline): said once, and nothing is stored for it.
{const M=__MOVES__,to=(p,az)=>(M.find(m=>m[0]===p&&m[1]===az)||[])[2];
try{const q=new URLSearchParams(location.search),u=to(q.get('place'),q.get('area')+q.get('zone'));
  if(u){q.set('area',u[0]);q.set('zone',u[1]);history.replaceState(null,'',location.pathname+'?'+q+location.hash)}}catch(e){}
try{const L=localStorage,t=to(L.getItem('wiPlace'),(L.getItem('wiRegion')==='S'?'S':'N')+L.getItem('wiZone'));
  if(t){L.setItem('wiRegion',t[0]);L.setItem('wiZone',t[1]);const n=L.getItem('wiPlace');
    var wiMoved=[n,`Hours for ${n} changed by a few minutes: they now come from the town itself, not the middle of its ZIP code area.`]}}catch(e){}}
