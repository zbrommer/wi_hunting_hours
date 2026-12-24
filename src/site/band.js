// The day's light across the panel, 4 AM to 10 PM as on the hours page: h = [opening, closing] in minutes or null, now = the minute it is, or null on another day.
const plainAt=m=>`${(Math.floor(m/60)+11)%12+1}:${String(m%60).padStart(2,'0')} ${m<720?'AM':'PM'}`,bigAt=m=>plainAt(m).replace(/ (\w+)$/,'<i>$1</i>');
const band=(h,now)=>{$('bn').hidden=!h;if(!h)return;const at=m=>Math.max(0,Math.min(100,(m-240)/10.8)),[o,c]=h;
  $('win').style.left=at(o)+'%';$('win').style.width=at(c)-at(o)+'%';$('now').hidden=now===null;$('now').style.left=at(now||0)+'%';$('bar').setAttribute('aria-label',`Legal from ${plainAt(o)} to ${plainAt(c)}`)};
