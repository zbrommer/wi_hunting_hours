const fs=require('fs'),l=process.stdout.write.bind(process.stdout),t0=performance.now();let last=t0;
process.stdout.write=(...a)=>{last=performance.now();return l(...a)};
process.on('exit',()=>{try{const u=process.cpuUsage();fs.appendFileSync(process.env.LAB_OUT,JSON.stringify([process.env.LAB_NAME,Math.round(last-t0),Math.round(performance.now()-last),Math.round((u.user+u.system)/1e3)])+'\n')}catch(e){}});
