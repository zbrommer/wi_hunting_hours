// Towns whose hours come from another zone or area since they go by the town itself (build.py HOURS_AT_CENTRES), [name, area and zone before, now].
// A phone that has one saved by its name gets the new ones here, before anything on the page reads them, and so does a link made before. A spot from
// the phone's location, the map or typed numbers is never saved as a town's plain name ("Near <town>", numbers), and an area or zone picked by hand has none.
try{const M=__MOVES__,L=localStorage,q=new URLSearchParams(location.search),to=(p,az)=>(M.find(m=>m[0]===p&&m[1]===az)||[])[2],
    t=to(L.getItem('wiPlace'),(L.getItem('wiRegion')==='S'?'S':'N')+L.getItem('wiZone')),u=to(q.get('place'),q.get('area')+q.get('zone'));
  if(t){L.setItem('wiRegion',t[0]);L.setItem('wiZone',t[1]);sessionStorage.setItem('wiMoved',L.getItem('wiPlace'))}
  if(u){q.set('area',u[0]);q.set('zone',u[1]);history.replaceState(null,'',location.pathname+'?'+q+location.hash)}}catch(e){}
