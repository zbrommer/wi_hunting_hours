// DNR managed land codes (R&D dnr-land-codes.md, from the DNR's data dictionary + its PUBLIC_ACCESS text).
// EASE_USE_CODE digits = hiking (passive use), fishing, hunting, trapping; 1 open, 2 closed. Hunting only when the code is one
// the DNR lists with a 3rd digit 1; anything else (missing, odd, new) never reads as open. easeLine: ['open'|'no'|'unk', line].
const EASE={'1111':['open','DNR lists this parcel open to hunting, fishing, trapping and hiking.'],
 '1112':['open','DNR lists this parcel open to hunting, fishing and hiking. No trapping.'],
 '1211':['open','DNR lists this parcel open to hunting, trapping and hiking. No fishing.'],
 '2111':['open','Easement open only for hunting, fishing and trapping. No hiking or other use.'],
 '2112':['open','Easement open only for hunting and fishing. No trapping, hiking or other use.'],
 '2211':['open','Easement open only for hunting and trapping. No other use.'],
 '2212':['open','Easement open for hunting only. No fishing, trapping or hiking.'],
 '1121':['no','No hunting here. DNR lists it open to hiking, fishing and trapping.'],
 '1122':['no','No hunting here. DNR lists it open to hiking and fishing only.'],
 '1222':['no','No hunting here. DNR lists it open to hiking only.'],
 '2122':['no','No hunting here. DNR lists it open to fishing only.']};
const EASE_UNK='Hunting rules unknown: check with the DNR before you hunt.';
function easeLine(c){const k=String(c==null?'':c).trim();if(Object.prototype.hasOwnProperty.call(EASE,k))return EASE[k];return /^[12]{2}2[12]$/.test(k)?['no','No hunting here. Check with the DNR for what is allowed.']:['unk',EASE_UNK]}
// ADMIN_CODE = the DNR program that manages the parcel (the funding-program code is not shown). ZZ, LF, IL,
// anything else: "Wisconsin DNR". TRANS_TYPE_CODE: 1 owned, 2 easement on private land, 5/7/9 leases.
const DNR_ADM={WM:'DNR Wildlife Management',FM:'DNR Fisheries Management',WR:'DNR Rivers and Resource Area',NA:'DNR State Natural Areas',
 NF:'DNR Northern Forest',SF:'DNR Southern Forests',PR:'DNR Parks'};
const DNR_TT={'1':'Owned by the DNR','2':'DNR easement on private land: stay on the easement.','5':'Leased by the DNR for public hunting','7':'Leased by the DNR','9':'Leased by the DNR'};
const PAL='<a href="https://dnr.wisconsin.gov/topic/fl/RealEstate/PAL" target="_blank" rel="noopener">DNR public access lands maps</a>';
// Closed / restricted areas: PUBLIC_ENTRY N, L, Y (anything else reads as restricted). The DNR's text is escaped; links only
// to DNR, statute and U.S. Fish and Wildlife Service hosts.
const ENTRY={N:'No public entry.',L:'Limited entry. Check the rules before you go in.',Y:'Restricted area: check the rules before you hunt.'};
const LINK_HOSTS=['dnr.wisconsin.gov','dnr.wi.gov','widnr.widen.net','docs.legis.wisconsin.gov','www.fws.gov'];
function dnrHref(u){try{const x=new URL(String(u||'').trim());return /^https?:$/.test(x.protocol)&&LINK_HOSTS.includes(x.hostname)?x.href:''}catch(e){return ''}}
const warnTxt=t=>`<span class="no">${t}</span>`;
// What a closed / restricted area means for hunting (QA MB2, QA Gate 3, mbC2b). The DNR's RESTRICTIONS / CLOSED text is cut
// into clauses (';' or a '.' after a digit or a 3+ letter word that isn't an abbreviation, ABBR, so "Mt. Hope", "Sat. in",
// "Brockway Twp. Sept 1" stay whole). 'no' ONLY when PUBLIC_ENTRY is N or some clause is a whole, unqualified ban from a
// closed list of shapes:
//   "no hunting", "closed to (all) hunting", "hunting (and/or trapping) (is/are) prohibited / forbidden / not (or never)
//   permitted / allowed" at the clause start (so "Bow hunting prohibited" isn't one), a clause that is only no entry / no
//   public access / closed to the public, a refuge, or a discharge ban naming firearms AND bows / crossbows (Havenwoods);
// with no qualifier in that clause (QUAL: without, except…, unless, near, within, permit…, allow…, but, only, beyond,
// distances; SCOPE "no hunting with / of / for / by / on"; or an exception to hunting / discharge in another clause, EXC)
// and no time limit (TIME: a date range, "Nov 1-30", "Oct and Nov", "through / until / after / before <date>", a clock time,
// weekdays, "season", "during" (not daylight / darkness / hours); the CLOSED field's own range counts for every clause, and
// a bare refuge clause takes a ban clause's range; all-year wording, ALLYR, and Jan 1 - Dec 31 don't limit; order /
// adoption dates, DATED, are cut first). A shape limited only in time = 'restricted' "at certain times", except inside a
// fixed window (below). Anything else about hunting, shooting, waterfowl or discharge = 'restricted' ("check the rules
// below", the rules text is always shown); an unrelated "no X" never makes a ban; anything else = 'other'. Never open.
// The DNR card under it then never says "open to hunting" (dnrCard's cz). check.py tests every distinct real DNR text.
const MONW=/(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)/.source,
  MON=MONW+/\.?\s*/.source,MD=MON+/\d{1,2}(?:st|nd|rd|th)?\b(?:,?\s*\d{4}\b)?/.source,
  DT='(?:'+MD+'|'+/\b\d{1,2}\/\d{1,2}(?:\/\d{2,4})?\b/.source+')',RNG=/\s*(?:-|–|—|\bto\b|\bthrough\b|\bthru\b|\buntil\b)\s*/.source,
  TIME=new RegExp(/\b/.source+DT+RNG+DT+'|'+/\b/.source+MON+/\d{1,2}\s*[-–—]\s*\d{1,2}\b/.source+'|'+/\b(?:until|through|thru|after|before)\s+/.source+DT
    +'|'+/\b/.source+MONW+/\.?\s*(?:-|–|—|\bto\b|\bthrough\b|\bthru\b|\band\b)\s*/.source+MONW+/\b/.source
    +'|'+/\b(?:after|before|until)\s+(?:\d{1,2}(?::\d{2})?\s*(?:a\.?\s*m\b|p\.?\s*m\b)|noon|midnight)/.source
    +'|'+/\b(?:mon|tues|wednes|thurs|fri|satur|sun)days?\b|\bseasons?\b|\bduring\b(?!\s+(?:the\s+)?(?:daylight|darkness|night(?:time)?|day(?:time)?|hours)\b)/.source,'i'),
  DATED=new RegExp(/\b(?:since|dated|established|est\.?|adopted|effective|ord(?:er|\.)?)\s+(?:on\s+)?/.source+DT+/(?![\d\/])(?!(?:,?\s*\d{4})?\s*(?:[-–—]|(?:to|through|thru|until)\b))/.source,'gi'),
  ALLYR=/\b(?:jan(?:uary)?\.?\s*1(?:st)?\s*(?:-|–|—|to|through|thru)\s*dec(?:ember)?\.?\s*31(?:st)?|1\/1\s*(?:-|–|—|to|through|thru)\s*12\/31|all[-\s]+(?:year|(?:hunting\s+)?seasons)|year[-\s]round|any\s+(?:time|(?:hunting\s+)?season)|at\s+all\s+times|(?:during|throughout)\s+the\s+(?:entire\s+|whole\s+)?year)\b/i,
  SH_NO=/\bno\s+hunting\b|\bclosed\s+to\s+(?:all\s+)?hunting\b/i,
  SH_PRO=/(?:^|[:(]\s*|\ball\s+)hunting(?:\s*(?:\/|and|or)\s*trapping)?(?:\s+(?:is|are))?\s*:?\s*(?:prohibited|forbidden)\b/i,
  // A no-entry clause is one only when nothing but dates, all-year words and "refuge" is left around it, so "No access by
  // motor vehicle" or "No public access to the dam structure" aren't.
  ENTRY_ONLY=/^(?:no (?:public )?(?:entry|access)|closed to (?:the )?public(?: (?:access|entry)(?:\/(?:access|entry))?)?|closed no entry|closed to (?:all )?entry)$/i,
  SH_REF=/\brefuges?\b/i,SCOPE=/\b(?:no|closed\s+to\s+(?:all\s+)?)\s*hunting\s+(?:with|of|for|by|on|using)\b/i,
  DISCH=/discharg/i,GUNW=/\b(?:firearms?|(?:air|shot)?guns?|rifles?)\b/i,BOWW=/\b(?:cross)?bows?\b/i,BANMK=/\bno\b|prohibit|forbid|\bmay\s+not\b/i,
  QUAL=/\b(?:without|except(?:ed|ing|ions?)?|unless|near|within|permits?|permitted|permitting|permission|allow(?:ed|s|able|ing|ance)?|but|only|beyond|yards?|yds?|feet|foot|ft|miles?|mi|meters?|metres?|km|rods?)\b|\d\s*['’]/i,
  // An exception to hunting or discharge stated in a clause ("bow hunting permitted", "except while hunting"); a clause that
  // only mentions hunters next to a qualifier word ("hunters must park only in the lot") isn't one.
  EXC=/\b(?:hunting|discharg\w*|firearms?|guns?|rifles?|(?:cross)?bows?|archery|shooting)\b[^.;]*?\b(?:permitted|allowed|allowable|excepted|only)\b|\b(?:except|unless)\b[^.;]*?\b(?:hunt\w*|discharg\w*)/i,
  ABBR=/^(?:jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun|est|ord|ave|hwy|twp|dept|cty|blvd|govt|natl|assn|corp|inc|ctr)$/i,
  WEAP=/(?:(?:and|or)\s+)?(?:air|shot)?(?:guns?|firearms?|rifles?|(?:cross)?bows?)\b/.source;
const gre=r=>new RegExp(r.source,'gi');
const entryShape=c=>ENTRY_ONLY.test(c.replace(gre(TIME),' ').replace(gre(ALLYR),' ').replace(/\b(?:temporary|(?:wildlife|game|waterfowl)\s+refuges?|refuges?)\b/gi,' ').replace(/[^a-z\/]+/gi,' ').trim());
// Lone 4-digit-year dates go too, unless they're one end of a range.
const undate=t=>t.replace(DATED,' ').replace(/\b\d{1,2}\/\d{1,2}\/\d{4}\b/g,(m,o,x)=>/(?:-|–|—|\bto|\bthrough|\bthru|\buntil)\s*$/i.test(x.slice(0,o))||/^\s*(?:-|–|—|to\b|through\b|thru\b|until\b)/i.test(x.slice(o+m.length))?m:' ');
// "not / never permitted", "no … permitted" are ban words, so they aren't read as qualifiers (QUAL). "no … permitted" stops
// at a comma unless the comma continues a weapon list ("firearms, bows or crossbows"), so "No vehicles, discharge … permitted"
// stays a permission.
const NOPERM=new RegExp('(\\bno\\b(?:[^.;,]|,(?=\\s*'+WEAP+'))*?)\\b(?:permitted|allowed)\\b','gi');
const negp=t=>t.replace(/\b(?:not|never)\s+(?:be\s+)?(?:permitted|allowed)\b/gi,'prohibited').replace(NOPERM,'$1prohibited');
const timed=t=>TIME.test(t)&&!ALLYR.test(t),fireBan=t=>DISCH.test(t)&&(GUNW.test(t)||BOWW.test(t));
const clauses=t=>String(t||'').replace(/(\b[a-z]+|\d)\.\s+(?=[a-z])/gi,(m,w)=>/\d/.test(w)||w.length>=3&&!ABBR.test(w)?w+';':m).split(';').map(c=>c.trim()).filter(Boolean);
// Fixed month-day windows ("Sep 1 - Nov 30", "Nov 1-30", "9/1 - 11/30", wrapping "Dec 1 - Mar 31"; with years, "Sept 1, 2026
// - Nov 30, 2026", only in those years): a timed ban with one is 'no' on the days inside it (today in America/Chicago, chi(),
// the same "today" as the hours) and 'restricted' outside it (R&D, NR 11.04-11.08 / 11.10: the live answer must not weaken
// during an active refuge). The panel is drawn on each tap / open, so the answer follows the date without timers.
// Waterfowl-season windows without fixed dates stay 'restricted'. Jan 1 - Dec 31 is no window (all year).
const MONS=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'],monN=s=>MONS.findIndex(m=>m.toLowerCase()===s.slice(0,3).toLowerCase())+1,
  YR=/(?:,?\s*(\d{4})\b)?/.source,
  WIN_MD=new RegExp('('+MONW+')'+/\.?\s*(\d{1,2})(?:st|nd|rd|th)?\b/.source+YR+RNG+'(?:('+MONW+')'+/\.?\s*/.source+')?'+/(\d{1,2})(?:st|nd|rd|th)?\b/.source+YR,'i'),
  WIN_NUM=new RegExp(/\b(\d{1,2})\/(\d{1,2})(?:\/(\d{2,4}))?/.source+RNG+/(\d{1,2})\/(\d{1,2})(?:\/(\d{2,4}))?\b/.source);
function winOf(t){let m=WIN_MD.exec(t),w=null;
  if(m){const a=monN(m[1]);w=[a,+m[2],m[4]?monN(m[4]):a,+m[5],+m[3]||0,+m[6]||0]}
  else if((m=WIN_NUM.exec(t)))w=[+m[1],+m[2],+m[4],+m[5],+m[3]||0,+m[6]||0];
  if(!w||!(w[0]>=1&&w[0]<=12&&w[2]>=1&&w[2]<=12&&w[1]>=1&&w[1]<=31&&w[3]>=1&&w[3]<=31))return null;
  return !w[4]&&!w[5]&&w[0]===1&&w[1]===1&&w[2]===12&&w[3]===31?null:w}
const p2=n=>String(n).padStart(2,'0'),yr=n=>n<100?2000+n:n,
  inWin=(w,iso)=>{if(w[4]||w[5]){const s=`${yr(w[4]||w[5])}-${p2(w[0])}-${p2(w[1])}`,e=`${yr(w[5]||w[4])}-${p2(w[2])}-${p2(w[3])}`;return iso>=s&&iso<=e}
    const d=+iso.slice(5,7)*100+ +iso.slice(8,10),a=w[0]*100+w[1],b=w[2]*100+w[3];return a<=b?d>=a&&d<=b:d>=a||d<=b},
  winTxt=w=>`${MONS[w[0]-1]} ${w[1]}–${MONS[w[2]-1]} ${w[3]}`,
  todayIso=()=>typeof chi==='function'?chi().iso:new Date().toISOString().slice(0,10);
// {no, entry (the ban is a no-entry one), now / later ({w, ref, en}: a dated ban in force today / not today), tm (a ban
// limited only in time), gun (a plain firearms-only discharge ban), about}.
function closedInfo(q,today){const iso=today||todayIso(),rest=val(q.rest)?String(q.rest):'',cl=val(q.closed)?String(q.closed):'',ucl=undate(cl),ct=timed(ucl),all=rest+' '+cl,
    cs=[...clauses(rest),...clauses(cl)].map(c0=>negp(undate(c0))),exc=cs.some(c=>EXC.test(c)),
    ban=c=>SH_NO.test(c)||SH_PRO.test(c)||entryShape(c)||fireBan(c)&&GUNW.test(c)&&BOWW.test(c)&&BANMK.test(c),
    bt=cs.filter(c=>ban(c)&&timed(c)),r={no:false,entry:false,now:null,later:null,tm:false,gun:false,about:false};
  for(const c of cs){const en=entryShape(c),bn=ban(c),hs=SH_NO.test(c)||SH_PRO.test(c),ref=SH_REF.test(c),refOnly=ref&&!bn,sh=bn||ref,
      ql=QUAL.test(c)||SCOPE.test(c)||exc,t=ct||timed(c)||refOnly&&bt.length>0;
    if(sh)r.about=true;
    if(sh&&!ql){if(t){const w=winOf(c)||(ct?winOf(ucl):null)||(refOnly?bt.map(winOf).find(Boolean)||null:null),k={w,ref,en};
        if(w&&inWin(w,iso)){if(!r.now)r.now=k}else{r.tm=true;if(w&&!r.later)r.later=k}}
      else{r.no=true;if(en&&!hs)r.entry=true}}
    else if(!sh&&!ql&&fireBan(c)&&BANMK.test(c)){if(t)r.tm=true;else if(/\bfirearms?\b/i.test(c)&&!BOWW.test(c))r.gun=true}}
  r.gun=r.gun&&!/hunt/i.test(all);r.about=r.about||r.tm||!!r.now||/hunt|shoot|waterfowl|refuge|archery|\bfur\b|furbearer|\b(?:firearms?|guns?|rifles?|(?:cross)?bows?)\s+(?:(?:is|are)\s+)?(?:prohibited|forbidden|not\s+(?:permitted|allowed))/i.test(all)||fireBan(all);return r}
// CZ1: areas that close only some trapping, noise or one kind of hunting. Each text was read against its rule (Dec 23, 2026) and says what that closes, never less;
// keyed by the DNR's (or HAND_CLOSED's) exact RESTRICTIONS|CLOSED text, so any other or changed text reads as above. '' = hunting isn't closed: its card
// is no warning, comes after the land's own cards and changes none of them. [state, title ('' = the usual one with the area's name), words, 1 = it limits
// one kind of hunting only (czOrder)].
const NOTHUNT="Hunting isn’t closed by this area.",NOTOTHER="Other hunting isn’t closed by this area.",
  APIS_NO='No hunting or trapping (Apostle Islands National Lakeshore)',APIS_SAY='No hunting here. The park closes this island to hunting and trapping all year.',ALLY='|Jan 1 - Dec 31',ANNU='|OPEN AND CLOSED DATES ESTABLISHED ANNUALLY',CZ_RULE={
  ['Marten protection area'+ALLY]:['','Trapping limits: marten protection area','Closed to some trapping all year: only the traps listed in the DNR rule (NR 11.16) may be used. '+NOTHUNT],
  ['Beaver/otter closed area'+ALLY]:['','Trapping limits: beaver and otter','Closed to beaver and otter trapping all year (NR 11.15). '+NOTHUNT],
  ['Quiet area zone'+ALLY]:['','Quiet area','No radios, music or other noise-making devices here, unless through a headset (NR 45.04). '+NOTHUNT],
  ['Horicon Marsh Fur Farm'+ALLY]:['restricted','','No hunting or trapping of furbearing animals here without a DNR permit, all year (NR 11.09). '+NOTOTHER,1],
  ['Early waterfowl closed area'+ANNU]:['restricted','','No waterfowl hunting here until the duck season starts, except for hunts the DNR rule allows (NR 11.12). '+NOTOTHER,1],
  ['No hunting of migratory birds (Clark County Code 28-81)|']:['restricted','','No hunting of migratory birds here at any time (Clark County Code 28-81). '+NOTOTHER,1],
  // DG2: the county's rule names rifles and slugs only (section IV.C).
  ['No rifles or shotgun slugs on this trail (Douglas County Ordinance 7.2)|']:['restricted','','No hunting or shooting with a rifle or with shotgun slugs on this trail or its right-of-way (Douglas County Ordinance 7.2). The edge drawn here is approximate. '+NOTOTHER,1],
  // DG3: three of the trails it names are state trails the DNR's list closes to all hunting. 'restricted', not 'no': the edge is ours.
  ['Closed to hunting and trapping all year within the state trail (DNR list); no rifles or shotgun slugs (Douglas County Ordinance 7.2)|']:['restricted','','Closed to hunting and trapping all year on this state trail, the DNR’s list says. The county also bans rifles and shotgun slugs on it (Douglas County Ordinance 7.2). The edge drawn here is approximate.'],
  // LM7: the county parks of one ordinance: said once, not as the answer, the restriction and its hours.
  ['No hunting or trapping (Douglas County Ordinance 7.2)|']:['no','','No hunting or trapping here. Douglas County Ordinance 7.2 closes it.'],
  [APIS_NO+'|']:['no','',APIS_SAY],
  // Land trust places their owners close (data/closed-trust.json): the owner's rule in our words, no link.
  ['No hunting, the owner says|']:['no','','No hunting here, the owner says.'],
  ['No hunting on this land, the owner says; hunting only from a boat or the water|']:['no','','No hunting on this land, the owner says. The owner allows hunting only from a boat or the water.'],
  ['No hunting or trapping, the owner says; deer control by its permission|']:['no','','No hunting or trapping here, the owner says. Deer are hunted only with its permission.'],
  ['Closed to jump shooting dove hunting'+ALLY]:['restricted','','Dove hunting only from the spots the DNR assigns (NR 10.24). Check the DNR rule for other hunting here.',1],
  // The DNR's name for these says less than its rule: every animal, not only waterfowl.
  ['Waterfowl closed area'+ANNU]:['restricted','','No hunting or trapping of any animal here during the waterfowl seasons, which start in early September, except deer in the gun and muzzleloader deer seasons (NR 11.14). The October youth deer hunt isn’t an exception.']};
const closedRule=q=>/^Y?$/i.test(String(q.entry||'').trim())?CZ_RULE[`${val(q.rest)?q.rest:''}|${val(q.closed)?q.closed:''}`]:undefined;
// The map's hatch (style()) leaves out the areas that close no hunting: any other entry code, dates or text is still hatched.
const hatched=()=>['any',['!',['in',['upcase',['coalesce',['get','entry'],'']],['literal',['Y','']]]],
  ['!',['in',['concat',['coalesce',['get','rest'],''],'|',['coalesce',['get','closed'],'']],['literal',Object.keys(CZ_RULE).filter(k=>!CZ_RULE[k][0])]]]];
// CZ2: refuges whose rule lets people in to hunt deer in the gun and muzzleloader seasons (NR 11.05, 11.07) and to trap (NR 11.06), each read in the rule on
// Dec 23, 2026. Only where the DNR's own rule link names that one refuge's paragraph ('079d' = NR 11.07 (9)(d)) and its dates are the rule's. Horicon Marsh
// (NR 11.06 (2m): the DNR's dates aren't the rule's) and Meadow Valley (its link names no paragraph) read as before.
const REF_DEER=new Set('051a 053a 054a 061a 062a 063a 064a 065a 066a 067a 071a 071m 072a 073a 074 075a 076a 078a 079a 079b 079c 079d 0710a 0711a 0712a 0713a 0714b 0715a'.split(' '));
function refugeDeer(q){const m=/^https:\/\/docs\.legis\.wisconsin\.gov\/(?:document\/administrativecode\/NR(?:%20| )11\.|code\/admin_code\/nr\/001\/11\/ii\/)(0[567])([\w()\/]+)$/.exec(String(q.auth||'').trim());
  return !!m&&REF_DEER.has(m[1]+m[2].replace(/\W/g,''))&&String(q.entry||'').trim().toUpperCase()==='L'&&q.rest==='No entry wildlife refuge'&&q.closed===(m[1]==='07'?'Sep 1 - Nov 30':'Sep 1 - Dec 31')?m[1]:''}
function closedState(q,today){const c=closedRule(q);if(c)return c[0];const e=String(q.entry||'').trim().toUpperCase(),r=closedInfo(q,today);
  return e==='N'||r.no?'no':r.now?refugeDeer(q)?'except':'no':r.about?'restricted':'other'}
const CZ_RANK={'':0,other:1,restricted:2,except:3,no:4};
// CZ3: the closed areas at a spot, strictest today first, whatever order the data has (qa: at Horicon the Fur Farm's "Other hunting isn't closed" stood
// above "no public entry"). By CZ_RANK, and within it: a refuge or no-entry rule outside its dates comes after one that applies today (any other
// dated closure outside its dates keeps its place among the restricted ones), and an area that limits one kind of hunting comes last of the warnings. A tie keeps the data's order.
const czOrder=(l,today)=>{const w=q=>{const c=closedRule(q),k=closedState(q,today);if(c&&c[3])return .5;const lt=!c&&k==='restricted'&&closedInfo(q,today).later;
  return lt&&(lt.ref||lt.en)?1.5:CZ_RANK[k]};return l.map(q=>[w(q),q]).sort((a,b)=>b[0]-a[0]).map(x=>x[1])};
function closedLead(q,today){const c=closedRule(q);if(c)return c[2];const e=String(q.entry||'').trim().toUpperCase(),r=closedInfo(q,today),k=closedState(q,today),lim=e==='L'?' Limited entry.':'',
    nw=r.now,lt=r.later,ne=x=>x.ref||x.en,rd=refugeDeer(q),
    ex=rd?` The refuge rule (NR 11.${rd}) allows ${rd==='06'?'trapping, and ':''}deer hunting during the gun and muzzleloader deer seasons. Not the October youth hunt${rd==='07'?'':', the late-December holiday hunt,'} or the archery and crossbow seasons.`:'';
  if(k==='no'||k==='except')return e==='N'||r.no?'No hunting here. '+(e==='N'||r.entry?ENTRY.N:'Closed to hunting.')
    :(ne(nw)?'No entry or hunting here now':'No hunting here now')+`, until ${MONS[nw.w[2]-1]} ${nw.w[3]}. (${nw.ref?'Refuge':ne(nw)?'Closed':'Closed to hunting'} ${winTxt(nw.w)}.)${ex}`;
  if(k==='restricted')return (lt&&ne(lt)?`${lt.ref?'Refuge':'Closed'} ${winTxt(lt.w)}: no entry or hunting then.${ex} Check the rules below.`
    :'Hunting restricted here'+(r.tm?' at certain times: check':r.gun?': no firearms. Check':': check')+' the rules below.')+lim;
  return ENTRY[e]||ENTRY.Y}
function closedCard(q,today){if(q.rest===APIS_NO)return apisStop();const u=dnrHref(q.url)||dnrHref(q.auth),c=closedRule(q),l0=esc(closedLead(q,today)),soft=c&&!c[0];return `<div class="lc${soft?'':' stop'}"><p><b>${c&&c[1]||`Closed or restricted area: ${esc(val(q.name)?q.name:'DNR closed area')}`}</b></p>`+[soft?l0:warnTxt(l0),!c&&val(q.rest)?'Restrictions: '+esc(q.rest):'',!c&&val(q.closed)?'Closed: '+esc(q.closed):'',u?`<a href="${esc(u)}" target="_blank" rel="noopener">${/^https?:\/\/www\.fws\.gov\//.test(u)?'FWS hunting page':'DNR map / rule'}</a>`:''].filter(Boolean).map(l=>`<p class="sub">${l}</p>`).join('')+'</div>'}
// LM8: closed to ALL hunting on a day, for certain (sureShut: one area; shutAt: a spot). Only then the card has no "Legal now", countdown or orange band (nearView, hours.js) and no
// sentence about asking first (plainCard). An area counts when today's answer is 'no' and its own text says it whole: no hunting, no entry or no gun and bow discharge, all year or in a date window
// that is on. Not when a rule of its own leaves some hunting ("only" in our words for it), its dates are on a map or set each year, it names a part, or it is a refuge whose rule lets deer hunters in or wasn't
// read for that (REF_SHUT: NR 11.03, 11.04 and 11.10 do not). At a spot every closed area must be sure, and so must the ground around it: SHUT_M for our own areas (drawn on the tax lots), NEAR_M for the DNR's, and
// below LINE_Z also what a finger covers. Anything else keeps the card as it was.
const REF_SHUT=/\bNR(?:%20| )11\.(?:03|04|10)\b/,SHUT_M=15;
function sureShut(q,iso){const c=closedRule(q);if(c)return c[0]==='no'&&!/\bonly\b/.test(c[2]);if(closedState(q,iso)!=='no')return false;
  const r=val(q.rest)?String(q.rest):'',d=val(q.closed)?String(q.closed):'',w=winOf(undate(d));
  return (!d||ALLYR.test(d)||!!w&&inWin(w,iso))&&!/\b(?:part|portion)\b/i.test(r)&&(!SH_REF.test(r+' '+d)||/\bno entry\b/i.test(r)&&REF_SHUT.test(String(q.auth||'')))}
// A day (iso) in, yes or no out; null: no closed area there. The features are read once, so a new day needs no map.
function shutAt(lat,lng,got){const at=l=>l.filter(f=>f.layer.id==='hit-closed').map(f=>f.properties||{}).filter(q=>closedState(q)),cl=at(got);if(!cl.length)return null;
  const p=map.project([lng,lat]),r=Math.max(nearPx(lat)*(cl.some(q=>val(q.entry))?1:SHUT_M/NEAR_M),map.getZoom()<LINE_Z?LINE_PX:0),
    ring=[0,1,2,3,4,5,6,7].map(i=>at(map.queryRenderedFeatures({x:p.x+r*Math.cos(i*Math.PI/4),y:p.y+r*Math.sin(i*Math.PI/4)},{layers:['hit-closed']})));
  return Object.assign(iso=>cl.every(q=>sureShut(q,iso))&&ring.every(l=>l.some(q=>sureShut(q,iso))),{m:cl.some(q=>val(q.entry))?NEAR_M:SHUT_M})}
// SHUTS: the answer by place, in memory only, so a saved spot's card, "You are here" and the way back (goHours) say the same. A closer look
// replaces it, also with "not certain" or "no closed area"; a wider one changes nothing a closer one found. f.near: read close up; f.sure: with every tile in too; f.m: how far around the spot was asked, in m.
// SHACC: how far off the phone said its place is, for "You are here" and a spot saved from it: a fix less accurate than f.m is never certain.
// shutCard: the land's cards drop "ask first" only when today and the day the hours show are both closed.
const SHUTS=new Map(),SHACC=new Map(),shutAcc=(lat,lng,m)=>{SHACC.set(lat+','+lng,m)},shutOn=(iso,lat,lng)=>{const k=lat+','+lng,f=SHUTS.get(k);return !!f&&f(iso)&&!(SHACC.get(k)>f.m)},
  shutCard=(lat,lng)=>shutOn(todayIso(),lat,lng)&&(!SPOTLV||!SPOTLV.iso||shutOn(SPOTLV.iso,lat,lng)),
  shutKeep=(lat,lng,f)=>{const k=lat+','+lng,near=map.getZoom()>=LINE_Z,was=SHUTS.get(k);if(!f){if(!near)return;f=()=>false}f.near=near;f.sure=near&&ovLoaded();if(near||!was||!was.near&&f(todayIso()))SHUTS.set(k,f)},
  // The spot's land can be read off the map now: close enough, on the screen, its own tile in.
  landSeen=(lat,lng)=>{if(!map||PLAIN||map.getZoom()<PZ)return false;const p=map.project([lng,lat]),b=map.getContainer();return p.x>=0&&p.y>=0&&p.x<=b.clientWidth&&p.y<=b.clientHeight&&!landWait(lat,lng)};
// The way back can start from My spots with no card opened: then what is drawn at the spot is read, once it is on the screen.
// shutRead: whether that has been answered; until then the way back reads the map again each time it is drawn, and counts down as ever. A reservation has its own rules (the card's): nothing is read there.
const shutRead=(lat,lng)=>{const h=SHUTS.get(lat+','+lng);return !!h&&(h.sure||h(todayIso()))||!!tribalAt(lat,lng)};
function shutSeen(lat,lng){if(shutRead(lat,lng)||!landSeen(lat,lng))return;
  const g=landHits(lat,lng),f=g.some(x=>x.layer.id==='hit-fed'&&plumIs(x.properties||{}))?null:shutAt(lat,lng,g);// Land the DNR's own code closes (codeShut) is judged with the tax map, by the card: not read here.
  if(f||MAN&&!landGap(lat,lng,countyAt(lat,lng))&&!g.some(x=>x.layer.id==='hit-dnr'&&codeShut(x.properties||{})))shutKeep(lat,lng,f)}
// A card on land that is surely closed: whose land it is, as a plain fact: without the warning color (unless the card says itself that there is no hunting) and the sentences that ask for permission, say to check first or say what is open.
const ASKS=/permission|\bpermits?\b|\bask\b|before (?:you )?hunt|\buntil\b|on foot only|open to the public|open status|listed open|turkey hunting|isn’t closed by|rules below|land details/i;
const plainCard=h=>(/No hunting/.test(h)?h:h.replace('<div class="lc stop">','<div class="lc">')).replace(/Likely open (MFL land)|(Bought with state grant money): check the rules first|(THAP): turkey only/,'$1$2$3').replace(/<p class="sub">([\s\S]*?)<\/p>/g,(m,t)=>{
  const s=t.replace(/; ask [^.<]*|: get the [^.<]*permission[^.<]*/g,'').replace(/([.!?])\s+/g,'$1\u0001').split('\u0001').map(x=>ASKS.test(x.replace(/<[^>]*>/g,''))?(x.match(/<\/?span[^>]*>/g)||[]).join(''):x).filter(Boolean).join(' ');
  return s.replace(/<[^>]*>/g,'').trim()?`<p class="sub">${s}</p>`:''});
// cz = the strongest closed-area state at the spot ('' none): it replaces the access line (unless that already says no
// hunting), so a spot inside a closed or restricted area never reads open.
const CZ_LINE={no:'No hunting here: closed area (see above).',except:'No entry or hunting here now, except as the refuge rule above says.',restricted:'Hunting restricted here: see the rules above.',other:'Closed or restricted area here: check its rules above before you hunt.'};
// PL4a (QA Dec 7, Eau Claire DNR office): a few DNR polygons sit 30-45 m off the tax parcels (the DNR's own data), so the
// DNR card is judged against the tax parcels at the tap before it can read open. dnrVerdict(q, under, near, ok, mfl, agree)
// per DNR unit (PL4d: and per county forest unit, agree = CFL_AGREE; DNR units use DNR_AGREE): under = the parcels under the tap (the panel's order), near = the parcels within NEAR_M of it (parcelEvidence, from
// the loaded tiles, not the screen), ok = the overlay source is loaded, mfl = the "Likely open MFL land" card is shown.
// phKind(pid) on top of pidKind (map_data's placeholder_id: county FIPS + letters only, or no FIPS code): 'tax' a real tax
// parcel, a private road or any PVT / PRIVATE placeholder (tested before the gap words, PL4d: PRIVATE ISLAND is 'tax'), a
// railroad, or a placeholder that may be one (UNKNOWN, NEEDS PID, UNIDENTIFIED, any unknown word);
// 'pub' a placeholder named as public land (STATE, PUBLIC, NWR, DNR, COUNTY, FEDERAL, NATIONAL); 'row' / 'water'; 'gap' a
// gap-like placeholder (GAP, ISLAND, MARSH, LEVEE) or a no-FIPS ID. Verdicts, in order:
//  'load'  nothing under the tap and the source not loaded yet (never open);
//  'priv'  any tax parcel under the tap isn't public (private, no class, MFL closed, exempt, tribal, unknown): "treat as
//          private" ('mfl' when all of them are open MFL and the MFL card is shown: the MFL card has the rules; PL4k:
//          'exempt' when all of them are exempt real tax parcels (exemptState: not a RAILROAD / PRIVATE placeholder) of a
//          DNR_EXEMPT_STATE county under an owned DNR unit (DNR_AGREE only; county forest still hedges): those counties
//          code state land X4 and the build keeps such parcels under the DNR fill (map_data TRIM_EXEMPT_STATE), so the
//          card matches the fill; elsewhere X4 is a church, school or town park as often as not, so it hedges);
//  'county' / 'fed' / 'pub' / 'phpub'  only public parcels, none in agree (state or county forest for DNR land; a 'pub'
//          placeholder counts by its own class when it has one, else by its words: phCls);
//  'row' / 'water'  only road / water placeholders under the tap; 'near'  no tax parcel under it but a non-public one
//          within NEAR_M; 'gap'  only gap-like placeholders under it; false: the card as it was.
// Easements and leases (TRANS_TYPE 2, 5, 7, 9) are the DNR's rights on land it doesn't own, so a parcel of any class under
// them agrees ('load' and 'row' / 'water' still apply). The owner block stays ownerHtml (the one names path); its placeholder
// lines are pidKind's fixed words, so a card never reads open above an owner block that says Private.
const DNR_NOTOWN=['2','5','7','9'],DNR_AGREE=['state','cfl'],CFL_AGREE=['cfl','county','state'],NEAR_M=45,NEAR_PX=400,NEAR_PTS=4e5,LOAD_WAIT=2500;
const phWords=pid=>String(pid==null?'':pid).trim().replace(/^\d{3}\s*/,'').toUpperCase();
function phKind(pid){const k=pidKind(pid);if(k==='nocode')return 'gap';if(k==='row'||k==='water'||k==='pub')return k;if(k==='rail')return 'tax';
  if(/\bPVT\b|\bPRIVATE\b/.test(phWords(pid)))return 'tax';
  return /^\d{3}\s*[A-Z][A-Z .&\/'\u2019-]*$/i.test(String(pid==null?'':pid).trim())&&/\bGAPS?\b|\bISLANDS?\b|\bMARSH(?:ES)?\b|\bLEVEES?\b/.test(phWords(pid))?'gap':'tax'}
// The class a parcel under the tap counts as ('tax' and 'pub' kinds only). A 'pub' placeholder's own class wins when it has
// one (PL4d: an explicit exempt / mfl-closed / tribal is never overridden by STATE or DNR words); only a blank class is read
// from the words: STATE / DNR as state, COUNTY as county where county agrees (the county forest card), else 'phpub'.
const phCls=(x,agree)=>phKind(x.pid)==='tax'||(x.cls!=null&&String(x.cls).trim()!=='')?x.cls:/\bSTATE\b|\bDNR\b/.test(phWords(x.pid))?'state'
  :agree.includes('county')&&/\bCOUNTY\b/.test(phWords(x.pid))?'county':'phpub';
// PL4k: the counties whose tax rolls code state DNR land exempt (X4): Marathon, Polk, Pepin, Wood, Manitowoc, Pierce,
// St. Croix, Outagamie, Racine (map_data TRIM_EXEMPT_STATE, check.py compares). exemptState(pid): a real tax parcel (FIPS then a digit or '-': never a FIPS +
// letters placeholder such as RAILROAD or PRIVATE ISLAND) whose STATEID starts with one of them: the parcel's own county, so taps across county lines work.
const DNR_EXEMPT_STATE=['073','095','091','141','071','093','109','087','101'];
const exemptState=pid=>{const id=String(pid==null?'':pid).trim();return DNR_EXEMPT_STATE.includes(id.slice(0,3))&&/^\d{3}[\d-]/.test(id)&&!noFips(id)};
function dnrVerdict(q,under,near,ok,mfl,agree=DNR_AGREE){const own=!DNR_NOTOWN.includes(String(q.tt==null?'':q.tt).trim()),u=under||[],
    tx=u.filter(x=>['tax','pub'].includes(phKind(x.pid))),ec=tx.map(x=>phCls(x,agree)),np=tx.filter((x,i)=>!PUBLIC_LBL.includes(ec[i])&&ec[i]!=='phpub');
  if(!u.length&&!ok)return 'load';
  if(tx.length){if(!own)return false;if(np.length)return mfl&&np.every(x=>x.cls==='mfl-open')?'mfl':agree===DNR_AGREE&&np.every(x=>phCls(x,agree)==='exempt'&&exemptState(x.pid))?'exempt':'priv';
    if(ec.some(c=>agree.includes(c)))return false;const c=new Set(ec);return c.size===1&&c.has('county')?'county':c.size===1&&c.has('fed')?'fed':c.has('phpub')?'phpub':'pub'}
  if(u.some(x=>phKind(x.pid)==='row'))return 'row';if(u.some(x=>phKind(x.pid)==='water'))return 'water';
  if(!own)return false;
  return (near||[]).some(x=>phKind(x.pid)==='tax'&&!PUBLIC_LBL.includes(x.cls))?'near':u.some(x=>phKind(x.pid)==='gap')?'gap':false}
const CLASH_LEAD={priv:"The DNR’s map shows DNR land here, but the county tax map shows a parcel that isn’t public land. Treat it as private until you check.",
  mfl:"The DNR’s map shows DNR land here, but the county tax map shows private Managed Forest Law land. Go by the MFL rules below, not the DNR’s."};
// The cautious line that replaces the access line when the tax map doesn't back the DNR's (the card stays a DNR card).
const DNR_SOFT={county:'On the tax roll as county land, not DNR. Check before hunting.',fed:'On the tax roll as federal land, not DNR. Check before hunting.',
  pub:'On the tax roll as county or federal land, not DNR. Check before hunting.',
  row:"On a road right-of-way here, not a DNR parcel. Road shooting rules apply; check posted signs before you hunt.",
  water:'On water here (not a tax parcel). Check posted signs and the rules for this water before you hunt.',
  phpub:'Listed on the tax map as public land, but not as DNR land. Check who manages it before hunting.',
  exempt:'The county tax map lists this as tax-exempt land (often a town, school or church, sometimes the state). It may not be DNR land: check posted signs before you hunt.',
  near:'DNR lines can be off by a few dozen yards here, and private land is close. Check posted signs.',
  gap:"The county tax map has no real parcel here, so this can’t be checked against it. Check posted signs.",
  load:'The property lines here are still loading, so this can’t be checked against the tax map yet. Check posted signs, or tap the spot again in a moment.'};
// LA1: the DNR's access code says open on its hatcheries, but NR 45.09(1) bans hunting "in any fish hatchery". The rule doesn't name
// rearing stations, so those say to ask first ('ask'). By the property's name (PROP_NAME_LABEL); a no-hunting code keeps its line.
const codeShut=q=>String(q.tt==null?'':q.tt).trim()==='1'&&String(q.adm||'').trim().toUpperCase()!=='PR'&&((EASE[String(q.ease==null?'':q.ease).trim()]||[])[0]==='no'||(hatchLine(q.name)||[])[0]==='no');
function hatchLine(n){return /\bhatcher(?:y|ies)\b/i.test(String(n||''))?['no','No hunting here. Hunting is banned in state fish hatcheries.']
  :/\brearing\s+stations?\b/i.test(String(n||''))?['ask','Fish rearing station: check with the DNR before you hunt here. Hunting is banned in state fish hatcheries.']:null}
function dnrCard(q,cz,clash){const soft=DNR_SOFT[clash];const e0=easeLine(q.ease),[k0,t0]=e0[0]!=='no'&&hatchLine(q.name)||e0,[k,t]=cz&&CZ_LINE[cz]&&k0!=='no'?['no',CZ_LINE[cz]]:[k0,t0],adm=String(q.adm||'').trim().toUpperCase(),tt=String(q.tt==null?'':q.tt).trim();if(clash&&!soft)return `<div class="lc stop"><p><b>${clash==='mfl'?'Maps disagree: not DNR land':'Maps disagree: treat as private'}</b></p>`+[warnTxt(esc(CLASH_LEAD[clash]||CLASH_LEAD.priv)),k==='no'?warnTxt(esc(t)):'',`On the DNR’s map: ${esc(val(q.name)?q.name:'DNR property')}, managed by ${esc(DNR_ADM[adm]||'Wisconsin DNR')}.`,'Lines on both maps can be off by many feet. '+(clash==='mfl'?'Check posted signs. ':"Ask the owner’s permission, or check with the DNR and posted signs. ")+PAL].filter(Boolean).map(l=>`<p class="sub">${l}</p>`).join('')+'</div>';return `<div class="lc${k==='open'&&!soft?'':' stop'}"><p><b>DNR land: ${esc(val(q.name)?q.name:'DNR property')}</b></p>`+[soft&&k!=='no'?warnTxt(esc(soft)):k==='open'?esc(t):warnTxt(esc(t)),soft&&k==='ask'?warnTxt(esc(t)):'',DNR_TT[tt]&&clash!=='exempt'?esc(DNR_TT[tt]):'','Managed by '+esc(DNR_ADM[adm]||'Wisconsin DNR'),adm==='PR'&&k==='open'&&!soft?'State park: hunting only in open areas and set seasons. Check the park’s hunting map. <a href="https://dnr.wisconsin.gov/topic/parks/hunt" target="_blank" rel="noopener">State park hunting (DNR)</a>':'','Closed areas, refuges and posted signs still apply. '+PAL].filter(Boolean).map(l=>`<p class="sub">${l}</p>`).join('')+'</div>'}
// PL4d: the county forest card, judged like the DNR card (dnrVerdict with CFL_AGREE: a county forest polygon agrees with
// tax parcels of class cfl, county or state; CFL units have no TRANS_TYPE, so they count as owned). false: the card as it was
// (a closed area under it replaces the open line, as on the DNR card); a CFL_SOFT key: a warning card with that line in place
// of the open line (and the closed-area line above it, if any); anything else ('priv', 'mfl', or a verdict with no line here): the private hedge, so it fails closed.
const CFL_LINK='<a href="https://dnr.wisconsin.gov/topic/CountyForests" target="_blank" rel="noopener">County forests (DNR)</a>';
const CFL_LEAD={priv:"The map’s county forest layer shows county forest here, but the county tax map shows a parcel that isn’t public land. Treat it as private until you check.",
  mfl:"The map’s county forest layer shows county forest here, but the county tax map shows private Managed Forest Law land. Go by the MFL rules below, not the county forest’s."};
const CFL_SOFT={fed:'On the tax roll as federal land, not county forest. Check before hunting.',
  pub:'On the tax roll as public land, but not county forest. Check before hunting.',
  phpub:'Listed on the tax map as public land, but not as county forest. Check who manages it before hunting.',
  row:'On a road right-of-way here, not a county forest parcel. Road shooting rules apply; check posted signs before you hunt.',
  water:DNR_SOFT.water,near:'County forest lines can be off by a few dozen yards here, and private land is close. Check posted signs.',
  gap:DNR_SOFT.gap,load:DNR_SOFT.load};
// A county's own distance rule (JX1), by the forest's name: Jackson County Code 13.09(1) and the county's hunting handout (Nov 2026). Not drawn: no official
// map has the campsites. On the open card and where the tap may still be county forest; not where a closed area stops all hunting or on land that isn't county forest.
const cflRule=(q,clash)=>/^\s*jackson county forest\s*$/i.test(q.name||'')&&(!clash||['near','gap','load','water'].includes(clash))?'No hunting or trapping within 100 yards of a campground, county picnic area or other posted area.':'';
function cflCard(q,cz,clash){const nm=val(q.name)?esc(tc(q.name)):'',rule=cflRule(q,clash),soft=clash?CFL_SOFT[clash]:'',cl=cz&&CZ_LINE[cz];
  if(clash&&!soft){const m=clash==='mfl';return `<div class="lc stop"><p><b>${m?'Maps disagree: not county forest':'Maps disagree: treat as private'}</b></p>`+[warnTxt(esc(m?CFL_LEAD.mfl:CFL_LEAD.priv)),cl?warnTxt(esc(cl)):'',
    'On the county forest layer: '+(nm||'county forest')+'.','Lines on both maps can be off by many feet. '+(m?'Check posted signs. ':"Ask the owner’s permission, or check with the county forest office and posted signs. ")+CFL_LINK].filter(Boolean).map(l=>`<p class="sub">${l}</p>`).join('')+'</div>'}
  if(soft||cl)return `<div class="lc stop"><p><b>County forest</b></p>`+[cl?warnTxt(esc(cl)):'',soft?warnTxt(esc(soft)):'',nm,cz==='no'?'':rule,'Some areas can be closed. '+CFL_LINK].filter(Boolean).map(l=>`<p class="sub">${l}</p>`).join('')+'</div>';
  return card('County forest',['Open to hunting under county forest rules. '+(rule&&rule+' ')+'Parks, campgrounds and boat landings can be closed to hunting: check signs. '+CFL_LINK,nm])}
// ISL2: two federal places whose own pages ask for a permit (read Dec 23 2026). Plum Island: by the refuge's unit name; the rest of that refuge has other rules. The Apostle Islands: federal
// land by the tax roll inside the DNR's marten area for them, which on the map files is the National Lakeshore and nothing else (3,011 points, all in the park's own boundary); not its mainland or Long Island, which need no permit.
// Eagle and Gull Islands (BIRDI: a box around each) are closed to all hunting and trapping there, for the birds that nest on them: said also with no parcel under the tap, on what the marten area covers
// (most of Gull). apisIs: '' not the park, 'shut' or 'open'. The one closed card: where the map data's own closed area says no hunting all year, this one isn't added (shutSay; it stands with the closed areas, so also where a county's land isn't in and below LOTZ). The weapons are the page's for deer and bear, and it gives none for turkey; its ban on bow hunting in the October muzzleloader hunt names no species, so it's a sentence of its own.
const plumIs=q=>/^green bay national wildlife refuge$/i.test(q.name||'')&&/^plum island$/i.test(q.unit||''),
  PLUM='Federal rules for this unit apply. Deer hunting here is by permit only. <a href="https://www.fws.gov/refuge/green-bay/visit-us/activities/hunting" target="_blank" rel="noopener">Refuge hunting page</a>',
  BIRDI=[[-91.041,46.939,-91.031,46.948],[-90.448,46.904,-90.439,46.909]],apisShut=(lat,lng)=>BIRDI.some(([w,s,e,n])=>lng>=w&&lng<=e&&lat>=s&&lat<=n),
  apisHere=(cls,cl,lat,lng)=>cl.some(q=>q.rest===APIS_NO)||apisIs(cls,cl,lat,lng)==='shut',apisMar=q=>/^apostle islands marten/i.test(q.name||''),apisIs=(cls,cl,lat,lng)=>{const m=cl.some(apisMar),f=cls==='fed';return apisShut(lat,lng)?f||m&&!cls?'shut':'':f&&m?'open':''},
  APISP='<a href="https://www.nps.gov/apis/planyourvisit/hunting.htm" target="_blank" rel="noopener">Park hunting page</a>',APIST='Federal land: Apostle Islands National Lakeshore',
  APIS_OPEN=['You need the park’s free permit to hunt deer, bear or turkey, or to trap.','No hunting May 15 through Labor Day, or within 100 yards of a building, dock or campsite.','Deer and bear: bow or muzzleloader only. No bow hunting in October. Deer by muzzleloader: October only. '],
  apisCard=cz=>(cz?stopCard:card)(APIST,[...cz?[warnTxt(esc(CZ_LINE[cz]))]:[],...cz==='no'?[APISP]:[APIS_OPEN[0],APIS_OPEN[1],APIS_OPEN[2]+APISP]]),
  // shutYear: the area says no hunting with no dates. A dated one (entry code N too, and "dates established annually"), or one that only restricts, leaves the park's card in place.
  shutYear=q=>{const c=closedRule(q),x=undate((val(q.rest)?q.rest:'')+' '+(val(q.closed)?q.closed:''));return c?c[0]==='no':!/\bdates\b/i.test(x)&&(closedInfo(q).no||/^\s*N\s*$/i.test(String(q.entry||''))&&!timed(x))},
  shutSay=(cls,cl,lat,lng)=>apisIs(cls,cl,lat,lng)==='shut'&&!cl.some(shutYear)?apisStop():'',
  // DG2: the park's own area on those two islands (map_data.py's APIS_SHUT) is drawn with this same card, so it reads the same with and without it.
  apisStop=()=>stopCard(APIST,[APIS_SAY+' '+APISP]);
const FED={USFWS:'U.S. Fish and Wildlife Service',USFS:'U.S. Forest Service'};
const MFL_RULES='hunting, fishing, hiking, sight-seeing, cross-country skiing';
const tc=x=>String(x).toLowerCase().replace(/\b[a-z]/g,c=>c.toUpperCase());
const val=x=>x!=null&&String(x).trim()!==''&&!/^n\/?a$/i.test(String(x).trim());
// A federal unit's name, only when it says more than the title: not the title again, its initials or another abbreviation ("CNNF").
const fedUnit=q=>{if(!val(q.unit))return '';const n=x=>String(x||'').toLowerCase().replace(/[^a-z0-9]+/g,' ').trim(),u=n(q.unit),t=n(q.name);return !/[aeiouy]/.test(u)||t.includes(u)||t.replace(/(\w)\w* ?/g,'$1')===u?'':tc(q.unit)};
const acres=a=>val(a)&&+a>0?`${(+a).toLocaleString('en-US',{maximumFractionDigits:+a<10?1:0})} acres`:'';
// stopCard: a card that reads as a warning (blaze rule, title and verdict): private land (UX-TP2).
const card=(title,lines)=>`<div class="lc"><p><b>${title}</b></p>${lines.filter(Boolean).map(l=>`<p class="sub">${l}</p>`).join('')}</div>`,stopCard=(title,lines)=>card(title,lines).replace('<div class="lc">','<div class="lc stop">');
// The More text (m22 F4): the summary already says "Not a survey" and "signs override", so the body doesn't repeat them;
// dates read as "June 17, 2026" (a valid ISO date from the manifest; anything else is shown as is). The parcels date is the
// V12 file's date (map_data.py v12_gdb: Last-Modified), not a tax-roll date. The owner-names sentence shows for a county
// the manifest lists names for; the property-lines one only with ownership lines (OWNF).
const disclaimer=()=>{const a=ASOF||{},yr=String(a.dnr||'').slice(0,4),
  dt=d=>{const m=String(d||'').match(/^(\d{4})-(\d{2})-(\d{2})$/),x=m&&new Date(Date.UTC(+m[1],m[2]-1,+m[3]));
    return x&&x.getUTCMonth()===m[2]-1&&x.getUTCDate()===+m[3]?x.toLocaleDateString('en-US',{month:'long',day:'numeric',year:'numeric',timeZone:'UTC'}):esc(d||'?')},
  cc=(MAN&&MAN.counties||[]).find(c=>c.name===COUNTY)||{},own=OWNF.has(cc.fips);
  return `<details><summary>Not a survey; signs on the ground override this map.<span>More</span></summary><p>Lines are approximate and can be off by many feet. `+
  `Parcels: statewide parcel map ${esc(a.parcels_release||'V12')} (from county tax rolls), file dated ${dt(a.parcels)}; DNR land as of ${dt(a.dnr)}. `+
  `MFL “likely open” comes from the DNR’s ${esc(yr||'current')} open-lands list and can change. `+
  (apiOn(cc)?'Owner names come from county tax rolls and can be wrong or out of date. ':'')+`Private land needs the owner’s permission.`+
  (own?' Property lines join touching tax parcels listed under the same owner name, and touching public land of one kind (state, county, federal or county forest); the thin lines are the tax parcels.':'')+`</p></details>`};
// The tap highlight (mb21, owner Dec 2: a tap drew the tapped 40-acre tax parcel, so a farm read as separate boxes): with
// ownership lines, the ownership shape under the tap (one shape number o; every tile piece of it has the same o) is the
// highlight and the tax parcel gets none (the panel still shows its owner and removal link). Without them (names off, or
// no shape there), the tax parcel as before.
function tapHL(h,pid,os){const o=(os||[]).map(f=>(f.properties||{}).o).find(v=>v!=null);if(OWN&&o!=null&&(!pid||OWNF.has(fipsOf(pid))))h.own=o;else if(pid)h.parcel=pid;return h}
// LY7: no map.style while the WebGL context is lost: HL keeps the filter, style() applies it on restore.
// MP1: one outline, the block that was tapped: the units it lies in (a DNR property, a county forest, a closed area) are outlined only where there is no parcel.
function highlight(h){const one=h.own!=null||h.parcel!=null;for(const k in HL){HL[k][2]=h[k]==null||one&&k!=='own'&&k!=='parcel'?null:h[k];if(map&&map.style&&map.getLayer('hl-'+k))map.setFilter('hl-'+k,hlFilter(HL[k]));
    if(map&&map.style&&map.getLayer('hl-'+k+'-case'))map.setFilter('hl-'+k+'-case',hlFilter(HL[k]))}}
// LA1: which DNR open-lands points speak for the tap, in meters on the ground, never in screen pixels (14 px was 24 m at z16 but 380 m
// at z12 and 1.5 km at z10, so private and closed land read "likely open"). On a real tax parcel: a point in that parcel and in the tap's
// 40 (the DNR's list has one point per 40 acres, about its middle, so at most MFL_40 east-west and north-south: 201 m and some slack; a
// point farther off speaks for another 40 of a big parcel). Anywhere, also on a road, water, UNKNOWN or no parcel (separate shapes share
// those IDs; a real ID has a number after the county code, in 7 counties behind a letter): within NEAR_M of the tap, when the point isn't
// in someone else's real parcel. Only from the tile the point lies in (landHere): a copy at a neighbor tile's edge comes without the
// parcels around it. What can't be judged doesn't count: the tax roll's answer stands. mflPx: how far off a point can be, on the screen.
const MFL_40=225,mflPx=lat=>nearPx(lat)*MFL_40/NEAR_M,realPid=pid=>/^\d{3}.*\d/.test(String(pid==null?'':pid).trim())&&phKind(pid)==='tax';
const mflOff=(f,lat,lng)=>{const g=f.geometry,c=g&&g.type==='Point'?g.coordinates:[NaN,NaN];return [(c[0]-lng)*111320*Math.cos(lat*Math.PI/180),(c[1]-lat)*110574]},
  mflM=(f,lat,lng)=>{const d=Math.hypot(...mflOff(f,lat,lng));return Number.isFinite(d)?d:Infinity};
function mflHere(f,lat,lng,q){const [x,y]=mflOff(f,lat,lng),near=mflM(f,lat,lng)<=NEAR_M,own=!!q&&realPid(q.pid);if(!near&&!(own&&Math.abs(x)<=MFL_40&&Math.abs(y)<=MFL_40))return false;
  const c=f.geometry.coordinates;if(!landHere(f,c[1],c[0]))return false;
  const at=mflAt(c);
  return own&&at.some(o=>String(o)===String(q.pid))||near&&!at.some(realPid)&&!landGap(c[1],c[0],countyAt(c[1],c[0]),true)}
// The parcels a point lies in. mflGap (LINE1): a point close by with none, where a county's land isn't in: it can lie in that county's private lot, so it doesn't
// count (mflHere), and the card names that county, with Try again: [name, state, at its line] or null.
const mflAt=c=>map.queryRenderedFeatures(map.project(c),{layers:['hit-parcel']}).filter(o=>!landFar(o)).map(o=>(o.properties||{}).pid);
function mflGap(lat,lng,cn){const p=map.project([lng,lat]),r=nearPx(lat);for(const f of map.queryRenderedFeatures([[p.x-r,p.y-r],[p.x+r,p.y+r]],{layers:['hit-mfl']})){if(mflM(f,lat,lng)>NEAR_M)continue;
    const c=f.geometry.coordinates;if(!landHere(f,c[1],c[0])||mflAt(c).some(realPid))continue;const g=landGap(c[1],c[0],countyAt(c[1],c[0]),true);if(g)return [g[0],g[1],g[0]!==cn]}
  return null}
// MFL2 (QA MFL1-D1): the DNR's list holds one open-lands point per 40 of an order, shown and hidden (h) alike,
// and their raw acres differ slightly, so listing each point repeated the order. One line per order (tax type + access +
// end year), taken from the point nearest the tap (dist), and never the same text twice.
function mflLines(pts,dist){const seen=new Set(),out=[];
  for(const f of pts.map((f,i)=>[f,dist(f),i]).sort((a,b)=>a[1]-b[1]||a[2]-b[2]).map(x=>x[0])){
    const q=f.properties||{},y=String(q.exp||'').match(/\d{4}/),k=JSON.stringify([q.tax||'',q.access||'',y?y[0]:'']),
      t=[esc(q.tax||'MFL')+(q.access==='B'?' order, only part of it listed as open to the public':' order listed as open to the public'),
        y?'order ends '+y[0]:'',acres(q.acres)?acres(q.acres)+' listed open':''].filter(Boolean).join(' · ');
    if(seen.has(k)||seen.has(t))continue;seen.add(k);seen.add(t);out.push(t)}
  return out}
// PL4a: parcel evidence around a tap with a DNR unit. ok = the overlay source is loaded (isSourceLoaded true; undefined, false
// or a throw, e.g. no source during a style switch, is not loaded). near = the parcels within NEAR_M of the tap, from every
// loaded tile (querySourceFeatures, so a parcel just off screen counts): an edge within NEAR_M, or the tap inside the shape.
// At most NEAR_PTS vertices in total; past that, the on-screen box query (NEAR_M, at most NEAR_PX px; no pixel floor, so at
// z10-11 the box stays NEAR_M and doesn't grow to ~108 m, PL4d). With a tax parcel under
// the tap nothing more is queried.
const ovLoaded=()=>{try{return map.isSourceLoaded('ov')===true}catch(e){return false}};
const ownLoaded=()=>{try{return !map.getSource('own')||map.isSourceLoaded('own')===true}catch(e){return false}};
const nearPx=lat=>{const mpp=40075016.686*Math.cos(lat*Math.PI/180)/(512*2**map.getZoom());return Math.min(NEAR_PX,NEAR_M/mpp)};
// LY6d: a coarser tile's parcels stay near ones: they only add a caution to a DNR or county forest card.
function nearOnScreen(p,lat){const r=nearPx(lat);
  return map.queryRenderedFeatures([[p.x-r,p.y-r],[p.x+r,p.y+r]],{layers:['hit-parcel']}).map(f=>f.properties||{})}
function parcelsNear(lat,lng){const kx=111320*Math.cos(lat*Math.PI/180),ky=110574,out=[];let n=0;
  const xy=c=>[(c[0]-lng)*kx,(c[1]-lat)*ky],segOk=(a,b)=>{const dx=b[0]-a[0],dy=b[1]-a[1],l=dx*dx+dy*dy,t=l?Math.max(0,Math.min(1,-(a[0]*dx+a[1]*dy)/l)):0,
    x=a[0]+t*dx,y=a[1]+t*dy;return x*x+y*y<=NEAR_M*NEAR_M};
  for(const f of map.querySourceFeatures('ov',{sourceLayer:'parcel'})){const g=f.geometry,ps=g&&g.type==='Polygon'?[g.coordinates]:g&&g.type==='MultiPolygon'?g.coordinates:[];let hit=false;
    for(const poly of ps){for(const ring of poly){n+=ring.length;if(n>NEAR_PTS)return null;const R=ring.map(xy);let ins=false;
        for(let i=0,k=R.length-1;i<R.length;k=i++){const a=R[k],b=R[i];if(segOk(a,b))hit=true;if((a[1]>0)!==(b[1]>0)&&0<(b[0]-a[0])*(0-a[1])/(b[1]-a[1])+a[0])ins=!ins}
        if(ins)hit=true}}
    if(hit)out.push(f.properties||{})}
  return out}
function parcelEvidence(p,lat,lng,hit){const ok=ovLoaded();if(hit)return {near:[],ok:true};
  return {near:parcelsNear(lat,lng)||nearOnScreen(p,lat),ok}}
// OFF1 (QA Dec 10: offline, a tap in a county that wasn't saved read "No public land here ... Treat it as private" and
// "No parcel here" on what is a state park): an empty query result says something about a spot only when that county's
// land tile for the spot was really read. landState(c, lat, lng) for a manifest county:
//   'none'    no land data in the manifest (outsideHtml)
//   'offline' not saved on this device and no range reads, manifest from the device (the phone is offline)
//   'unsaved' the same with a fresh manifest (a host without range reads: counties show only once downloaded)
//   'failed'  its land file or data box isn't listed, or the read of the tile at the spot failed (OVBAD)
//   'slow'    saved (or maybe: SLOWALL), but the phone didn't hand it over in time at this open, and no range reads
//   'badsave' failed, and the file is this device's copy (saved, or downloaded for this open) with no range reads to fall back on
//   'wait'    the tile at the spot hasn't been read (yet), or was read again after a failure and isn't on the map yet (OVOLD)
//   'ok'      the tile at the spot (the map's current tile zoom, as MapLibre picks it: floor(zoom), at most TILEZ) was read,
//             or lies outside the county's data box
// landHtml asks only when no parcel is under the tap (a parcel there is the data itself). With the tile read, "No parcel
// here" and "No public land here" also need the overlay source loaded (ovLoaded: a tile that was read but isn't on the map
// yet answers nothing). noDataHtml never gives a land or parcel statement; "Try again" (data-reland) asks for the tiles again after a failed read and re-checks the spot.
function landState(c,lat,lng){if(!c||!hasData(c))return 'none';
  if(!PACKS.has(c.overlays)&&!RANGE)return slowC(c)?'slow':MAN.fresh?'unsaved':'offline';
  if(!MAN.files||!MAN.files[c.overlays])return 'failed';
  const bad=PACKS.has(c.overlays)&&!RANGE?'badsave':'failed';
  const z=Math.min(TILEZ,Math.floor(map.getZoom())),xy=tileXY(lng,lat,z),k=z+'/'+xy.join('/'),has=(m,f)=>OVG===GEN&&!!(m.get(f)&&m.get(f).has(k));
  // wiTile asks a county only for tiles its data box meets: no box = never read; a tile outside the box = its file has
  // nothing there (the spot is the neighbour's by a hair of the simplified border: edgeNoData judges that county).
  if(!c.bbox)return 'failed';if(!meets(c.bbox,tileBox(z,xy[0],xy[1])))return 'ok';
  const o=c.fips+'/'+k;if(OVOLD.has(o)&&has(OVOK,c.fips)){if(!ovLoaded())return 'wait';OVOLD.delete(o)}
  return has(OVOK,c.fips)?'ok':has(OVBAD,c.fips)?bad:'wait'}
// landWait (LY6 review): after a zoom in, the tile of the zoom before stays on the map until the spot's own tile is in, and
// its simplified shapes can put another parcel under the tap. Any land shape at the spot from a tile of a lower zoom (_z, the
// tile a feature came from; with _x and _y private fields, pinned by check.py) is no answer: 'wait', or why the own tile can't come ('failed'
// ...). '' = what is there comes from the spot's own tile, or nothing is there (landHtml's landState gate judges that).
// A feature without _z (a MapLibre update) counts as the spot's own only once its tile was read.
// LY6d: MapLibre keeps the coarser tile until every tile under it in view is in. landHits is every land query at a spot: once
// a shape there comes from the tile the spot lies in (landHere; a neighbour's shape that only reaches over its edge doesn't
// count), the coarser ones are left out, so a late neighbour tile doesn't hold up the answer. These are all the land source
// (ov): the same-owner source loads apart from it and is judged by itself (landHtml's hit-own query).
const landZ=()=>Math.min(TILEZ,Math.floor(map.getZoom())),landFar=f=>f._z<landZ(),
  landHere=(f,lat,lng)=>{if(!(f._z>=landZ()))return false;const [x,y]=tileXY(lng,lat,f._z);return f._x===x&&f._y===y};
function landHits(lat,lng){const got=map.queryRenderedFeatures(map.project([lng,lat]),{layers:HIT});return got.some(f=>landHere(f,lat,lng))?got.filter(f=>!landFar(f)):got}
// Is the edge of the spot's own tile within r pixels of the spot (p, on the screen)? What lies past it is in another tile.
function landEdge(lat,lng,p,r){const z=landZ(),[x,y]=tileXY(lng,lat,z),[w,s,e,n]=tileBox(z,x,y),a=map.project([w,n]),b=map.project([e,s]);return p.x-r<a.x||p.y-r<a.y||p.x+r>b.x||p.y+r>b.y}
// LY6e: all that the answer at the spot is read from is in, though a neighbour tile is still on its way: a parcel there from the
// spot's own tile with nothing coarser over it (landWait). SPD3: not the property lines' tile (hit-own): nothing in the words comes from it, and the
// outline goes from the tax parcel to the same-owner shape when it is in (OWNW). Nor where a county's land isn't in (landGap).
// Nor after a zoom out, from a finer tile kept until the spot's own is in: landEdge knows only the own tile's edge.
// Without a parcel it is so only for a bare spot (bareIn, SPD3): "no parcel" and "no public land" need the whole land source or proof that the spot's
// own tile is on the map. What a neighbour tile adds comes later without a new lookup (LANDC).
// bareIn: a street or a gap between lots: nothing there but the deer unit, no county in or near it whose land isn't in (landGap: the one rule), and a lot of the spot's own county from the
// spot's own tile is drawn close by, so that tile is on the map (all of a tile comes at once). It waited for every land tile in view, or 4 s (LAND_FOL). Never off the screen, while the map
// moves, below LOTZ (lots are left out there) or within NEAR_M of the tile's edge (an open MFL point just past it counts for the spot, mflHere).
const BARE_PX=90,bareIn=(lat,lng)=>{try{const cn=countyAt(lat,lng),c=MAN&&MAN.counties.find(x=>x.name===cn&&hasData(x)),p=map.project([lng,lat]),b=map.getContainer();
  return !!c&&p.x>=0&&p.y>=0&&p.x<=b.clientWidth&&p.y<=b.clientHeight&&!map.isMoving()&&map.getZoom()>=LOTZ&&landHits(lat,lng).every(f=>f.layer.id==='hit-dmu'&&!landFar(f))&&!landGap(lat,lng,cn)&&!landEdge(lat,lng,p,nearPx(lat))
    &&map.queryRenderedFeatures([[p.x-BARE_PX,p.y-BARE_PX],[p.x+BARE_PX,p.y+BARE_PX]],{layers:['hit-parcel']}).some(f=>f._z===landZ()&&landHere(f,lat,lng)&&fipsOf((f.properties||{}).pid)===c.fips)}catch(e){return false}};
const landOwn=(lat,lng)=>{try{if(bareIn(lat,lng))return true;const own=f=>f._z===landZ()&&landHere(f,lat,lng);if(map.isMoving()||landWait(lat,lng))return false;
  const l=landHits(lat,lng).filter(f=>f.layer.id==='hit-parcel'&&own(f));return l.length>0&&!landGap(lat,lng,countyAt(lat,lng))}catch(e){return false}};
function landWait(lat,lng){if(!map||map.getZoom()<PZ)return '';const got=landHits(lat,lng),far=got.some(landFar);
  if(!far&&got.every(f=>Number.isInteger(f._z)))return '';
  const q=got.find(f=>f.layer.id==='hit-parcel'),pf=q?fipsOf((q.properties||{}).pid):'',cn=countyAt(lat,lng),C=MAN?MAN.counties.filter(hasData):[],
    st=landState(C.find(c=>c.fips===pf)||C.find(c=>c.name===cn),lat,lng);
  return far?(st==='ok'||st==='none'?'wait':st):st==='ok'||st==='none'?'':st}
// LANDW: the last land block said "still loading" (landAt draws it once more on the next idle). NOHEAL: see landAt.
// LANDC (LY6d): what lies around the spot (MFL points, near parcels) is in a neighbour tile that isn't in yet: drawn again too.
let LANDC=false,LANDW=false,NOHEAL=false,OWNW=null;
// OFF1c: see reprobe (range reads answered again after the map opened without them).
let RANGEBACK=false,PROBING=false;
const AGAIN='<button type="button" class="qbtn" data-reland>Try again</button>',REMAP='<button type="button" class="qbtn" data-remap>Reload the map</button>';
const onLine=()=>typeof navigator==='undefined'||navigator.onLine!==false;
// edge: the spot is in a county that is loaded, within EDGE_KM of county n's line (the ~100 m simplified border, QA MB4).
// box: inside the land cards (landHtml, with a closed area or a parcel there): no title of its own ('warn': a closed card says it), and nothing about the owner, who is said below. 'priv': under a card that says whose permission it takes, so nothing about the land either.
function noDataHtml(n,st,edge,box){const co=`${esc(n)} County`,at=edge?`This spot is at the ${co} line. `:'';if(st==='wait')LANDW=true;
  const [b,s,btn]=st==='offline'?[`${at}${co}’s land data isn’t saved on this device.`,'The map opened without a connection, so it can’t tell what land this is or who owns it. With a signal again, reload the map to see it; save this county before you lose signal.',onLine()?REMAP:'']
    :st==='unsaved'?[`${at}${co}’s land data isn’t downloaded on this device.`,'The map can’t tell what land this is or who owns it until it is. '+(RANGEBACK&&onLine()?'Reload the map to see it, or move':'Move')+' the map to this county, then download it from Save offline in Tools.',RANGEBACK&&onLine()?REMAP:'']
    :st==='slow'?[`${at}${slowLead(esc(n),SLOWALL)}.`,'The map can’t tell what land this is or who owns it. Reload the map to try again.',REMAP]
    :st==='badsave'?[`${at}The ${co} map on this device couldn’t be read here.`,'The map can’t tell what land this is or who owns it. Try again; if it keeps failing, remove this county in Save offline in Tools and save it again once you have a signal.',AGAIN]
    :st==='failed'?[`${at}${co}’s land data didn’t load here.`,'The map can’t tell what land this is or who owns it. Try again; if it keeps failing, check your signal or reload the map.',AGAIN]
    :[edge?`${at}${co}’s land data is still loading.`:'The land data for this spot is still loading.','The map can’t tell what land this is or who owns it yet. Try again in a moment.',AGAIN];
  if(box)return (box==='warn'?`<p class="warn">${b}</p>`:`<div class="lc"><p><strong>${b}</strong></p><p class="sub">${box==='priv'?s.replace(/^.*?what land this is[^.]*\. /,''):s.replace(' or who owns it','')}</p></div>`)+btn;
  return `<h3>Land here</h3><div class="lc"><p><b>${b}</b></p><p class="sub">${s}</p></div>${btn}`}
// One rule for land that isn't in (failed, still loading, not on this device): at a spot in, or within EDGE_KM of, a county whose land isn't in, the
// card gives no land answer: a private parcel or a closed area of that county would be missing, and the spot would read more open than it is
// (counties' tax parcels don't stop at the simplified border). Past every outline: PAST_KM, as far as a county's files reach there (CLIP_PAD, map_data.py).
// landGap: [name, state, at its line] or null; the spot's own county first, then one that failed, then one still loading. A parcel of a county under the spot
// is its data (from the spot's own tile: the next one's copy reaches over the edge). With no parcel there, what lies within NEAR_M counts too (parcelsNear, mflHere), so the next tile's failed read does as well (not with here: that place alone, mflGap).
const PAST_KM=.45,around=(lat,lng)=>{const a=NEAR_M/110574,b=NEAR_M/(111320*Math.cos(lat*Math.PI/180));return [[lat,lng],[lat-a,lng-b],[lat-a,lng+b],[lat+a,lng-b],[lat+a,lng+b]]};
function landGap(lat,lng,cn,here){if(!MAN)return null;const under=landHits(lat,lng).filter(f=>f.layer.id==='hit-parcel'&&(f._x==null||landHere(f,lat,lng))).map(f=>fipsOf((f.properties||{}).pid));let late=null,bad=null;
  for(const c of MAN.counties){if(!hasData(c)||under.includes(c.fips))continue;let st=landState(c,lat,lng);
    if(st==='ok'&&!under.length&&!here)st=around(lat,lng).map(p=>landState(c,...p)).find(s=>s!=='ok'&&s!=='wait')||st;
    if(st==='ok')continue;if(c.name===cn)return [cn,st,false];
    if(!(st==='wait'?late:bad)&&borderKm(lat,lng,n=>n===c.name)<=(cn?EDGE_KM:PAST_KM)){if(st==='wait')late=[c.name,st,true];else bad=[c.name,st,true]}}
  return bad||late}
// "Try again" re-reads the land tiles only when that can change this spot's answer: its tile's read failed (or a county's
// at its line), or the source is loaded but the tile (or that county's part of it) has no mark (the marks and the map are out of step: a tile that was
// mid-load at a retile). Never with no connection (the tiles on the map would be dropped for nothing) unless the county's
// file is on this device and nothing streamed is in view (its failed copy, or an unmarked tile of it without range
// reads, or with them when viewOnDevice()), and never for a failure somewhere else on the map.
function relandRe(lat,lng,here){const cn=countyAt(lat,lng),g=landGap(lat,lng,cn)||(here?null:mflGap(lat,lng,cn));if(!g)return false;const st=g[1],un=st==='wait'&&ovLoaded();if(st==='badsave')return true;
  // !RANGE: no streamed county's tiles are on the map; OFF1c: with range reads, when every county in view is on the device.
  if(un&&PACKS.has(MAN.counties.find(x=>x.name===g[0]).overlays)&&(!RANGE||viewOnDevice()))return true;
  return onLine()&&(st==='failed'||un)}
// OFF1c: every county whose land tiles are in view (its data box meets the view's tiles at the map's tile zoom) is on
// this device and readable (not OVF: an unreadable copy's tiles were streamed), so asking for the land tiles again with
// no connection loses no streamed tile. No answer = no (logged).
function viewOnDevice(){try{const b=map.getBounds(),z=Math.min(TILEZ,Math.floor(map.getZoom())),[x0,y0]=tileXY(b.getWest(),b.getNorth(),z),[x1,y1]=tileXY(b.getEast(),b.getSouth(),z),
    a=tileBox(z,x0,y1),e=tileBox(z,x1,y0),bb=[a[0],a[1],e[2],e[3]];if(!bb.every(Number.isFinite))return false;
    return MAN.counties.every(c=>!hasData(c)||!c.bbox||!meets(c.bbox,bb)||PACKS.has(c.overlays)&&!OVF.has(c.overlays))}catch(e){console.warn('Land map: the view couldn’t be checked for saved counties:',e&&e.name);return false}}
// Only the land source is asked again (new tile URLs: MapLibre asks again for its tiles in view that aren't mid-load,
// so the empty ones it kept go); the base map stays.
function ovRetile(){GEN++;if(map&&map.style){const s=map.getSource('ov');if(s&&s.setTiles)s.setTiles([tileUrl('ov')])}}
// IN3b: the land block failed (a bug or data it can't read): never an answer, and never the text it was still waiting with.
const LANDBAD='<h3>Land here</h3><div class="lc"><p><b>The land here couldn’t be checked.</b></p><p class="sub">The map can’t tell what land this is or who owns it. Tap the spot again, or reload the map.</p></div>';
// Everything that applies at the spot, from the hit layers (so it doesn't depend on which layers are switched on).
// MP2: the map's own water under the tap (a lake, a river; not a pool). Only asked when no land layer and no parcel is there: open water has no tax parcel.
// Only from a tile as fine as the land's (landFar): a coarser one's shore is simplified, so dry land could read as water. WATW: the base map's own tile isn't in
// yet: the card says what holds without it, and landAt draws it once more when that tile comes.
let WATW=false;
const waterAt=p=>map.getLayer('water')?map.queryRenderedFeatures(p,{layers:['water']}):[],
  baseLate=q=>{try{return q.some(landFar)||!map.isSourceLoaded('base')}catch(e){return false}},
  onWater=p=>{const q=waterAt(p),w=q.some(f=>!landFar(f)&&!/^(swimming_pool|fountain)$/.test((f.properties||{}).kind));if(!w&&map.getLayer('water')&&baseLate(q))WATW=true;return w};
// LA3a: land a state grant helped buy (the tiles' `grant` shapes: a yes, nothing else). It still reads as private land. The link to the owner's own rules
// shows only when the owner name this page already has for the parcel (nameOf: never a request) is a land trust on our list (data/grant-owners.json) whose page
// was read in the last 13 months. No name (removed, blank, redacted, not looked up, lookup failed, names off) and any other name: the same card, no link.
function grantOwner(pid){const n=nameOf(pid),s=String(n&&n[0]||'').toUpperCase().replace(/[^A-Z0-9]+/g,' ').split(' ').filter(w=>w&&w!=='THE'&&w!=='AND').join(' ');
  return s?GRANTORS.find(o=>o[0].some(x=>s.startsWith(x)))||null:null}
// The switch: false and that land reads "Private land" again, with no map build (docs/land-map.md, State grant land).
const GRANT_ON=true;
// under = every parcel under the tap: all must be tax-exempt tax parcels, and for the link all of one owner. In a closed area there is no link.
const grantHere=(q,under)=>GRANT_ON&&q.length>0&&under.length>0&&under.every(x=>x.cls==='exempt'&&phKind(x.pid)==='tax'&&!pidKind(x.pid));
// LF1: the link is under the owner's name, which comes after the card; the card says the same for every parcel, whatever the name is.
function grantLink(under){const o=grantOwner(under[0].pid);return o&&todayIso()<=o[2]&&under.every(x=>grantOwner(x.pid)===o)?`<p class="ownlk"><a href="${esc(o[1])}" target="_blank" rel="noopener">The owner’s hunting rules</a></p>`:''}
function grantCard(){
  return stopCard('Bought with state grant money: check the rules first',["DNR records say a state grant helped buy land here. That doesn’t make it open: hunting can be closed, limited or by permit. Treat it as private until the owner, or the owner’s own page, says you can hunt this place. The owner’s rules may be under Land details."])}
// "Zoom in to check exact boundaries." (QA MB3): below LINE_Z a finger covers far more than the pixel that is read (7 m at zoom 13, 53 m at zoom 10), so it stands under the land
// where another kind of land, or none that the tile has, lies within LINE_PX of the tap. landKey: what makes a kind (what its card is written from); a road or water parcel is none, more of the same land isn't another.
const LINE_Z=14,LINE_PX=15,LINE_L=HIT.filter(l=>l!=='hit-dmu');
function landKey(f){const q=f.properties||{},l=f.layer.id,k=l==='hit-parcel'?pidKind(q.pid):'';if(l==='hit-closed')return closedState(q)?'closed '+closedState(q)+' '+q.name:'';if(l==='hit-dnr')return `dnr ${q.ease} ${q.adm} ${q.tt} ${hatchLine(q.name)?q.name:''}`;if(l==='hit-vpa')return 'vpa '+q.prog;if(l==='hit-fed')return `fed ${q.agency} ${q.name}`;
  return l==='hit-cfl'?l+cflRule(q):l!=='hit-parcel'?l:['row','water'].includes(k)?'':`lot ${q.cls||''} ${k==='pub'||k==='rail'?k:''}`}
function lineNear(p,hits,mo,lat,lng,lot,pts){const got=hits.filter(f=>LINE_L.includes(f.layer.id)),r=LINE_PX,box=[[p.x-r,p.y-r],[p.x+r,p.y+r]],here=new Set(got.map(landKey)),own=new Set(got.map(f=>(f.properties||{}).pid)),pt=mo&&!here.has('lot mfl-open '),
    lots=[...here].filter(k=>k.startsWith('lot ')),over=[...here].filter(k=>k&&(lots.length>1||!lots.includes(k))),tr=(a,b)=>{const t=tribalAt(a,b);return t?[t.n,t.k,!!t.h].join():''},t0=tr(lat,lng),mp=NEAR_M/nearPx(lat),near=map.queryRenderedFeatures(box,{layers:LINE_L});
  // An open MFL point: it opens its own lot only, so any other lot is another kind; and one near by that isn't the spot's.
  if(near.some(f=>{const k=landKey(f);return k&&(!here.has(k)||pt&&f.layer.id==='hit-parcel'&&!own.has(f.properties.pid))})||!mo&&map.queryRenderedFeatures(box,{layers:['hit-mfl']}).length)return true;
  // What lies over the lots ends (a layer, or one of two kinds of lots), so does tribal land or the reach of the point that opens the lot; and below LOTZ a place with no lot, as small ones are left out there.
  return [-r,0,r].some(x=>[-r,0,r].some(y=>{if(!x&&!y)return false;const a=lat-y*mp/110574,b=lng+x*mp/(111320*Math.cos(lat*Math.PI/180));if(tr(a,b)!==t0||pt&&!pts.some(f=>mflHere(f,a,b,lot)))return true;
    const g=map.queryRenderedFeatures({x:p.x+x,y:p.y+y},{layers:LINE_L}),ks=g.map(landKey);return over.some(k=>!ks.includes(k))||map.getZoom()<LOTZ&&!g.some(f=>f.layer.id==='hit-parcel')}))}
function landHtml(lat,lng){
  // Outside the counties we have data for (by the county border, and no parcel under the tap): say so, never "no public land".
  // Below PZ, a spot within EDGE_KM of a covered county's border gets "Zoom in closer" instead (QA MB4).
  const cn=countyAt(lat,lng);COUNTY=cn;ASOF=asofOf(cn);
  const uniq=fs=>{const seen=new Set();return fs.map(f=>f.properties||{}).filter(q=>{const k=JSON.stringify(q);if(seen.has(k))return false;seen.add(k);return true})},
    // The closed or restricted areas alone, strictest first and outlined, over the one line (tail) that is all there is to say about the land; '' = none here.
    closedOnly=(q,tail)=>{const z=czOrder(q.filter(x=>closedState(x)));highlight(z.length?{closed:z[0].name}:{});const s=shutSay('',q,lat,lng);return z.length||s?'<h3>Land</h3><div class="land">'+s+z.map(x=>closedCard(x)).join('')+'</div>'+tail:''};
  if(!COVER.has(cn)&&!(map.getZoom()>=PZ&&landHits(lat,lng).some(f=>f.layer.id==='hit-parcel'))
    &&!(map.getZoom()<PZ&&coverKm(lat,lng)<=EDGE_KM)){
    // A refuge can reach over water past every county's outline (Green Bay): its card comes first, read off the spot's own tile; with any
    // land tile in view still on the way, drawn once more (LANDC). A county near by whose land isn't in: landGap.
    let z='';if(map.getZoom()>=PZ){const g=cn?null:landGap(lat,lng,cn),far=landWait(lat,lng),cl=uniq(landHits(lat,lng).filter(f=>f.layer.id==='hit-closed'));
      if(far||!ovLoaded())LANDC=true;if(!far)z=closedOnly(cl,apisHere('',cl,lat,lng)?'':(g?noDataHtml(...g,'warn'):`<p class="warn">${outsideTxt(cn)}</p>`)+`<p class="sub">${PAL}</p>`);
      if(!far&&cl.length&&!tribalAt(lat,lng)&&!landHits(lat,lng).some(f=>f.layer.id==='hit-fed'&&plumIs(f.properties||{})))shutKeep(lat,lng,shutAt(lat,lng,landHits(lat,lng)));
      if(!z&&g){highlight({});return noDataHtml(...g)}}
    if(!z)highlight({});return z||outsideHtml(cn)}
  const closer=`<h3>Land here</h3><p class="sub">Zoom in closer to see the land, deer unit and owner for this spot.</p><button type="button" class="qbtn" data-zoomin><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="M10.5 7.5v6M7.5 10.5h6M15.5 15.5 21 21"/></svg>Zoom in here</button>`;
  if(map.getZoom()<PZ){highlight({});return closer}
  // FT2: only what is on the screen can be read off the map. A spot the map has moved away from (it follows the hunter while
  // this block waits for its tiles) is never judged: an empty answer there would read "No public land here".
  const p=map.project([lng,lat]),bx=map.getContainer();if(p.x<0||p.y<0||p.x>bx.clientWidth||p.y>bx.clientHeight){highlight({});
    return '<h3>Land here</h3><p class="sub">This spot is off the screen now, so its land can’t be checked.</p><button type="button" class="qbtn" data-zoomin>Show this spot</button>'}
  // Nothing below (cards, owner, removal link, highlight) is read off a tile of a lower zoom.
  {const w=landWait(lat,lng);if(w){highlight({});return noDataHtml(cn,w)}}
  const mr=mflPx(lat);
  const got=landHits(lat,lng),
    pts=map.queryRenderedFeatures([[p.x-mr,p.y-mr],[p.x+mr,p.y+mr]],{layers:['hit-mfl']}),
    by=k=>uniq(got.filter(f=>f.layer.id==='hit-'+k)),
    parcel=by('parcel')[0]||null,L=[],h={};
  // OFF1: no parcel under the tap: nothing below but a closed area is said unless the land tile for the spot was read, for this county and any at its line (landGap),
  // and is on the map (nothing there from the spot's own tile, and tiles on their way: an open-lands point near by can be in the next tile, already in).
  // tin: the spot's own tile is in, a late neighbour's or not (bareIn, SPD3).
  const tin=ovLoaded()||!parcel&&bareIn(lat,lng);
  let gap=landGap(lat,lng,cn)||(!parcel&&!tin&&got.every(f=>Number.isInteger(f._z)&&!landHere(f,lat,lng))?[cn,'wait',false]:null);
  // LM8: closed to all hunting for certain (sf), kept for the hours; asked again when what lies around the spot is still on its way.
  // Not on tribal land (with no lot to tell: nowhere on a reservation) or Plum Island, before any early answer below.
  const ta0=tribalAt(lat,lng),own0=by('fed').some(plumIs)||(parcel?tribalLand(ta0,parcel.cls,parcel.pid,by('fed').length>0):!!ta0);let sf=own0?null:shutAt(lat,lng,got);if(own0){if(parcel||!ta0){SHUTS.delete(lat+','+lng);shutKeep(lat,lng,null)}}else if(sf||!gap&&tin)shutKeep(lat,lng,sf);if(sf&&!ovLoaded()&&!sf(todayIso()))LANDC=true;
  if(!parcel){if(landState(MAN&&MAN.counties.find(x=>x.name===cn&&hasData(x)),lat,lng)==='none'){highlight({});return outsideHtml(cn)}
    if(gap)return closedOnly(by('closed'),noDataHtml(...gap,'warn'))||noDataHtml(...gap);
    // Below LOTZ the tiles may leave parcels out, so no parcel there says nothing: never "No parcel here", "No public land here", or a DNR card as open
    // because no private parcel speaks against it (dnrVerdict). A closed or restricted area is always said, with the same line under it, also while
    // other land tiles in view load: it was read off the spot's own tile (landWait, above).
    if(map.getZoom()<LOTZ){const ok=ovLoaded();return closedOnly(by('closed'),closer.replace(/^.*?class="sub"/,'<p class="warn"'))||(ok?closer:noDataHtml(cn,'wait'))}}
  // The tap's county (removal email, public owner, as-of dates): the parcel's own county (STATEID starts with its FIPS
  // code), else the county outline under the tap. Taps work across county lines.
  {const pc=MAN&&parcel&&MAN.counties.find(x=>x.fips===fipsOf(parcel.pid));if(pc){COUNTY=pc.name;ASOF=asofOf(pc.name)}}
  const cls=parcel&&parcel.cls,ta=tribalAt(lat,lng),trl=!!parcel&&tribalLand(ta,cls,parcel.pid,by('fed').length>0),yr=String((ASOF||{}).dnr||'').slice(0,4)||'current';
  const dmu=by('dmu').map(q=>card(`<span class="vh">Deer unit </span>${esc(val(q.unit)?q.unit:q.name||'?')}`,[val(q.zone)?esc(q.zone):'',val(q.metro)?'Metro sub-unit: '+esc(q.metro):''])).join('');
  // Closed / restricted areas first (above the DNR land card), then the DNR parcel with its hunting access line.
  // On Eagle and Gull the marten card isn't shown: its "Hunting isn't closed by this area" would stand under "No hunting here".
  const bird=apisHere(parcel?cls||'none':'',by('closed'),lat,lng);
  let cz='';const after=[];for(const q of czOrder(by('closed'))){if(!closedState(q)){if(!(bird&&apisMar(q)))after.push(closedCard(q));continue}if(h.closed==null)h.closed=q.name;L.push(closedCard(q));const k=closedState(q);if(CZ_RANK[k]>CZ_RANK[cz])cz=k}
  {const s=shutSay(parcel?cls||'none':'',by('closed'),lat,lng);if(s){L.unshift(s);cz='no'}}
  // A closed or restricted area says nothing about whose land it is: the parcel's own card (private: ask) still follows its card (nc: how many of those), and a
  // card that reads as an invitation (open MFL, public access, trust land) says the closed line first (lim).
  const nc=L.length,lim=(t,ls)=>cz?stopCard(t,[warnTxt(esc(CZ_LINE[cz])),...ls]):card(t,ls);
  const shutL=L.join('');
  // PL4a: the parcels under the tap (by: in the panel's order), within NEAR_M of it, and whether the source is loaded; the
  // MFL lines first, so a DNR card points to the MFL card only when it's shown.
  // MW1: parcels can lie on each other (a house lot on a big MFL parcel) and the drawing order says nothing: "likely open" only when every real one
  // under the tap is open, by the tax roll or by its own DNR point. A road, water or gap shape isn't one; a lot with no county number is.
  const real=by('parcel').filter(x=>!['gap','row','water'].includes(phKind(x.pid))||pidKind(x.pid)==='nocode'),ptsOf=x=>pts.filter(f=>mflHere(f,lat,lng,x));
  const mh=[...new Set((real.length?real:[parcel]).flatMap(ptsOf))],mp=mflLines(mh,f=>mflM(f,lat,lng));
  const dn=by('dnr'),cf=by('cfl'),under=by('parcel'),pv=dn.length||cf.length?parcelEvidence(p,lat,lng,under.some(x=>phKind(x.pid)==='tax')):null;
  // LA1: the DNR's list says open, the tax roll says closed (any parcel under the tap): the card says they disagree, never "likely open".
  const shut=under.some(x=>x.cls==='mfl-closed'),dis=mp.length>0&&shut,
    mo=!shut&&(real.length?real.every(x=>x.cls==='mfl-open'||ptsOf(x).length>0):cls==='mfl-open'||mp.length>0);
  // A point left out by mflHere because a county is missing there: with no parcel no answer; on a parcel the cards stay (without that point) and that county is named under them.
  const mgap=gap||mo||shut||trl?null:mflGap(lat,lng,cn);if(mgap&&!parcel)return closedOnly(by('closed'),noDataHtml(...mgap,'warn'))||noDataHtml(...mgap);
  {const r=mr;if(landEdge(lat,lng,p,r)&&(!ovLoaded()||map.queryRenderedFeatures([[p.x-r,p.y-r],[p.x+r,p.y+r]],{layers:[...HIT,'hit-mfl']}).some(landFar)))LANDC=true}
  for(const q of by('dnr')){if(h.dnr==null)h.dnr=q.code;L.push(dnrCard(q,cz,dnrVerdict(q,under,pv.near,pv.ok,mo)))}
  const bc=by('bcpl');if(bc.length&&bc[0].n!=null)h.bcpl=bc[0].n;
  if(bc.length)L.push(lim('State trust land (BCPL)',['Managed by the Board of Commissioners of Public Lands. Check access and posted rules before you hunt. <a href="https://bcpl.wisconsin.gov/" target="_blank" rel="noopener">BCPL</a>']));
  for(const q of cf){if(h.cfl==null)h.cfl=q.name;L.push(cflCard(q,cz,dnrVerdict(q,under,pv.near,pv.ok,mo,CFL_AGREE)))}
  for(const q of by('fed')){if(h.fed==null)h.fed=q.name;
    L.push(lim(`Federal land: ${esc(val(q.name)?tc(q.name):'federal property')}`,[plumIs(q)?PLUM:'Federal rules for this unit apply.',FED[q.agency]?esc(FED[q.agency]):'',fedUnit(q)?'Unit: '+esc(fedUnit(q)):'']))}
  for(const q of by('vpa')){const thap=q.prog==='THP',rec=val(q.rec)?String(q.rec).replace(/\*/g,''):'';if(h.vpa==null)h.vpa=q.rec;
    L.push(lim(thap?'THAP: turkey only':'VPA (rules per property)',[thap?'Turkey Hunter Access Program: turkey hunting only, rules per property.':'Voluntary Public Access: rules vary by property.',
      rec?`${thap?'THAP':'VPA'} property ${esc(rec)}`+(acres(q.acres)?' · '+acres(q.acres):''):'',
      "See the DNR page; don’t contact the landowner.",
      (/^https:\/\/widnr\.widen\.net\//.test(String(q.map||''))?`<a href="${esc(q.map)}" target="_blank" rel="noopener">Property map (DNR)</a> · `:'')+
      (thap?'<a href="https://dnr.wisconsin.gov/topic/lands/thap" target="_blank" rel="noopener">THAP rules (DNR)</a>':'<a href="https://dnr.wisconsin.gov/topic/Lands/VPA" target="_blank" rel="noopener">VPA rules (DNR)</a>')]))}
  // LM8: DNR land by its own access code: owned, a plain no-hunting code (EASE) or a fish hatchery by its name (hatchLine), the tax map agrees, no other layer there, and the same all around. Not a state park (its code says less than the park's
  // hunting map), an easement (the owner can hunt there) or a rearing station. Tribal land and Plum Island have rules of their own beside the closed area's.
  if(!own0&&!nc&&dn.length&&!mo&&![bc,cf,by('fed'),by('vpa')].some(x=>x.length)&&dn.every(q=>codeShut(q)&&dnrVerdict(q,under,pv.near,pv.ok,mo)===false)){const r=Math.max(nearPx(lat),map.getZoom()<LINE_Z?LINE_PX:0);
    if([0,1,2,3,4,5,6,7].every(i=>{const l=map.queryRenderedFeatures({x:p.x+r*Math.cos(i*Math.PI/4),y:p.y+r*Math.sin(i*Math.PI/4)},{layers:['hit-dnr']});return l.length&&l.every(f=>codeShut(f.properties||{}))}))shutKeep(lat,lng,sf=Object.assign(()=>true,{m:NEAR_M}))}
  const sh=shutCard(lat,lng);
  // MFL: "likely open" when the tax roll says open (AUXCLASS W5/W7) or a DNR open-lands point is at the spot. Never labelled plain open.
  let mshut='';
  if(mo){
    L.push(lim(`Likely open MFL land (DNR ${esc(yr)} list)`,[`On foot only: ${MFL_RULES}.`,under.some(x=>phKind(x.pid)==='row')?'On a road right-of-way here. Road shooting rules apply; check posted signs before you hunt.':'',...mp,
      'Check the DNR list each year: open status can change. <a href="https://dnr.wisconsin.gov/topic/forestlandowners/opentopublicapp" target="_blank" rel="noopener">DNR open MFL lands</a>']))}
  else if(dis){const part=mh.every(f=>(f.properties||{}).access==='B');L.push(mshut=stopCard(`MFL land: the two official lists ${part?'may ':''}disagree`,[`The county tax roll says this land is closed to the public. The DNR’s ${esc(yr)} list shows ${part?'only part of this order':'it'} as open.`,
    'Treat it as closed: get the owner’s permission, or ask the DNR first. <a href="https://dnr.wisconsin.gov/topic/forestlandowners/opentopublicapp" target="_blank" rel="noopener">DNR open MFL lands</a>']))}
  else if(shut)L.push(mshut=card('MFL land closed to the public',["On the tax roll as closed Managed Forest Law land: you need the owner’s permission."]));
  const pk=pidKind(parcel&&parcel.pid);
  if(L.length===nc&&parcel&&pk&&!trl&&!((pk==='nocode'||pk==='pub')&&publicOwner(cls)))L.push(pk==='rail'?card('Railroad (private)',["Railroad property, not public hunting land. Stay off the tracks; ask the railroad’s permission."]):
    pk==='pub'?card('Listed as public land (not a tax parcel)',['Not on a DNR public-land layer here: check who manages it before you hunt.']):pk==='nocode'?card('Parcel without a county tax number',["Not on any public-land layer of this map. Treat it as private: ask the owner’s permission before you hunt."]):
    card(pk==='row'?'Road right-of-way':'Water',[pk==='row'?"Not public hunting land. Road shooting rules apply; ask the neighboring owner’s permission.":'Not on any public-land layer of this map. Check access before you hunt.']));
  if(trl)L.unshift(tribalCard(ta.n));
  // gl: the parcels of a state grant card, for the link in the owner block; not in a closed area, nor without a land answer (gap), nor where a reservation's note takes the card's place.
  let priv=false,gl=null;
  const ap=L.length===nc?apisIs(parcel?cls||'none':'',by('closed'),lat,lng):'';if(ap){if(ap==='open')L.push(apisCard(cz))}
  else if(L.length===nc&&parcel){const tr={state:'State-owned land (tax roll)',county:'County-owned land (tax roll)',fed:'Federal land (tax roll)',cfl:'County forest (tax roll)'}[cls];
    L.push(tr?card(tr,['Not on a DNR public-land layer here: check who manages it before you hunt.']):grantHere(by('grant'),under)?(gl=under,grantCard()):stopCard('Private land',["Ask the owner’s permission before you hunt here."]));priv=!tr}
  let own;
  if(parcel){const pid=val(parcel.pid)?String(parcel.pid):'';own=ownerHtml(pid,cls,trl,gap||cz||ta&&ta.k==='r'&&!ta.h?null:gl);
    // The same for the same-owner shape: until its own tile is in, the tax parcel is outlined, then the shape (OWNW, landAt).
    // LY6d: a coarser shape still drawn with the source loaded is the same wait (no frame since its tiles came in).
    const oq=()=>!trl&&map.getLayer('hit-own')?map.queryRenderedFeatures(map.project([lng,lat]),{layers:['hit-own']}):[],os=()=>oq().filter(f=>!landFar(f)),oin=()=>{const q=oq();return q.some(f=>!landFar(f))||ownLoaded()&&!q.length},o0=os();tapHL(h,pid,o0);
    if(!trl&&!oin())OWNW=[()=>{const o=os();if(o.length){delete h.parcel;tapHL(h,pid,o);highlight(h)}},oin]}
  // OFF1: "No parcel here" only from a loaded overlay source, or with the spot's own tile on the map (tin): a tile still on its way to the map answers nothing.
  else own=tin?`<h3>Owner</h3><p class="sub">No parcel here in the ${esc(COUNTY)} County parcel map.</p>`
    :(LANDW=true,'<h3>Owner</h3><p class="sub">The parcel map for this spot is still loading.</p>');
  const near=map.getZoom()<LINE_Z&&lineNear(p,got,mo,lat,lng,parcel,pts)?'<p class="warn">Zoom in to check exact boundaries.</p><button type="button" class="qbtn" data-zoomin><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="M10.5 7.5v6M7.5 10.5h6M15.5 15.5 21 21"/></svg>Zoom in here</button>':'';
  const landOut=l=>(dmu?`<h3>Deer unit</h3>${dmu}`:'')+`<h3>Land</h3><div class="land">${l}${after.map(x=>sh?plainCard(x):x).join('')}</div>`+near+own+disclaimer();
  // A parcel there, but a county's land isn't in (landGap): the closed areas, then that, then the owner; nothing about the land itself (nor "Hunting isn’t closed by this area": another one could be missing), and no kind counted.
  if(gap){for(const k in h)if(!['closed','own','parcel'].includes(k))delete h[k];highlight(h);after.length=0;
    // The cards that only ask for permission stay said where the spot lies in a county that is in: its closed areas are all in that file (cut at the same outline), and a
    // parcel of the county that is missing can only ask for permission too. Not in the missing county's outline on a neighbor's parcel: a refuge there would be missing.
    const C=MAN.counties.find(x=>x.name===cn),res=!trl&&ta&&ta.k==='r'&&!ta.h,pc=!C||!hasData(C)||!gap[2]?'':trl?tribalCard(ta.n):mshut?mshut+(res?resCard(ta.n,false):'')
      :priv&&!grantHere(by('grant'),under)?res?resCard(ta.n,cls==='exempt'?'exempt':true):L[L.length-1]:'';
    return landOut(shutL+(sh?plainCard(pc):pc)+noDataHtml(...gap,pc?'priv':true))}
  // OFF1: nothing at all here while the overlay source is loading: no answer yet.
  if(!L.length&&!parcel&&!tin){highlight({});return noDataHtml(cn,'wait')}
  highlight(h);
  // The kind of land, for the map-check-<kind> count (AN2): one of LAND_KINDS only, never the parcel or its owner.
  LANDK=trl?'tribal':by('dnr').length||bc.length||cls==='state'?'public-dnr':by('cfl').length||cls==='cfl'?'county-forest'
    :by('fed').length||cls==='fed'?'federal':mo?'mfl-open':by('vpa').length?'vpa':priv||shut?'private':'unknown';
  // No public layer and no parcel here: never reads as public.
  if(!L.length)L.push(onWater(p)?card('Water',["The map shows water here, but not who can use it. Check access and the rules for this water before you hunt. The shore can be private: ask the owner first."]):card('No public land here',["Not on any public-land layer of this map. Treat it as private: ask the owner’s permission before you hunt."]));
  // Inside a reservation but not tribal land (TL1): the note; on a private parcel it takes the "Private land" card's place.
  if(!trl&&ta&&ta.k==='r'&&!ta.h){if(priv)L[L.length-1]=resCard(ta.n,cls==='exempt'?'exempt':true);else L.push(resCard(ta.n,false))}
  if(sh)L.forEach((x,i)=>{if(i>=nc)L[i]=plainCard(x)});
  if(mgap)LANDK=null;return landOut(L.join('')+(mgap?noDataHtml(...mgap,'priv'):''));
}
// HTM0: the land block as it was written last (landAt, ownPut).
let HTM0='';const READING='<p class="sub">Reading the land data for this spot…</p>';
let landTok=0;
// PLAIN (FT1): the map drawn with no map data (plainMap).
let PLAIN=false;
// The zoom range of both maps (the land map and the plain one).
const MAPZ={minZoom:7.5,maxZoom:17};
// null until landHtml reaches the land cards (outside the covered counties or below PZ nothing is counted).
let LANDK=null;
// The fixed land kinds a spot's details count under (AN2, map-check-<kind>; tools/check.py matches privacy.html).
const LAND_KINDS=['public-dnr','county-forest','federal','tribal','private','mfl-open','vpa','unknown'];
// Footer as-of line (m22 F1): with 72 counties the per-county list was 1,900 px tall at 390 px. Group equal dates: the
// most common parcels / DNR date is named once, only the counties that differ are listed. If no two counties share all
// For a single county it keeps the per-county form (so the county is named).
const cnames=l=>l.length===1?l[0]+' County':l.slice(0,-1).join(', ')+' and '+l[l.length-1]+' counties';
function asofLine(have){const A=c=>c.asof||{},pv=c=>[A(c).parcels_release||'',A(c).parcels||'?'],dv=c=>A(c).dnr||'?';
  if(have.length<2)
    return 'Land data as of: '+have.map(c=>{const a=A(c);return `${c.name} County parcels ${a.parcels_release||''} (${a.parcels||'?'}), DNR layers ${a.dnr||'?'}`}).join('; ')+'. ';
  const grp=f=>{const m=new Map();for(const c of have){const k=JSON.stringify(f(c));if(!m.has(k))m.set(k,[]);m.get(k).push(c.name)}
    return [...m].map(([k,n])=>[JSON.parse(k),n]).sort((x,y)=>y[1].length-x[1].length)};
  const P=grp(pv),D=grp(dv),[r0,d0]=P[0][0],w=(...x)=>x.filter(Boolean).join(' ');
  return `Land data as of: ${w('parcels',r0)} (${d0}`+P.slice(1).map(([[r,d],n])=>'; '+w(cnames(n),r===r0?'':r,d)).join('')+`), DNR layers ${D[0][0]}`+
    (D.length>1?' ('+D.slice(1).map(([d,n])=>`${cnames(n)} ${d}`).join('; ')+')':'')+'. '}
const asofOf=n=>((MAN&&MAN.counties.find(x=>x.name===n&&hasData(x)))||{}).asof||{};
// The county FIPS of the parcel under a spot ('' below PZ or with no parcel): its names file is loaded before the panel is drawn.
const parcelAt=(lat,lng)=>{if(map.getZoom()<PZ)return {};const q=landHits(lat,lng).find(f=>f.layer.id==='hit-parcel');return q?q.properties||{}:{}};
const pidAt=(lat,lng)=>{const v=parcelAt(lat,lng).pid;return val(v)?String(v):''};
const fipsAt=(lat,lng)=>fipsOf(pidAt(lat,lng));
// quiet (FT1): a saved spot. Its owner is not looked up (nobody tapped the parcel: "Tap the parcel on the map…", or a name
// this page already has) and its kind of land is not counted. mine: from the phone's location; as quiet, and held (gpsHold).
// landIn (LY6 review): the land layers' own tiles (ov, and own where there is one) are in and the map is still. Idle and areTilesLoaded
// wait for every source, so slow photos or elevation held up every tap and owner label. Asked on 'render' only: by then the
// frame has given the sources the current view, so tiles of the view before never count.
// landIdle (FT2): on the next frame with the land in, or on idle; after LAND_FOL at the latest (following keeps the map moving,
// and a land tile can hang). The spot's own tile may not be in then: landWait and landHtml say "still loading", never an answer
// from a missing tile or from the coarser one drawn in its place. need: not before the overlay source has loaded (the one
// redraw of a "still loading" block is not used up while its tiles are on the way), or, a function, not before it says so.
// soon (LY6e): a frame where it says yes will do as well (landAt's first run: landOwn, so a late neighbour tile isn't waited for).
const LAND_FOL=4e3;
const landIn=()=>{try{return !map.isMoving()&&ovLoaded()&&ownLoaded()}catch(e){return false}};
const landIdle=(f,need,soon)=>{let d=false;const tok=landTok,nf=typeof need==='function',g=()=>{if(!d){d=true;map.off('render',c);f()}},c=()=>{if(tok!==landTok)map.off('render',c);else if(nf?!map.isMoving()&&need():landIn()||soon&&soon())g()},
  w=()=>setTimeout(()=>{if(d||tok!==landTok)return;if(need&&!(nf?need():ovLoaded()))w();else g()},LAND_FOL);map.once('idle',g);map.on('render',c);map.triggerRepaint();w()};
// The owner labels' idle work once per view while photos or elevation still load (Map keeps idle alone): the same calls, so
// the same gate (napiLabels: following, the phone's own spot, zoom, limits), and idle asks for nothing they already asked.
// FT5: while the map turns with the hunter there is a view every 300 ms, so then at most every 2 s.
let LBLDUE=true,LBLAT=0;
function landLabels(){if(AHEAD&&LBLDUE){if(Date.now()-LBLAT<2e3)return;if(landIn())LBLAT=Date.now()}if(!styleOn())return;if(!landIn())LBLDUE=true;else if(LBLDUE){LBLDUE=false;namesInView();refreshLabels()}}
// LY6d: write the land block again with what is open and focused in it kept (found again by its words).
function landKeep(l,h){const all=k=>[...l.querySelectorAll(k)],tx=e=>e.textContent,op=all('details').filter(d=>d.open).map(d=>tx(d.querySelector('summary'))),a=document.activeElement,f=a&&a!==l&&l.contains(a)?tx(a):null;l.innerHTML=h;
  for(const d of all('details'))if(op.includes(tx(d.querySelector('summary'))))d.open=true;
  if(f!==null){const e=all('a,button,summary').find(x=>tx(x)===f);if(e)e.focus({preventScroll:true});else landFocus()}}
// LTAP: the card as the hunter opened it, for the redraw of a repaired tile (heal, landHeal): own (the phone's place, a saved or sent spot) and the parcels asked for (asked) and answered (got: an answer that ran out since isn't a failure). It holds while landTok
// is its own number, so a new card, a closed one and one that broke all end it. The redraw is the same tap: it asks for nothing itself, but a lookup that is out keeps its second try, and its end is said.
let LTAP=null;
// LM8: the day turned with the card open (midnight, or the hours went on to tomorrow), and the land's answer with it: the block is read again, as in landHeal: it asks for no owner.
// Only while the spot can be read (as late, below): off the screen, zoomed out or with its tiles on the way the good answer stays, and the next minute tries again; nor where small lots are left out (LOTZ) and the card was read closer, or with another lot there than on the card (LANDIN: its lot, its zoom). LANDNO: the place whose card, as it stands, dropped
// "ask first"; until it is read again its hours stay plain (nearOn, hours.js).
let LANDDAY='',LANDNO='',LANDIN=['',0];const landDay=()=>{if(!LANDDAY||!lastShow||!$('land'))return;const [a,b]=lastShow;if(LANDDAY!==todayIso()+shutCard(a,b)&&landSeen(a,b)&&(map.getZoom()>=LOTZ||LANDIN[1]<LOTZ)&&pidAt(a,b)===LANDIN[0]&&ovLoaded()&&map.loaded()&&map.areTilesLoaded())landAt(a,b,false,true,true)};
function landAt(lat,lng,mine,quiet,heal){const tap=heal&&LTAP&&LTAP.tok===landTok?LTAP:{own:!!(mine||quiet),asked:new Set(),got:new Set()},tok=tap.tok=++landTok;LTAP=tap;LANDDAY='';if(!map||!$('land'))return;if(PLAIN){$('land').innerHTML=plainLand(lat,lng);return}
  // OFF1: a "still loading" block (LANDW) drawn while the overlay source is still loading is done once more on the next
  // idle, when the tile has arrived: the whole run (the owner lookup needs the parcel that is there now), once (again), and
  // the spot is counted once (counted). Still loading with the source loaded means the tile is on the map without a
  // current mark (mid-load at a retile): nothing more is coming by itself, so the land tiles are asked for again first
  // (ovRetile, when relandRe allows it: not for a streamed county with no connection), once per tap (healed), whether or
  // not the redraw above already ran. NOHEAL: Try again has just re-read the tiles itself, so its landAt doesn't.
  // LY6 review: while landWait says so, no owner is looked up and nothing is judged; the redraw comes with the spot's own tile
  // (each time a zoom puts a coarser tile there again).
  // LY6d: the tiles can come in while the page draws no frames (a hidden tab, a locked phone); the coarser tile goes only
  // with the next frame. So with the source loaded and a coarser shape still there, the next 'render' runs it once more
  // (fr: that run); still there then, nothing more is coming by itself, as above. Waiting for a coarser tile to go doesn't
  // use up the one redraw (again). LANDC alone draws once more (once per frame wait: edge) without a new owner lookup: the
  // spot's own parcel is already the right one. That answer is complete, so it stays as it is when the view can't add to it
  // (late: the spot off the screen, below PZ, land tiles loading again, a coarser tile there again, or another parcel than the one looked up, PID0),
  // and it is written again only when the text differs (HTM0), with what is open and focused in it kept (landKeep).
  // LF1: the land first, the owner's name after. The card is written as soon as the spot's land is in; then the parcel on it is looked up (napiTap) and only
  // its owner line is written again (ownPut). A parcel is asked for once a tap (asked), whatever comes of it, also when the block is run again (LANDW: a county at the line
  // still loading); a second one only when a later run draws another parcel, and a third never. Never for the phone's own place or a saved spot, and a redraw (late) asks nothing.
  // A refused lookup keeps its second try (on) while the block is read again, not once it shows another parcel or is gone.
  // That the parcel is being looked up is a state ownerOf reads (napiWait), set before the card is written.
  let again=false,edge=false,counted=false,healed=NOHEAL;NOHEAL=false;HTM0='';let PID0='',wet=false;const own=mine||quiet,asked=tap.asked;
  // PL4a: tiles can start loading again during the owner lookup; draw once the overlay source is loaded (once).
  const late=fr=>{if(tok!==landTok||!$('land')||map.getZoom()<PZ)return;const p=map.project([lng,lat]),b=map.getContainer();
    if(p.x>=0&&p.y>=0&&p.x<=b.clientWidth&&p.y<=b.clientHeight&&ovLoaded()&&!landWait(lat,lng)&&pidAt(lat,lng)===PID0)draw(fr,true)};
  const draw=(fr,lt)=>{if(tok!==landTok||!$('land'))return;LANDK=null;LANDC=LANDW=WATW=false;OWNW=OWNB=null;let htm;try{htm=landHtml(lat,lng)}catch(e){console.error('Land block',e);htm=LANDBAD;LANDK=null;LANDC=LANDW=WATW=false;OWNW=OWNB=null;try{highlight({})}catch(x){}}
    if(!lt)$('land').innerHTML=htm;else if(htm!==HTM0)landKeep($('land'),htm);HTM0=htm;{const c=shutCard(lat,lng);LANDDAY=todayIso()+c;LANDNO=c?lat+','+lng:'';LANDIN=[pidAt(lat,lng),map.getZoom()]}nearSync();
    if(!counted){if(!mine&&!quiet&&LAND_KINDS.includes(LANDK))countEv('map-check-'+LANDK,'Map spot details: '+LANDK);counted=LAND_KINDS.includes(LANDK)}
    if(OWNW){const h=OWNW;OWNW=null;landIdle(()=>{if(tok===landTok)h[0]()},h[1])}
    if(WATW&&!wet){wet=true;landIdle(()=>late(),()=>{try{return ovLoaded()&&!baseLate(waterAt(map.project([lng,lat])))}catch(e){return false}})}
    if(LANDW||LANDC){const far=landWait(lat,lng)==='wait',ov=ovLoaded(),go=LANDW?run:late;if(ov&&(far?!fr:LANDC&&!edge)){if(!far)edge=true;map.once('render',()=>go(true));map.triggerRepaint()}
      else if(ov){if(LANDW&&!healed&&relandRe(lat,lng)){healed=true;ovRetile();landIdle(()=>run())}}
      else if(!again||far){if(!far)again=true;landIdle(()=>go(),far?()=>ovLoaded()||!landWait(lat,lng):true)}}};
  const run=async fr=>{if(tok!==landTok||!$('land'))return;if(!heal)NAPI.mine=!!own;if(mine)gpsHold(lng,lat);if(landWait(lat,lng)){draw(fr===true);return}const f=fipsAt(lat,lng);if(!NAPI.on&&f&&!NAMES.has(f))await ensureNames(f);
    // Wait for the overlay source (not every source: base tiles can be slow; and not with the spot's own tiles in, landOwn), at
    // most LOAD_WAIT; landHtml then judges what's there.
    if(tok!==landTok||!$('land'))return;if(ovLoaded()||landOwn(lat,lng))return end();if(!own||!$('land').textContent)$('land').innerHTML=READING;
    let done=false,tm=0;const go=()=>{if(done)return;done=true;map.off('sourcedata',chk);clearTimeout(tm);end()},chk=()=>{if(ovLoaded())go()};map.on('sourcedata',chk);tm=setTimeout(go,LOAD_WAIT)};
  const end=async()=>{if(tok!==landTok||!$('land'))return;const pid=PID0=pidAt(lat,lng),cls=parcelAt(lat,lng).cls,ask=!napiHave(pid,lat,lng,cls)&&!own&&!asked.has(pid)&&asked.size<2,on=()=>tap.tok===landTok&&!!$('land')&&(!OWNB||OWNB.pid===pid);
    if(heal)NAPI.mine=tap.own||!napiKnown(pid)&&(!asked.has(pid)||tap.got.has(pid));
    if(ask)napiWait(pid,true);try{draw();if(ask&&OWNB&&on()){asked.add(pid);await napiTap(pid,lat,lng,false,cls,on)}}finally{if(ask){if(napiKnown(pid))tap.got.add(pid);napiWait(pid,false)}}};
  if(map.loaded()&&map.areTilesLoaded())run();else{$('land').innerHTML=READING;landIdle(run,false,()=>landOwn(lat,lng))}}
// OFF1c: after Try again the focus stays in the land block (#land, which landAt fills in) instead of falling to <body>,
// unless it has gone to another control meanwhile.
function landFocus(){const l=$('lead')||$('land'),a=document.activeElement;if(!l||a&&a!==document.body&&a!==l)return;l.tabIndex=-1;l.focus({preventScroll:true})}
// MP1: the card's first lines (#lead): the land cards, or the one answer there is ("Zoom in closer…", "isn't downloaded", "Reading the land data…"), as landHtml
// wrote them in #land, word for word; there they are then not shown a second time (.led); Deer unit, Owner and the notices stay in Land details, and "Zoom in to check exact boundaries" comes along to the first lines. A picture says what kind of
// answer it is: the tick only where today's card itself reads as open (DNR land, county forest; not a state park, open in parts) and no card here is a warning; the warning
// one also where a card without the warning colors asks for permission. For a place with no name of its own the
// card's title is the land's ("Coon Fork County Forest", "Private land"). Runs after every write in the panel (the observer), so no caller can forget it.
const LEADI={open:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M8 12.3l2.8 2.7L16 9.5',stop:'M12 3 2.5 20h19zM12 10v4.5M12 17.3v.1',info:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 11v6M12 7.5v.1'};
// The words under "Land details": what is in it. Written only when they change (the observer sees this write too).
function landSub(l){const n=$('landsub');if(!n)return;const u=l.querySelector('h3+.lc b'),o=l.querySelector(':scope>h3+p'),t=(l.classList.contains('all')||!o?['More hours','coordinates']:[u&&u.textContent,'owner','parcel']).filter(Boolean).join(', ').replace(/^./,c=>c.toUpperCase());if(n.textContent!==t)n.textContent=t}
function landLead(){const l=$('land'),d=$('lead');if(!l||!d)return;const box=l.querySelector('.land'),old=SPOTLV&&SPOTLV.near==='old'?`<p class="ld"><b>${oldSay(SPOTLV)}</b></p>`:'',h=old+(box?box.innerHTML+[...l.querySelectorAll(':scope>.warn,:scope>.warn+.qbtn')].map(x=>x.outerHTML).join(''):l.innerHTML);l.classList.toggle('led',!!box);l.classList.toggle('all',!box);landSub(l);
  if(d.src===h)return;d.src=h;const a=document.activeElement,f=a&&d.contains(a)?a.textContent:null;d.innerHTML=h;
  const cs=[...d.querySelectorAll('.lc')],stop=cs.some(c=>c.classList.contains('stop')),b=cs.length&&cs[0].querySelector('b'),t=b?b.textContent:'',ask=/permission|ask the owner/i.test(d.textContent),open=!!box&&!stop&&!ask&&/^(DNR land: |County forest$)/.test(t)&&!/State park:|No (?:entry or )?hunting/.test(d.textContent);
  d.className=box?open?'open':stop||ask?'stop':'info':cs.length?'info':'';if(d.className)d.insertAdjacentHTML('afterbegin',mkSvg(LEADI[d.className]));
  // The title goes back to what it was when a redraw has no land to name any more (landGap): never "DNR land near…" over a card that can't tell.
  if(d.was&&!(b&&box)){const [q,x,p,y,now]=d.was;d.was=null;if(q.textContent===now){q.textContent=x;if(p)p.innerHTML=y}}
  if(b&&box&&lastShow&&!MKSEL&&['','cross-hair','CWD station',TYPED].includes(lastShow[2])){const m=/^(DNR land|Federal land|Tribal land|Closed or restricted area): (.+)$/.exec(t),pv=m&&m[1][0]==='C'&&cs.some(c=>/^(?:Private land|Bought with state grant money|MFL land|Railroad \(private\)|Inside the .* reservationPrivate land)/.test(c.textContent))?' on private land':'',n=t==='County forest'&&!stop&&cs[0].children[2],cf=n&&!n.children.length?n.textContent:'',nr=PLACES[nearest(lastShow[0],-lastShow[1])][0],q=$('sph').querySelector('h2'),p=$('sph').querySelector('p');
    if(q){d.was=d.was&&d.was[0]===q?d.was:[q,q.textContent,p,p&&p.innerHTML];q.textContent=d.was[4]=cf||(m?m[2]:t)}if(p)p.textContent=`${m?m[1]+pv+' near':cf?'County forest near':'Near'} ${nr}, Zone ${zoneFor(-lastShow[1])}`;
    // A closed area's card, or a closed Apostle island's, whose name is the title now: the name isn't shown again (screen readers still get it), and the answer leads in bold, as the card's own first
    // sentence says it; a restricted area whose text starts with its rule gets "Hunting restricted here" over it. An area that only says "check the rules" (ENTRY) has no answer to lead with and stays as it is.
    // A DNR card that warns (a fish hatchery, a road, a rule to check) doesn't repeat its name either: its warning comes first.
    // The full stop is for screen readers: "No hunting here. No public entry."
    const dn=!!m&&m[1][0]==='D'&&cs[0].classList.contains('stop'),c1=q&&m&&(dn||/^[CF]/.test(m[1]))&&cs[0].classList.contains('stop')&&cs[0].children[1],y1=c1?c1.innerHTML.replace(/^<span class="no">(.*)<\/span>$/,'$1'):'',
      v1=/^((?:No hunting(?: or trapping)? (?:here|on this land)|No entry or hunting here|Hunting restricted here|Closed to hunting and trapping all year)\b[^.]*)\. ?(.*)$/.exec(y1)||(c1&&m[1][0]==='C'&&!Object.values(ENTRY).includes(y1)?['','Hunting restricted here',y1]:null);
    if(v1)c1.innerHTML=`<b>${v1[1]}<span class="vh">.</span></b>`+(v1[2]?` <span class="rl">${v1[2]}</span>`:'');if(!m||!stop||v1||q&&dn)b.parentNode.className='vh';if(cf)n.className='vh';
    // The cards after it on the same place (a second closed area, the DNR's own card, the refuge a closed part is of) say what they are; the name is the title's (screen readers still get it).
    const bare=x=>x.replace(/, closed part$/,'').toLowerCase();if(q&&m)for(const c of cs.slice(1)){const x=c.querySelector('b'),y=x&&/^(DNR land|Federal land|Closed or restricted area): (.+)$/.exec(x.textContent);if(y&&bare(y[2])===bare(m[2]))x.innerHTML=x.innerHTML.replace(/: .+$/,'<span class="vh">$&</span>')}}
  // Only with the tick (no warning, no other card that asks for permission): "Open to hunting" in bold, the rest of the card's sentence right under it in the same line of the card, every word kept.
  const v=open&&cs[0].children[1],s=v&&/^(Open to hunting) (under .*)$/.exec(v.innerHTML);if(s)v.innerHTML=`<b>${s[1]}</b> <span class="rl">${s[2]}</span>`;
  if(f!==null){const e=[...d.querySelectorAll('a,button')].find(x=>x.textContent===f);if(e)e.focus({preventScroll:true});else landFocus()}fitSheet();svLate()}
new MutationObserver(landLead).observe($('panel'),{childList:true,subtree:true});
// OFF1c: range reads came back (reprobe) while an "isn't downloaded" land block is open: that block alone is drawn again,
// now with its Reload button. Nobody tapped, so this is not show(): the panel, the pin, the hours and the CWD card stay
// as they are and nothing is counted (AN2: only taps are). It is not landHtml either (that sets the tap's county and
// the highlight): only a spot that is still plainly "not downloaded" is redrawn (at parcel zoom, no parcel under it, its
// county's landState 'unsaved'), straight from noDataHtml. Anything else (the county was saved meanwhile, the
// county-line variant of the block, or a closed area said above it) waits for a tap. Focus that was inside the block goes to the block.
const NOTDL=/isn’t downloaded on this device/;
function landRedraw(){const l=$('land');if(!lastShow||!l||!map||!NOTDL.test(l.textContent||'')||/Closed or restricted area/.test(l.textContent))return false;
  const [la,ln]=lastShow,cn=countyAt(la,ln);if(map.getZoom()<PZ||map.queryRenderedFeatures(map.project([ln,la]),{layers:['hit-parcel']}).length)return false;
  if(landState(MAN&&MAN.counties.find(x=>x.name===cn&&hasData(x)),la,ln)!=='unsaved')return false;
  const a=document.activeElement,inl=!!a&&a!==l&&!!l.contains&&l.contains(a);l.innerHTML=noDataHtml(cn,'unsaved');if(inl){l.tabIndex=-1;l.focus({preventScroll:true})}return true}
// MP2: a land tile that had failed under the open card is here now (lost.js): a card that offers Try again is answered again by itself, once the land tiles are drawn and unless its own county is still missing. Nobody
// tapped, so it looks up no owner and counts nothing (landAt's quiet); the tap's own lookup goes on (heal).
function landHeal(q){const on=()=>{const l=$('land');return !!lastShow&&!!l&&!!l.querySelector('[data-reland]')},g=spotGen;if(!map||!on()||!around(lastShow[0],lastShow[1]).some(([a,b])=>tileXY(b,a,q.z).join()===[q.x,q.y].join()))return;
  landIdle(()=>{if(g!==spotGen||!on()||relandRe(lastShow[0],lastShow[1],true))return;const kb=$('land').contains(document.activeElement);landAt(lastShow[0],lastShow[1],false,true,true);if(kb)landFocus()},true)}
window.addEventListener('online',()=>reprobe(true));
$('panel').addEventListener('click',e=>{
  if(e.target.closest('a.rm'))countEv('name-removal-click','Name removal link');
  const cb=e.target.closest('[data-cwd]'),cq=cb&&CWD&&CWD.s[+cb.dataset.cwd];
  // IN2c: with Reduce Motion easeTo jumps (its moveend fires before it returns), so show() runs at once when the map
  // isn't moving after easeTo; else on its moveend (attached after easeTo, so a move that easeTo stops can't fire it early).
  if(cq&&map){folEnd(true);viewAway();countEv('cwd-show','CWD show on map');const g=spotGen,go=()=>{if(g===spotGen)show(cq.y,cq.x,'CWD station')};map.easeTo({center:[cq.x,cq.y],zoom:Math.max(map.getZoom(),LOTZ)});
    if(map.isMoving())map.once('moveend',go);else go()}
  // OFF1 "Try again": the land tiles are asked for again when that can change this spot's answer (relandRe), then the spot
  // is checked again; otherwise it is just checked again (landAt waits for a source that is still loading).
  // OFF1c: the button is replaced with its block; when it had the focus, the focus goes to the land block (landFocus).
  if(e.target.closest('[data-reland]')&&map&&lastShow){const [la,ln,w,ac]=lastShow,kb=document.activeElement===e.target.closest('[data-reland]');
    if(relandRe(la,ln)){const g=spotGen;if($('land'))$('land').innerHTML='<p class="sub">Reading the land data for this spot…</p>';if(kb)landFocus();ovRetile();landIdle(()=>{if(g===spotGen){NOHEAL=true;show(la,ln,w,ac);NOHEAL=false;if(kb)landFocus()}},true)}
    else{show(la,ln,w,ac);if(kb)landFocus()}return}
  // OFF1: the map opened without a connection and has one again: a reload reads the counties that aren't saved.
  if(e.target.closest('[data-remap]')){location.reload();return}
  if(e.target.closest('[data-zoomin]')&&map&&lastShow){const [la,ln,w,ac]=lastShow,g=spotGen;folEnd(true);if(w==='your location'||w==='saved GPS spot'||w===TYPED)VGPS=true;else viewAway();map.easeTo({center:[ln,la],zoom:Math.max(map.getZoom(),14)});landIdle(()=>{if(g===spotGen)show(la,ln,w,ac)})}});
