{
// The long parts are open in the HTML, so every word is there without script. This folds them, and opens them again for paper.
const parts=[...document.querySelectorAll('main details')];let shut=[];
for(const d of parts)d.open=false;
addEventListener('beforeprint',()=>{shut=shut.concat(parts.filter(d=>!d.open));for(const d of parts)d.open=true});
addEventListener('afterprint',()=>{for(const d of shut)d.open=false;shut=[]});
}
