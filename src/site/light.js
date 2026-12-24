// What is left of today's light, as an orange bar under the panel (e, with one <i>): only while it is legal to shoot, h = today's [opening, closing] and now in minutes.
const lightLeft=(e,h,now)=>{const on=!!h&&now>=h[0]&&now<h[1],n=on?h[1]-now:0,t=[Math.floor(n/60)&&Math.floor(n/60)+' hr',n%60&&n%60+' min'].filter(Boolean).join(' ');
  e.hidden=!on;if(on){e.setAttribute('aria-label',t+' of legal light left today');e.querySelector('i').style.width=(n/(h[1]-h[0])*100).toFixed(1)+'%'}};
