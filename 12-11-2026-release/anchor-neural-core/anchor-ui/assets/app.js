"use strict";
// Anchor Neural Core — local, read-only. Reads /api/anchor every 3 s; draws the fiber field at display rate.
const $=id=>document.getElementById(id);
const DPR=Math.min(devicePixelRatio||1,2);
const POLL_MS=3000;
let S=null, lastDigest='', online=false, lastOk=0;
function safe(f){try{f()}catch(e){console.error('render',e)}}

// ------------------------------------------------------------------ time helpers
function ny(d){const o={};for(const p of new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false,weekday:'short'}).formatToParts(d))o[p.type]=p.value;if(o.hour==='24')o.hour='00';return o}
function nyDate(y,m,d,hh,mm){const want=Date.UTC(y,m-1,d,hh,mm);let g=want+5*36e5;for(let i=0;i<3;i++){const p=ny(new Date(g));g+=want-Date.UTC(+p.year,+p.month-1,+p.day,+p.hour,+p.minute)}return new Date(g)}
// NYSE full-day holidays 2026–2027 (for countdowns only; trading uses the agent's own calendar)
const HOLI=new Set(['2026-01-01','2026-01-19','2026-02-16','2026-04-03','2026-05-25','2026-06-19','2026-07-03','2026-09-07','2026-11-26','2026-12-25',
  '2027-01-01','2027-01-18','2027-02-15','2027-03-26','2027-05-31','2027-06-18','2027-07-05','2027-09-06','2027-11-25','2027-12-24']);
function iso(y,m,d){return `${y}-${String(m).padStart(2,'0')}-${String(d).padStart(2,'0')}`}
function isSession(y,m,d){const wd=new Date(Date.UTC(y,m-1,d)).getUTCDay();return wd>0&&wd<6&&!HOLI.has(iso(y,m,d))}
function addDay(y,m,d,k){const t=new Date(Date.UTC(y,m-1,d+k));return [t.getUTCFullYear(),t.getUTCMonth()+1,t.getUTCDate()]}
function nextSessionAt(now,hh,mm){const p=ny(now);let [y,m,d]=[+p.year,+p.month,+p.day];
  for(let k=0;k<12;k++){const [Y,M,D]=addDay(y,m,d,k);if(isSession(Y,M,D)){const t=nyDate(Y,M,D,hh,mm);if(t>now)return t}}return null}
function firstSessionNextMonth(now){const p=ny(now);let [y,m]=[+p.year,+p.month+1];if(m>12){m=1;y++}
  for(let d=1;d<8;d++)if(isSession(y,m,d))return nyDate(y,m,d,10,0);return null}
function dur(ms){if(ms==null||isNaN(ms))return '—';if(ms<0)return '已过';const s=ms/1e3|0,d=s/86400|0,h=s%86400/3600|0,m=s%3600/60|0,x=s%60;return (d?d+'d ':'')+[h,m,x].map(v=>String(v).padStart(2,'0')).join(':')}
function sessionOf(p){if(p.weekday==='Sat'||p.weekday==='Sun')return '周末休市';const m=+p.hour*60+ +p.minute;return m<570?'盘前':m<960?'开盘中':m<1200?'盘后':'已收盘'}
function etTime(isoStr){if(!isoStr)return '—';const p=ny(new Date(isoStr));return `${p.month}-${p.day} ${p.hour}:${p.minute} ET`}
function ago(isoStr){if(!isoStr)return '—';const s=(Date.now()-new Date(isoStr))/1e3;if(s<90)return Math.round(s)+' 秒前';if(s<5400)return Math.round(s/60)+' 分钟前';if(s<172800)return Math.round(s/3600)+' 小时前';return Math.round(s/86400)+' 天前'}

// ------------------------------------------------------------------ data
async function poll(){
  try{
    const r=await fetch('/api/anchor',{headers:{'X-Neural-Local':'read-only-v1'},cache:'no-store'});
    if(!r.ok)throw new Error(r.status);
    const data=await r.json();online=true;lastOk=Date.now();
    const digest=JSON.stringify([data.asof,data.last_cycle,data.quant_nav_cents,data.debate,data.release,data.market_quote&&data.market_quote.price,data.errors]);
    S=data;
    if(digest!==lastDigest){lastDigest=digest;safe(render);safe(()=>setupField(false))}
  }catch(e){online=false}
  link();
  try {
    const response=await fetch('/api/tail',{headers:{'X-Neural-Local':'read-only-v1'},cache:'no-store'});
    const evidence=response.ok?(await response.json()).lines:[];
    const block=$('tailResearch');
    block.hidden=!evidence.length;
    block.replaceChildren(...evidence.map(line=>{
      const row=document.createElement('div');
      row.textContent=line;
      return row;
    }));
  } catch (_) { $('tailResearch').hidden=true; }
}
function link(){const ok=online&&Date.now()-lastOk<POLL_MS*3;$('linkState').textContent=ok?'CONNECTED':'DISCONNECTED · 显示最后一次读取';
  $('liveDot').style.background=ok?'':'#ff6b8a';$('snapAge').textContent=S?('记录 '+ago(S.asof)):'—'}

const lab={model_context_budget:'超长',research_model_unavailable:'调用失败',research_model_timeout:'超时',NO_RESULT:'无结果'};
function blocked(){return !!S&&(S.stress===true||S.paused===true)}
function num(x,d=2){return typeof x==='number'&&isFinite(x)?x.toFixed(d):'—'}

function render(){
  if(!S)return;
  const V=S.volatility||{},VXN=V.VXN,VIX=V.VIX,blk=blocked();
  $('relTag').textContent='RELEASE '+(S.release||'—')+(S.errors&&S.errors.length?' · 部分来源不可读: '+S.errors.join(', '):'');
  $('snapDay').textContent=etTime(S.asof);
  $('rRel').textContent=S.release||'—';$('rReg').textContent=S.regime||'—';$('rKnown').textContent=S.known_through||'—';
  $('rRec').textContent=(S.recovery_streak??'—')+' / 5';$('rPause').textContent=S.paused?'是':'否';$('rPause').className=S.paused?'bad':'ok';
  $('bVXN').innerHTML=(VXN==null?'N/A':num(VXN))+'<small>INDEX</small>';
  $('bGate').textContent=blk?'GATE CLOSED':'GATE OPEN';$('bGate').style.color=blk?'var(--bad)':'var(--ok)';$('bigCard').style.borderLeftColor=blk?'var(--bad)':'var(--ok)';
  $('bSub').textContent=(VXN==null||VIX==null)?'波动数据缺失 · 按规则暂停新买入，卖出保护照常':
    (blk?`新买入暂停 · 卖出保护照常 · VIX ${num(VIX)} / 30 · VXN 门槛 35`:`闸门开放 · VIX ${num(VIX)} / 30 · VXN ${num(VXN)} / 35`);
  const q=S.market_quote||{};$('qqq').textContent=q.price?`$${num(q.price)} · ${etTime(q.price_as_of)}${q.stale?' · STALE':''}`:'N/A';
  $('gNav').textContent=S.quant_nav_cents!=null?'$'+(S.quant_nav_cents/100).toFixed(2):'—';
  $('t5m').textContent='目标月 '+String(S.session||'').slice(0,7);
  // decision card
  const lc=S.last_cycle||{};const st=lc.status||'—';const wait=/WAIT|OUTSIDE/.test(st);
  $('decPill').textContent=wait?'WAIT':(st==='—'?'—':'ACT');$('decStatus').textContent=st;
  $('decCount').textContent=`${(S.basket||[]).length} TARGETS · ${lc.orders??0} ORDERS`;
  $('decTime').textContent='最近循环 '+etTime(lc.checked_at);$('decGate').textContent=blk?'GATE':'OPEN';
  $('decMode').textContent=lc.mode==='LIVE'?'LIVE RECORD':(lc.mode||'—');
  // modules
  const mods=[['PUBLIC MARKET',q.price?(q.stale?'STALE':'AVAILABLE'):'N/A',q.price&&!q.stale?'ok':'warn'],['REGIME',S.regime||'—',/DEFENSIVE|BEAR/.test(S.regime)?'bad':'ok'],
    ['PANIC GATE',blk?'BLOCKED':'OPEN',blk?'bad':'ok'],['MOMENTUM',`${(S.roster||[]).length} → ${(S.basket||[]).length}`,''],['CORE DCA','SCHEDULED','ok'],
    ['EXIT GUARD','ARMED','ok'],['DEBATE','A·B·C·D',debateOk()?'ok':'warn'],['ORDERS',(S.health&&Object.values(S.health.sources||{}).every(v=>v==='OK'))?'READ OK':'CHECK','ok'],['TELEGRAM','REPORT ONLY','']];
  $('mods').innerHTML=mods.map(([a,b,c],i)=>`<div class="mod ${c}" style="--d:${i*.45}s"><i></i>${a} <b>${b}</b></div>`).join('');
  // top-5
  const syms=S.basket||[];
  $('t5').innerHTML=syms.map(s=>{const cl=(S.closes[s]||[]).map(x=>x[1]);const last=cl[cl.length-1];const ma=(S.market[s]||{}).ma200;const d=last&&ma?(last/ma-1)*100:null;
    return `<div class="t5"><b>${s}</b><canvas data-s="${s}"></canvas><span class="v">${num(last)}</span><span class="v ${d>=0?'up':'dn'}">${d==null?'—':(d>=0?'+':'')+d.toFixed(1)+'%'}</span></div>`}).join('')+
    `<div class="small" style="margin-top:6px;letter-spacing:.1em">右列 = 相对 200 日均线${blk?' · 闸门关闭，未下单':''}</div>`;
  document.querySelectorAll('#t5 canvas').forEach(spark);
  // debate
  $('deb').innerHTML=(S.debate||[]).slice(-5).reverse().map(([d,s,st,e])=>{const ok=/COMPLETED|STOP_NO/.test(st||'');
    return `<div class="kv"><span>${d.slice(5)} ${s.replace('-',':')}</span><b class="${ok?'ok':'bad'}">${ok?'完成':'未完成 · '+(lab[e]||lab[st]||e||st)}</b></div>`}).join('')||'<div class="kv"><span>暂无记录</span></div>';
  applyPriv();
}
function debateOk(){const d=(S.debate||[]).slice(-1)[0];return d&&/COMPLETED|STOP_NO/.test(d[2]||'')}
function spark(cv){const r=cv.getBoundingClientRect();cv.width=Math.max(1,r.width*DPR);cv.height=Math.max(1,r.height*DPR);const g=cv.getContext('2d');g.scale(DPR,DPR);
  const s=cv.dataset.s,v=(S.closes[s]||[]).map(x=>x[1]);if(v.length<2)return;const lo=Math.min(...v),hi=Math.max(...v),w=r.width,h=r.height;
  g.beginPath();v.forEach((x,i)=>{const X=i/(v.length-1)*w,Y=h-1-(x-lo)/(hi-lo||1)*(h-2);i?g.lineTo(X,Y):g.moveTo(X,Y)});
  g.strokeStyle='rgba(231,169,201,.85)';g.lineWidth=1;g.stroke();
  const ma=(S.market[s]||{}).ma200;if(ma){const Y=h-1-(ma-lo)/(hi-lo||1)*(h-2);g.setLineDash([1,2]);g.strokeStyle='rgba(240,194,122,.6)';g.beginPath();g.moveTo(0,Y);g.lineTo(w,Y);g.stroke()}}

// privacy (default hidden)
let priv=true;function applyPriv(){document.querySelectorAll('.pv').forEach(e=>e.classList.toggle('priv',priv));$('privBtn').classList.toggle('on',!priv);$('privBtn').textContent=priv?'显示私有数值':'隐藏私有数值'}
$('privBtn').onclick=()=>{priv=!priv;applyPriv()};

// clock, countdowns, status line
let stIdx=0;
function tick(){const now=new Date(),p=ny(now),sess=sessionOf(p);
  $('clock').innerHTML=`${p.hour}:${p.minute}:${p.second} ET<small>本机时钟 · 美东 · ${sess}</small>`;
  const ev=[[nextSessionAt(now,15,50),'每日报告 · 四方辩论'],[nextSessionAt(now,16,0),'收盘'],[nextSessionAt(now,10,0),'量化窗口打开 10:00'],[firstSessionNextMonth(now),'月初调仓']];
  $('next').innerHTML=ev.map(([t,l])=>`<div class="cd"><span>${l}</span><b>${t?dur(t-now):'—'}</b></div>`).join('');
  const V=(S&&S.volatility)||{};$('hudR').innerHTML=`<span style="color:var(--hi)">${sess} · 观察中</span><br><span class="small">VXN ${num(V.VXN)} · VIX ${num(V.VIX)}</span>`;
}
function status(){if(!S)return;const cyc=(S.cycles||[]);const c=cyc.length?cyc[stIdx++%cyc.length]:null;const p=ny(new Date());
  $('status').innerHTML=`<span><span class="live"></span><b>${online?'CONNECTED':'DISCONNECTED'}</b></span><span>${sessionOf(p)}</span><span>·</span>`+
   (c?`<span>近 5 日循环 ${c[0]}：<b>${c[1]}</b> × ${c[2]}</span><span>·</span>`:'')+
   `<span>最近循环 <b>${(S.last_cycle||{}).status||'—'}</b> · ${etTime((S.last_cycle||{}).checked_at)}</span><div class="grow"></div><span>HISTORY ≠ CURRENT ACTIVITY</span>`}


// ------------------------------------------------------------------ fiber field
// Port of the old ETF neural core (etf-neural-core/src/core/connectome.ts): same seed, same tract
// geometry, same fiber/point shaders, additive blending, bloom and ACES output — in plain WebGL2,
// no Three.js. Only the palette is Anchor's: near-black ground, rose fibers, teal/red status tints.
const QUALITY={Low:{fibers:5000,segments:72,rs:1.6,bloom:false},Balanced:{fibers:14000,segments:112,rs:3,bloom:true},High:{fibers:24000,segments:128,rs:3.4,bloom:true}};
let quality='Balanced';try{const q=localStorage.getItem('anchorFiberQuality');if(QUALITY[q])quality=q}catch(e){}
const lin=c=>{c/=255;return c<=.04045?c/12.92:Math.pow((c+.055)/1.055,2.4)};
const rgbL=(r,g,b)=>[lin(r),lin(g),lin(b)];
// Anchor palette (same values the Anchor page uses: --rose, --ok, --bad, sparkle white, --bg)
const GAIN=1.15;
const PAL={rose:rgbL(231,169,201),roseCool:rgbL(214,168,210),white:rgbL(255,240,248),blush:rgbL(240,190,214),ok:rgbL(143,227,192),bad:rgbL(255,107,138),bg:rgbL(8,4,7)};

// ---- tiny vector / curve helpers (match three.js Vector3 + CatmullRomCurve3 'centripetal')
const V=(x,y,z)=>({x,y,z});
const cl=p=>V(p.x,p.y,p.z);
const add=(a,b)=>(a.x+=b.x,a.y+=b.y,a.z+=b.z,a);
const sub=(a,b)=>(a.x-=b.x,a.y-=b.y,a.z-=b.z,a);
const mul=(a,s)=>(a.x*=s,a.y*=s,a.z*=s,a);
const lerp=(a,b,t)=>(a.x+=(b.x-a.x)*t,a.y+=(b.y-a.y)*t,a.z+=(b.z-a.z)*t,a);
const d2=(a,b)=>(a.x-b.x)**2+(a.y-b.y)**2+(a.z-b.z)**2;
function crPoint(pts,t){
  const l=pts.length;let p=(l-1)*t,i=Math.floor(p),w=p-i;if(w===0&&i===l-1){i=l-2;w=1}
  const p0=i>0?pts[i-1]:add(sub(cl(pts[0]),pts[1]),pts[0]);const p1=pts[i],p2=pts[i+1];
  const p3=i+2<l?pts[i+2]:add(sub(cl(pts[l-1]),pts[l-2]),pts[l-1]);
  let t0=Math.pow(d2(p0,p1),.25),t1=Math.pow(d2(p1,p2),.25),t2=Math.pow(d2(p2,p3),.25);
  if(t1<1e-4)t1=1;if(t0<1e-4)t0=t1;if(t2<1e-4)t2=t1;
  const o={};for(const k of 'xyz'){const x0=p0[k],x1=p1[k],x2=p2[k],x3=p3[k];
    let m1=(x1-x0)/t0-(x2-x0)/(t0+t1)+(x2-x1)/t1,m2=(x2-x1)/t1-(x3-x1)/(t1+t2)+(x3-x2)/t2;m1*=t1;m2*=t1;
    const c2=-3*x1+3*x2-2*m1-m2,c3=2*x1-2*x2+m1+m2;o[k]=x1+m1*w+c2*w*w+c3*w*w*w}
  return V(o.x,o.y,o.z)}
function crTangent(pts,t){const a=crPoint(pts,Math.max(0,t-1e-4)),b=crPoint(pts,Math.min(1,t+1e-4));sub(b,a);const n=Math.hypot(b.x,b.y,b.z)||1;return mul(b,1/n)}
function randomGenerator(seed){return()=>{seed|=0;seed=seed+0x6D2B79F5|0;let t=Math.imul(seed^seed>>>15,1|seed);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296}}
function surface(t,z,radius=1){const r=Math.sqrt(1-z*z)*radius*(1+.035*Math.sin(t*5)+.023*Math.cos(t*9));return V(Math.cos(t)*r*.94-.04,Math.sin(t)*r*1.05,z*radius*.88)}
// The sparse cavity (panic gate) is carved in 3D, exactly as in the ETF core.
const CAV={x:.36,y:-.015};
function avoidCavity(p,seed){const x=(p.x-.36)/.28,y=(p.y+.015)/.34,d=x*x+y*y,boundary=1+.13*Math.sin(Math.atan2(y,x)*3+p.z*4);
  if(d<boundary&&seed>.08){const a=Math.atan2(y,x),f=(Math.sqrt(boundary)-Math.sqrt(d))*.62;p.x+=Math.cos(a)*.28*f;p.y+=Math.sin(a)*.34*f;p.z-=.12*(1-d)}return p}

function makeConnectome(q){
  const {fibers,segments}=QUALITY[q];const random=randomGenerator(79141),rand=(a,b)=>a+random()*(b-a);
  const nv=fibers*segments*2;const positions=new Float32Array(nv*3),colors=new Float32Array(nv*3),data=new Float32Array(nv*4);
  const neurons=[],neuronColors=[],tracts=[];
  const hubs=Array.from({length:96},(_,i)=>V(rand(-.64,.2),(i<48?1:-1)*rand(.05,.7),rand(-.55,.55)));
  for(let i=0;i<960;i++){
    const region=i%4===0?2:Math.floor(i/4)%2,sign=region===0?1:-1;let angle=rand(.05,Math.PI-.05)*sign;
    if(i%3===0)angle=rand(1.9,3.12)*sign;
    const start=surface(angle,rand(-.78,.78));const hub=cl(hubs[region===2?i%96:region===0?i%48:48+i%48]);const local=i%5<2;
    const endAngle=local?angle+rand(-1.2,1.2):region===2?angle+rand(1.5,3.5):rand(.03,Math.PI-.03)*sign;
    const end=surface(endAngle,rand(-.82,.82),rand(.83,1.02));let controls;
    if(i%5<3){const depth=local?rand(.05,.38):rand(.25,.74),zBend=rand(-.3,.3),twist=rand(-.28,.28);
      controls=Array.from({length:7},(_,k)=>{const u=k/6,wave=Math.sin(Math.PI*u),theta=angle+(endAngle-angle)*u+twist*wave;
        const z=Math.min(.9,Math.max(-.9,start.z/.88*(1-u)+end.z/.88*u+zBend*wave));return surface(theta,z,1-depth*wave)})}
    else{const mid=add(hub,V(rand(-.1,.1),rand(-.04,.04),rand(-.15,.15)));
      const tA=mul(V(-Math.sin(angle),Math.cos(angle),rand(-.4,.4)),rand(.15,.4));const tB=mul(V(-Math.sin(endAngle),Math.cos(endAngle),rand(-.4,.4)),rand(.15,.4));
      controls=[start,add(lerp(cl(start),mid,.4),tA),mid,sub(lerp(cl(mid),end,.6),tB),end]}
    tracts.push({points:controls,region,seed:random()})}
  let o=0,a=0;const parents=[];
  for(let i=0;i<fibers;i++){
    const tract=tracts[i%tracts.length],isTerminal=i%11===0,jitter=rand(.008,.045)*(i>=6400?3.2:1);let phaseSeed=tract.seed;
    const midK=Math.floor(tract.points.length/2);
    let control=tract.points.map((p,k)=>k===midK?cl(p):add(cl(p),V(rand(-jitter,jitter),rand(-jitter,jitter),rand(-jitter,jitter))));
    if(isTerminal){const ang=rand(1.4,3.35),s=surface(ang,rand(-.65,.65),rand(.93,1.02)),e=mul(cl(s),rand(1.04,1.25));
      control=[mul(cl(s),.82),s,add(lerp(cl(s),e,.5),V(-.01,.025,.015)),e]}
    else if(i>=tracts.length&&i%5===0){const parent=parents[i%tracts.length],fork=crPoint(parent,.5),end=control[control.length-1];
      const tan=mul(crTangent(parent,.5),.16);control=[fork,add(cl(fork),tan),add(lerp(cl(fork),end,.6),V(rand(-.1,.1),rand(-.08,.08),rand(-.12,.12))),end];phaseSeed-=.5/9.13}
    if(i<tracts.length)parents.push(control);
    const pts=[];for(let k=0;k<=segments;k++)pts.push(avoidCavity(crPoint(control,k/segments),tract.seed));
    const brightness=rand(.32,1)*(i%23===0&&i<6400?2.2:1),tint=random();
    const c=tint<.057?PAL.blush:tract.region===0?PAL.rose:PAL.roseCool;
    for(let j=0;j<segments;j++)for(const k of [j,j+1]){const p=pts[k];positions[o]=p.x;positions[o+1]=p.y;positions[o+2]=p.z;
      colors[o]=c[0];colors[o+1]=c[1];colors[o+2]=c[2];o+=3;data[a]=k/segments;data[a+1]=phaseSeed;data[a+2]=tract.region;data[a+3]=brightness;a+=4}
    if(i%4===0){const p=pts[isTerminal?segments:Math.floor(rand(0,segments+1))];if(i<6400){neurons.push(p.x,p.y,p.z);neuronColors.push(...PAL.white)}}}
  return {positions,colors,data,count:nv,neurons:new Float32Array(neurons),neuronColors:new Float32Array(neuronColors),fibers}}

// ---- shaders (fiber + point shaders are the ETF ones; status tints added, stage/solver branches dropped)
const FIBER_VS=`precision highp float;uniform mat4 uMV,uP;attribute vec3 position;attribute vec3 color;attribute vec4 aData;
varying vec4 vData;varying vec3 vColor;varying vec3 vPosition;varying float vDepth;
void main(){vData=aData;vColor=color;vPosition=position;vec4 mv=uMV*vec4(position,1.);vDepth=clamp((mv.z+4.)/2.,.1,1.);gl_Position=uP*mv;}`;
const FIBER_FS=`precision highp float;uniform float uTime;uniform float uGain;uniform vec3 uActivity;uniform vec3 uSignal;uniform vec4 uAnc[6];uniform vec3 uAncCol[6];
varying vec4 vData;varying vec3 vColor;varying vec3 vPosition;varying float vDepth;
void main(){float region=vData.z;
 float activity=region<.5?uActivity.x:region<1.5?uActivity.y:uActivity.z;float speed=region<.5?.27:region<1.5?.115:.19;
 float head=fract(uTime*speed+vData.y*9.13);float dist=abs(vData.x-head);
 float pulse=exp(-dist*dist*3600.)*activity;float tail=exp(-dist*dist*240.)*activity*.2;
 float bundle=pow(max(0.,sin(uTime*1.8+vData.y*24.)),18.)*activity*.08;
 float leftHot=exp(-length((vPosition.xy-vec2(-.73,.42))*vec2(6.,3.8)));
 float bottomHot=exp(-length((vPosition.xy-vec2(-.23,-.83))*vec2(3.5,8.)));
 float depth=.2+.8*vDepth*vDepth;float base=(.027+leftHot*.21+bottomHot*.09)*vData.w*depth;
 vec3 col=vColor;vec3 sig=uSignal;
 for(int i=0;i<6;i++){vec2 d=(vPosition.xy-uAnc[i].xy)/uAnc[i].z;float w=uAnc[i].w*exp(-dot(d,d));col=mix(col,uAncCol[i],w);sig=mix(sig,uAncCol[i],w);base*=1.+w*.5;}
 gl_FragColor=vec4((col*base+sig*(pulse*.76+tail+bundle)*depth*vData.w)*uGain,1.);}`;
const POINT_VS=`precision highp float;uniform mat4 uMV,uP;uniform float uPixelRatio;attribute vec3 position;attribute vec3 color;varying vec3 vColor;varying float vAlpha;
void main(){vColor=color;vec4 mv=uMV*vec4(position,1.);vAlpha=.2+.45*clamp((mv.z+4.)/2.,0.,1.);
 gl_PointSize=uPixelRatio*(1.1+1.4*fract(sin(position.x*431.+position.y*537.)*415.));gl_Position=uP*mv;}`;
const POINT_FS=`precision highp float;varying vec3 vColor;varying float vAlpha;void main(){float d=length(gl_PointCoord-.5)*2.;if(d>1.)discard;gl_FragColor=vec4(vColor*vAlpha*pow(1.-d,.45),1.);}`;
const QUAD_VS=`#version 300 es
out vec2 vUv;void main(){vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);vUv=p;gl_Position=vec4(p*2.-1.,0.,1.);}`;
const HIGHPASS_FS=`#version 300 es
precision highp float;uniform sampler2D tSrc;in vec2 vUv;out vec4 o;
void main(){vec4 t=texture(tSrc,vUv);float v=dot(t.rgb,vec3(.299,.587,.114));o=mix(vec4(0),t,smoothstep(.76,.77,v));}`;
const BLUR_FS=`#version 300 es
precision highp float;uniform sampler2D tSrc;uniform vec2 uDir;uniform int uR;in vec2 vUv;out vec4 o;
void main(){float sig=float(uR);vec2 px=uDir/vec2(textureSize(tSrc,0));float ws=.39894/sig;vec3 s=texture(tSrc,vUv).rgb*ws;
 for(int i=1;i<11;i++){if(i>=uR)break;float x=float(i);float w=.39894*exp(-.5*x*x/(sig*sig))/sig;
  s+=(texture(tSrc,vUv+px*x).rgb+texture(tSrc,vUv-px*x).rgb)*w;ws+=2.*w;}o=vec4(s/ws,1.);}`;
const OUT_FS=`#version 300 es
precision highp float;uniform sampler2D tHdr,tB0,tB1,tB2,tB3,tB4;uniform float uBloom;uniform vec2 uPx;in vec2 vUv;out vec4 o;
vec3 rrt(vec3 v){vec3 a=v*(v+.0245786)-.000090537;vec3 b=v*(.983729*v+.4329510)+.238081;return a/b;}
vec3 aces(vec3 c){const mat3 I=mat3(vec3(.59719,.07600,.02840),vec3(.35458,.90834,.13383),vec3(.04823,.01566,.83777));
 const mat3 O=mat3(vec3(1.60475,-.10208,-.00327),vec3(-.53108,1.10813,-.07276),vec3(-.07367,-.00605,1.07602));
 c*=1.05/.6;c=I*c;c=rrt(c);c=O*c;return clamp(c,0.,1.);}
vec3 srgb(vec3 c){return mix(pow(c,vec3(.41666))*1.055-.055,c*12.92,vec3(lessThanEqual(c,vec3(.0031308))));}
float lf(float f){return mix(f,1.2-f,.4);}
void main(){vec2 q=uPx*.25;vec3 c=.25*(texture(tHdr,vUv+vec2(-q.x,-q.y)).rgb+texture(tHdr,vUv+vec2(q.x,-q.y)).rgb+texture(tHdr,vUv+vec2(-q.x,q.y)).rgb+texture(tHdr,vUv+vec2(q.x,q.y)).rgb);
 if(uBloom>0.)c+=uBloom*(lf(1.)*texture(tB0,vUv).rgb+lf(.8)*texture(tB1,vUv).rgb+lf(.6)*texture(tB2,vUv).rgb+lf(.4)*texture(tB3,vUv).rgb+lf(.2)*texture(tB4,vUv).rgb);
 o=vec4(srgb(aces(c)),1.);}`;

// ---- matrices (camera exactly as ETF: fov 35, eye (0,.02,3.7), lookAt (-.16,0,0))
function persp(fov,asp,n,f){const t=1/Math.tan(fov*Math.PI/360);return [t/asp,0,0,0, 0,t,0,0, 0,0,-(f+n)/(f-n),-1, 0,0,-2*f*n/(f-n),0]}
function mmul(a,b){const r=new Array(16);for(let c=0;c<4;c++)for(let rI=0;rI<4;rI++){let s=0;for(let k=0;k<4;k++)s+=a[k*4+rI]*b[c*4+k];r[c*4+rI]=s}return r}
function lookAt(e,t){let zx=e[0]-t[0],zy=e[1]-t[1],zz=e[2]-t[2];let n=Math.hypot(zx,zy,zz);zx/=n;zy/=n;zz/=n;
  let xx=zz,xy=0,xz=-zx;n=Math.hypot(xx,xy,xz);xx/=n;xy/=n;xz/=n;const yx=zy*xz-zz*xy,yy=zz*xx-zx*xz,yz=zx*xy-zy*xx;
  return [xx,yx,zx,0, xy,yy,zy,0, xz,yz,zz,0, -(xx*e[0]+xy*e[1]+xz*e[2]),-(yx*e[0]+yy*e[1]+yz*e[2]),-(zx*e[0]+zy*e[1]+zz*e[2]),1]}
function rotXY(rx,ry){const cx=Math.cos(rx),sx=Math.sin(rx),cy=Math.cos(ry),sy=Math.sin(ry);
  // three.js Euler 'XYZ': R = Rx * Ry
  return [cy,sx*sy,-cx*sy,0, 0,cx,sx,0, sy,-sx*cy,cx*cy,0, 0,0,0,1]}
const VIEW=lookAt([0,.02,3.7],[-.16,0,0]);
function project(M,x,y,z){const X=M[0]*x+M[4]*y+M[8]*z+M[12],Y=M[1]*x+M[5]*y+M[9]*z+M[13],Wc=M[3]*x+M[7]*y+M[11]*z+M[15];return [(X/Wc*.5+.5)*W,(.5-Y/Wc*.5)*H]}

// ---- GL plumbing
const cv=$('core');let gl=null,W=0,H=0,RS=1,progF,progP,progHP,progBlur,progOut,geo=null,fbo=null,anchors=[],bloomOn=true,glFail='';
function sh(type,src){const s=gl.createShader(type);gl.shaderSource(s,src);gl.compileShader(s);if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw new Error(gl.getShaderInfoLog(s));return s}
function prog(vs,fs,attrs){const p=gl.createProgram();gl.attachShader(p,sh(gl.VERTEX_SHADER,vs));gl.attachShader(p,sh(gl.FRAGMENT_SHADER,fs));
  (attrs||[]).forEach((n,i)=>gl.bindAttribLocation(p,i,n));gl.linkProgram(p);if(!gl.getProgramParameter(p,gl.LINK_STATUS))throw new Error(gl.getProgramInfoLog(p));
  const u={};const n=gl.getProgramParameter(p,gl.ACTIVE_UNIFORMS);for(let i=0;i<n;i++){const nm=gl.getActiveUniform(p,i).name.replace(/\[0\]$/,'');u[nm]=gl.getUniformLocation(p,nm)}return {p,u}}
let hdrType;
function target(w,h){const t=gl.createTexture();gl.bindTexture(gl.TEXTURE_2D,t);
  gl.texImage2D(gl.TEXTURE_2D,0,hdrType?gl.RGBA16F:gl.RGBA8,w,h,0,gl.RGBA,hdrType?gl.HALF_FLOAT:gl.UNSIGNED_BYTE,null);
  for(const [k,v] of [[gl.TEXTURE_MIN_FILTER,gl.LINEAR],[gl.TEXTURE_MAG_FILTER,gl.LINEAR],[gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE],[gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE]])gl.texParameteri(gl.TEXTURE_2D,k,v);
  const f=gl.createFramebuffer();gl.bindFramebuffer(gl.FRAMEBUFFER,f);gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.COLOR_ATTACHMENT0,gl.TEXTURE_2D,t,0);return {t,f,w,h}}
function freeTarget(x){if(x){gl.deleteTexture(x.t);gl.deleteFramebuffer(x.f)}}
function initGL(){
  gl=cv.getContext('webgl2',{antialias:false,alpha:false,premultipliedAlpha:false,powerPreference:'low-power'});
  if(!gl){glFail='WebGL2 不可用 · 请用开启硬件加速的 Chrome / Safari';return false}
  hdrType=!!gl.getExtension('EXT_color_buffer_float');
  progF=prog(FIBER_VS,FIBER_FS,['position','color','aData']);progP=prog(POINT_VS,POINT_FS,['position','color']);
  progHP=prog(QUAD_VS,HIGHPASS_FS);progBlur=prog(QUAD_VS,BLUR_FS);progOut=prog(QUAD_VS,OUT_FS);
  cv.addEventListener('webglcontextlost',e=>{e.preventDefault();glFail='GPU 上下文中断 · 刷新页面恢复纤维场';geo=null});
  return true}
function buildGeometry(){
  const c=makeConnectome(quality);if(geo){gl.deleteVertexArray(geo.vaoF);gl.deleteVertexArray(geo.vaoP);geo.bufs.forEach(b=>gl.deleteBuffer(b))}
  const bufs=[];const vao=(list)=>{const v=gl.createVertexArray();gl.bindVertexArray(v);list.forEach(([arr,size],i)=>{const b=gl.createBuffer();bufs.push(b);
    gl.bindBuffer(gl.ARRAY_BUFFER,b);gl.bufferData(gl.ARRAY_BUFFER,arr,gl.STATIC_DRAW);gl.enableVertexAttribArray(i);gl.vertexAttribPointer(i,size,gl.FLOAT,false,0,0)});gl.bindVertexArray(null);return v};
  geo={vaoF:vao([[c.positions,3],[c.colors,3],[c.data,4]]),vaoP:vao([[c.neurons,3],[c.neuronColors,3]]),count:c.count,points:c.neurons.length/3,fibers:c.fibers,bufs};
  $('fiberCount').textContent=c.fibers.toLocaleString()+' FIBERS / REAL SOURCE · READ ONLY'}
function resize(){
  const r=$('field').getBoundingClientRect();W=r.width;H=r.height;const dpr=Math.min(devicePixelRatio||1,2);cv.width=Math.max(1,Math.round(W*dpr));cv.height=Math.max(1,Math.round(H*dpr));
  RS=Math.max(dpr,Math.min(QUALITY[quality].rs*(fbo&&fbo.slow?.72:1),(gl.getParameter(gl.MAX_TEXTURE_SIZE)||4096)/Math.max(W,H,1)));
  const w=Math.max(1,Math.round(W*RS)),h=Math.max(1,Math.round(H*RS));
  if(fbo){freeTarget(fbo.hdr);fbo.bright&&freeTarget(fbo.bright);(fbo.mips||[]).forEach(m=>{freeTarget(m.a);freeTarget(m.b)})}
  const slow=fbo&&fbo.slow;fbo={hdr:target(w,h),slow};
  if(bloomOn){let bw=Math.max(1,Math.round(W*.675)),bh=Math.max(1,Math.round(H*.675));fbo.bright=target(bw,bh);fbo.mips=[];
    for(let i=0;i<5;i++){fbo.mips.push({a:target(Math.max(1,bw),Math.max(1,bh)),b:target(Math.max(1,bw),Math.max(1,bh))});bw=Math.round(bw/2);bh=Math.round(bh/2)}}
  gl.bindFramebuffer(gl.FRAMEBUFFER,null)}

// Anchor points live in the connectome's own coordinates (y up). The panic gate sits on the ETF cavity.
function anchorList(){
  const blk=blocked(),V2=S.volatility||{},reg=/DEFENSIVE|BEAR/.test(S.regime||'')?'bad':'ok';
  return [
    {id:'mom',x:-.62,y:.40,label:'MOMENTUM RANK',sub:`${(S.roster||[]).length} → ${(S.basket||[]).length} · 本月 ${(S.basket||[]).join(' ')}`,cls:''},
    {id:'deb',x:.06,y:.70,label:'DEBATE A·B·C·D',sub:debateOk()?'→ JUDGE · 最近一次完成':'→ JUDGE · 最近一次未完成',cls:debateOk()?'ok':''},
    {id:'reg',x:-.86,y:-.08,label:'REGIME',sub:`${S.regime||'—'} · 恢复 ${S.recovery_streak??'—'}/5`,cls:reg},
    {id:'gate',x:.68,y:-.015,tx:CAV.x,ty:CAV.y,tr:.42,label:'PANIC GATE',sub:V2.VXN==null?'波动数据缺失 · 暂停新买入':(blk?`VXN ${num(V2.VXN)} ≥ 35 · 新买入暂停`:`VXN ${num(V2.VXN)} · 闸门开放`),cls:blk?'bad':'ok'},
    {id:'core',x:-.58,y:-.56,label:'CORE DCA',sub:'每周两笔 · QQQ 50% · VOO/SMH 按状态',cls:'ok'},
    {id:'exit',x:.30,y:-.74,label:'EXIT GUARD',sub:'跌破 MA200 次日卖出 · 回撤 10% 暂停',cls:'ok'}]}
function setupField(full){
  if(!S)return;
  if(!gl&&!glFail)initGL();
  if(glFail){$('fiberCount').textContent=glFail;return}
  if(full||!geo){resize();buildGeometry()}
  anchors=anchorList();
  $('tags').innerHTML=anchors.map(a=>`<div class="tag ${a.cls}" id="tag-${a.id}"><b>${a.label}</b><span>${a.sub}</span></div>`).join('');
  const anc=new Float32Array(24),col=new Float32Array(18);
  anchors.forEach((a,i)=>{const strength=a.id==='gate'?(a.cls==='bad'?.45:0):(a.cls?.62:0); /* open gate keeps the plain ETF cavity; a closed gate turns red */anc.set([a.tx??a.x,a.ty??a.y,a.tr??.2,strength],i*4);col.set(PAL[a.cls]||PAL.rose,i*3)});
  gl.useProgram(progF.p);gl.uniform4fv(progF.u.uAnc,anc);gl.uniform3fv(progF.u.uAncCol,col);
}

// ---- frame
const mouse={x:0,y:0},rot={x:0,y:0};
$('field').addEventListener('pointermove',e=>{const r=$('field').getBoundingClientRect();mouse.x=(e.clientX-r.left)/r.width-.5;mouse.y=(e.clientY-r.top)/r.height-.5});
$('field').addEventListener('pointerleave',()=>{mouse.x=0;mouse.y=0});
function quad(p,src,dst,setup){gl.bindFramebuffer(gl.FRAMEBUFFER,dst?dst.f:null);gl.viewport(0,0,dst?dst.w:cv.width,dst?dst.h:cv.height);gl.useProgram(p.p);
  gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,src.t);gl.uniform1i(p.u.tSrc??p.u.tHdr,0);setup&&setup();gl.drawArrays(gl.TRIANGLES,0,3)}
function draw(t){
  if(!gl||!geo||glFail)return;
  rot.y+=(mouse.x*.075+Math.sin(t*.045)*.035-rot.y)*.015;rot.x+=(mouse.y*.045+Math.sin(t*.034)*.015-rot.x)*.015;
  const P=persp(35,W/H,.1,20),MV=mmul(VIEW,rotXY(rot.x,rot.y)),MVP=mmul(P,MV);
  // scene → HDR target, additive
  gl.bindFramebuffer(gl.FRAMEBUFFER,fbo.hdr.f);gl.viewport(0,0,fbo.hdr.w,fbo.hdr.h);
  gl.clearColor(PAL.bg[0],PAL.bg[1],PAL.bg[2],1);gl.clear(gl.COLOR_BUFFER_BIT);
  gl.enable(gl.BLEND);gl.blendFunc(gl.SRC_ALPHA,gl.ONE);
  const blk=blocked();
  gl.useProgram(progF.p);gl.uniformMatrix4fv(progF.u.uMV,false,MV);gl.uniformMatrix4fv(progF.u.uP,false,P);gl.uniform1f(progF.u.uTime,t);gl.uniform1f(progF.u.uGain,GAIN*(6400/geo.fibers)*(RS/1.35));
  gl.uniform3f(progF.u.uActivity,blk?.2:.42,blk?.16:.34,.38);gl.uniform3fv(progF.u.uSignal,PAL.white);
  gl.bindVertexArray(geo.vaoF);gl.drawArrays(gl.LINES,0,geo.count);
  gl.useProgram(progP.p);gl.uniformMatrix4fv(progP.u.uMV,false,MV);gl.uniformMatrix4fv(progP.u.uP,false,P);gl.uniform1f(progP.u.uPixelRatio,RS*.62);
  gl.bindVertexArray(geo.vaoP);gl.drawArrays(gl.POINTS,0,geo.points);gl.bindVertexArray(null);gl.disable(gl.BLEND);
  // bloom (UnrealBloom: strength .22, radius .4, threshold .76)
  if(bloomOn&&fbo.bright){quad(progHP,fbo.hdr,fbo.bright);let src=fbo.bright;const R=[3,5,7,9,11];
    fbo.mips.forEach((m,i)=>{quad(progBlur,src,m.a,()=>{gl.uniform2f(progBlur.u.uDir,1,0);gl.uniform1i(progBlur.u.uR,R[i])});
      quad(progBlur,m.a,m.b,()=>{gl.uniform2f(progBlur.u.uDir,0,1);gl.uniform1i(progBlur.u.uR,R[i])});src=m.b})}
  quad(progOut,fbo.hdr,null,()=>{gl.uniform1f(progOut.u.uBloom,bloomOn&&fbo.bright?.22:0);gl.uniform2f(progOut.u.uPx,1/cv.width,1/cv.height);
    (fbo.mips||[]).forEach((m,i)=>{gl.activeTexture(gl.TEXTURE1+i);gl.bindTexture(gl.TEXTURE_2D,m.b.t);gl.uniform1i(progOut.u['tB'+i],1+i)});
    if(!fbo.mips)for(let i=0;i<5;i++){gl.activeTexture(gl.TEXTURE1+i);gl.bindTexture(gl.TEXTURE_2D,fbo.hdr.t);gl.uniform1i(progOut.u['tB'+i],1+i)}});
  // labels follow the field
  for(const a of anchors){const el=$('tag-'+a.id);if(!el)continue;const [x,y]=project(MVP,a.x,a.y,0);
    el.style.left=x+'px';el.style.top=y+'px';el.style.transform=`translate(14px,calc(-50% + ${(Math.sin(t*.8+a.x*3)*2.5).toFixed(2)}px))`}
}

let last=performance.now(),t0=last,fr=0,ft=0,ct=0,st=0,slowN=0;
function loop(now){const dt=Math.min(.05,(now-last)/1e3);last=now;const t=(now-t0)/1e3;
  if(S)safe(()=>draw(t));fr++;ft+=dt;
  if(ft>1.5){const fps=fr/ft;$('fps').textContent=Math.round(fps)+' FPS';fr=0;ft=0;
    // same fallback as the ETF core: sustained < 38 fps → lower pixel ratio, drop bloom
    slowN=fps<38?slowN+1:0;if(slowN>=3&&fbo&&!fbo.slow){fbo.slow=true;bloomOn=false;resize()}}
  ct+=dt;if(ct>.25){ct=0;tick();link()}st+=dt;if(st>2.2){st=0;status()}requestAnimationFrame(loop)}
$('q').value=quality;
$('q').onchange=e=>{quality=e.target.value;try{localStorage.setItem('anchorFiberQuality',quality)}catch(err){}bloomOn=QUALITY[quality].bloom;if(fbo)fbo.slow=false;slowN=0;setupField(true)};
bloomOn=QUALITY[quality].bloom;
new ResizeObserver(()=>{if(gl&&geo&&!glFail)resize()}).observe($('field'));
(async()=>{await poll();safe(()=>setupField(true));tick();status();requestAnimationFrame(loop);setInterval(poll,POLL_MS)})();
