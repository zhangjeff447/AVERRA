"use strict";
// Anchor Neural Core — CAPITAL FLOW / 分账. Local, read-only.
// Draws where money goes in the live system: deposits are split between the core ETFs and the quant book,
// option profit goes to quant, dividends return to their own book, and each book buys its own symbols.
// Thin streams show the rule's direction only. Large coins with an amount replay real journal records (S.capital).
// Uses globals from app.js: S, priv, DPR, $, safe, blocked.
(()=>{
const cv=$('flow'),band=$('flowband');
const RM=matchMedia('(prefers-reduced-motion: reduce)').matches;
const C={gold:'#f2d49b',core:'#e7a9c9',quant:'#b8a7ee',txt:'#d9c3d1',dim:'#7d6474',mute:'#4a3542',line:'#3a2232',hi:'#f4e4ee',ok:'#8fe3c0',bad:'#ff6b8a'};
const BOOK={CORE:{name:'核心',col:C.core},QUANT:{name:'量化',col:C.quant}};
const KIND={OWNER_CASH:'手动加钱',DEPOSIT:'入金',OPTION_PROFIT:'期权盈利',DIVIDEND:'分红',SWEEP:'量化 → 核心',BUY:'买入',SELL:'卖出'};
let fullCents=0,shown={CORE:null,QUANT:null};let g=null,W=0,H=0,N=null,R={},parts=[],floats=[],queue=[],qT=0,seen=null,lastKey='',bump={CORE:0,QUANT:0},lvl={CORE:.3,QUANT:.3},flash={},bubbles=[],splitGlow=0,ambT={};

const money=c=>priv?'$•••':'$'+(c/100).toFixed(2);
const ease=x=>x<.5?2*x*x:1-Math.pow(-2*x+2,2)/2;
function cap(){return (S&&S.capital)||null}
function etDay(iso){try{const p=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',month:'2-digit',day:'2-digit'}).formatToParts(new Date(iso));const o={};p.forEach(x=>o[x.type]=x.value);return `${o.month}-${o.day}`}catch(e){return '—'}}

// ---------------------------------------------------------------- layout
function bez(a,b,c,d,n=28){const pts=[];let len=0,prev=null;for(let i=0;i<=n;i++){const t=i/n,u=1-t;
  const p={x:u*u*u*a.x+3*u*u*t*b.x+3*u*t*t*c.x+t*t*t*d.x,y:u*u*u*a.y+3*u*u*t*b.y+3*u*t*t*c.y+t*t*t*d.y};
  if(prev)len+=Math.hypot(p.x-prev.x,p.y-prev.y);prev=p;pts.push(p)}return {pts,len}}
function at(route,t){const P=route.pts,f=Math.max(0,Math.min(1,t))*(P.length-1),i=Math.min(P.length-2,Math.floor(f)),w=f-i;
  return {x:P[i].x+(P[i+1].x-P[i].x)*w,y:P[i].y+(P[i+1].y-P[i].y)*w}}
function route(key,a,b,opt={}){const dx=Math.max(30,(b.x-a.x)*.5);
  const c1=opt.c1||{x:a.x+dx,y:a.y},c2=opt.c2||(opt.pour?{x:b.x,y:b.y-42}:{x:b.x-dx,y:b.y});
  R[key]=Object.assign(bez(a,c1,c2,b),{key,dash:!!opt.dash,label:opt.label||'',lt:opt.lt??.5,book:opt.book||null})}
function layout(){
  const r=cv.getBoundingClientRect();W=r.width;H=r.height;if(W<10||H<10)return;
  cv.width=Math.round(W*DPR);cv.height=Math.round(H*DPR);g=cv.getContext('2d');g.setTransform(DPR,0,0,DPR,0,0);
  const w=Math.max(560,W-262),top=40,bot=H-30,ih=bot-top,X=f=>34+f*(w-60),Y=f=>top+f*ih;
  const th=Math.min(76,ih*.42),tw=Math.min(132,Math.max(96,w*.13));
  N={dep:{x:X(.02),y:Y(.12),label:'入金',sub:'每月'},opt:{x:X(.02),y:Y(.5),label:'期权盈利',sub:'0DTE'},div:{x:X(.02),y:Y(.88),label:'分红',sub:'回各自账本'},
     split:{x:X(.29),y:Y(.26)},core:{x:X(.56),y:Y(.24),w:tw,h:th,book:'CORE'},quant:{x:X(.56),y:Y(.8),w:tw,h:th,book:'QUANT'}};
  const cs=(cap()&&cap().rules&&cap().rules.core_symbols)||['QQQ','VOO','SMH'],qs=(S&&S.basket)||[];
  N.leaves=[...cs.map((s,i)=>({s,book:'CORE',x:X(.86),y:Y(.06+i*.16)})),
            ...qs.map((s,i)=>({s,book:'QUANT',x:X(.86),y:Y(qs.length>1?.58+i*(.42/(qs.length-1)):.8)}))];
  R={};const n=N,top_=k=>({x:n[k].x,y:n[k].y-n[k].h/2+6}),out_=k=>({x:n[k].x+n[k].w/2,y:n[k].y+n[k].h*.22});
  const right=p=>({x:p.x+46,y:p.y});
  route('dep>split',right(n.dep),{x:n.split.x-12,y:n.split.y});
  route('split>CORE',{x:n.split.x+12,y:n.split.y},top_('core'),{pour:true,book:'CORE'});
  route('split>QUANT',{x:n.split.x,y:n.split.y+12},top_('quant'),{pour:true,c1:{x:n.split.x,y:n.split.y+60},book:'QUANT'});
  route('opt>QUANT',right(n.opt),top_('quant'),{pour:true,book:'QUANT'});
  route('div>CORE',right(n.div),{x:n.core.x-n.core.w/2-2,y:n.core.y+n.core.h*.3},{c1:{x:n.div.x+160,y:n.div.y},c2:{x:n.core.x-n.core.w/2-60,y:n.core.y+n.core.h*.3},book:'CORE'});
  route('div>QUANT',right(n.div),{x:n.quant.x-n.quant.w/2-2,y:n.quant.y+n.quant.h*.3},{book:'QUANT'});
  const sx=n.core.x+n.core.w/2-16,qy=n.quant.y-n.quant.h/2-2,cy=n.core.y+n.core.h/2+2;      // 量化 → 核心：两只桶之间的短管
  route('QUANT>CORE',{x:sx,y:qy},{x:sx,y:cy},{c1:{x:sx,y:qy-(qy-cy)/3},c2:{x:sx,y:cy+(qy-cy)/3},dash:true,book:'CORE'});
  for(const l of n.leaves){const k=l.book==='CORE'?'core':'quant';route(`${l.book}>${l.s}`,out_(k),{x:l.x-8,y:l.y},{book:l.book})}
  if(!bubbles.length)for(let i=0;i<14;i++)bubbles.push({book:i%2?'CORE':'QUANT',x:Math.random(),y:Math.random(),v:.04+Math.random()*.08,r:.6+Math.random()*1.1});
}

// ---------------------------------------------------------------- particles
function spawn(key,{big=false,delay=0,rev=false,amount=null,next=null,book=null}={}){
  const r=R[key];if(!r)return;
  parts.push({key,t:rev?1:0,dir:rev?-1:1,delay,big,amount,next,book:book||r.book,v:(big?150:95)*(.85+Math.random()*.3),j:(Math.random()-.5)*(big?3:5),r:big?3.2:1.4+Math.random()*.9})}
function arrive(p){
  const r=R[p.key];const dest=p.dir>0?r.key.split('>')[1]:r.key.split('>')[0];
  if(dest==='CORE'||dest==='QUANT'){bump[dest]=Math.min(.09,bump[dest]+(p.big?.014:.004))}
  else if(dest==='split'){splitGlow=Math.min(1,splitGlow+(p.big?.35:.08))}
  else flash[dest]=Math.min(1,(flash[dest]||0)+(p.big?.6:.25));
  if(p.next)for(const [k,o] of p.next)spawn(k,Object.assign({big:true},o));
}
function burst(key,cents,label,opts={}){
  const n=RM?2:Math.max(3,Math.min(14,Math.round(3+Math.log2(cents/100+1)*2)));
  for(let i=0;i<n;i++)spawn(key,Object.assign({big:true,delay:i*.09},opts));
  const r=R[key];if(!r)return;const end=at(r,opts.rev?0:1);
  floats.push({x:end.x,y:end.y-10,text:label,cents,age:0,delay:(r.len/150)+(opts.delay||0),col:opts.col||C.gold});
}
function playEvent(e){
  const b=e.book,lab=(k,c)=>[k,c];
  if(e.kind==='OWNER_CASH'||e.kind==='DEPOSIT'){
    const core=e.kind==='DEPOSIT'?e.core_cents:(b==='CORE'?e.cents:0),quant=e.kind==='DEPOSIT'?e.quant_cents:(b==='QUANT'?e.cents:0);
    const next=[];if(core>0)next.push(['split>CORE',{}]);if(quant>0)next.push(['split>QUANT',{}]);
    burst('dep>split',e.cents,'入金',{next});
    const lag=k=>((R['dep>split']||{len:0}).len+(R[k]||{len:0}).len)/150;
    if(core>0)floats.push({x:N.core.x,y:N.core.y-N.core.h/2-14,text:'→ 核心',cents:core,age:0,delay:lag('split>CORE'),col:C.core});
    if(quant>0)floats.push({x:N.quant.x,y:N.quant.y-N.quant.h/2-14,text:'→ 量化',cents:quant,age:0,delay:lag('split>QUANT'),col:C.quant});
  }else if(e.kind==='OPTION_PROFIT')burst('opt>QUANT',e.cents,'期权盈利 → 量化',{col:C.quant});
  else if(e.kind==='DIVIDEND')burst(`div>${b}`,e.cents,`分红 → ${BOOK[b]?BOOK[b].name:b}`,{col:(BOOK[b]||{}).col});
  else if(e.kind==='SWEEP')burst('QUANT>CORE',e.cents,'量化 → 核心',{col:C.core});
  else if(e.kind==='BUY'||e.kind==='SELL'){const k=`${b}>${e.symbol}`;if(R[k])burst(k,e.cents,`${e.kind==='BUY'?'买入':'卖出'} ${e.symbol}`,{rev:e.kind==='SELL',col:(BOOK[b]||{}).col})}
}
const evKey=e=>[e.at,e.kind,e.book,e.symbol||'',e.cents].join('|');

// ---------------------------------------------------------------- data sync
function sync(){
  const c=cap();if(!c)return;
  const key=JSON.stringify([(c.events||[]).length,((c.events||[]).slice(-1)[0]||{}).at,(S.basket||[]).join(','),S.regime,priv]);
  if(key===lastKey)return;const first=seen===null;lastKey=key;layout();
  const ev=c.events||[];if(first){seen=new Set(ev.map(evKey));queue.push(...ev.slice(-6));}
  else{for(const e of ev){const k=evKey(e);if(!seen.has(k)){seen.add(k);queue.push(e)}}}
  const b=c.bought||{},sum=o=>Object.values(o||{}).reduce((a,x)=>a+Math.max(0,x),0),cc=sum(b.CORE),qc=sum(b.QUANT),tot=cc+qc;
  // 水位 = 累计买入金额（用户："每一次有新的买入都是 cumulative 的"）：两个罐子用同一把尺子，
  // 满格取 ≥ 较大那本 ×1.25 的整数档（250/500/1000/2500…）；一本买入只会让它自己的水位上涨，另一本不动。
  const need=Math.max(cc,qc)*1.25;let full=0;for(let d=10000;!full;d*=10)for(const m of [1,2.5,5])if(!full&&m*d>=need)full=m*d;fullCents=full;
  lvl.CORE=.06+.84*Math.min(1,cc/full);lvl.QUANT=.06+.84*Math.min(1,qc/full);
  feed(ev);rule();
}
function feed(ev){
  const rows=ev.slice(-8).reverse().map(e=>{const b=e.kind==='DEPOSIT'?null:e.book,col=e.kind==='SWEEP'?C.core:b?BOOK[b].col:C.gold;
    const dest=e.kind==='DEPOSIT'?(e.quant_cents>0?'核心 + 量化':'核心'):e.kind==='SWEEP'?'':(e.symbol&&(e.kind==='BUY'||e.kind==='SELL')?e.symbol:'→ '+(BOOK[b]?BOOK[b].name:b));
    return `<div class="fe" data-k="${evKey(e).replace(/"/g,'')}"><span class="d">${etDay(e.at)}</span><span class="k"><i class="sw" style="background:${col}"></i>${KIND[e.kind]||e.kind} ${dest}</span><span class="a pv${priv?' priv':''}">${e.kind==='SELL'?'−':'+'}$${(e.cents/100).toFixed(2)}</span></div>`});
  const box=$('feed'),old=new Set([...box.querySelectorAll('.fe')].map(x=>x.dataset.k));
  box.innerHTML=rows.join('')||'<div class="fe"><span class="d">—</span><span class="k">暂无记录</span><span></span></div>';
  if(old.size)box.querySelectorAll('.fe').forEach(x=>{if(!old.has(x.dataset.k))x.classList.add('new')});
}
function rule(){
  const c=cap(),r=(c&&c.rules)||{},cf=r.core_first||{},st=S.regime||'—',th=cf[st],sw=(r.sweep||{}).states||[];
  const wk=(c&&c.core_weeks||[]).slice(-1)[0];
  $('flowRule').innerHTML=`本月状态 <b>${st}</b> → 入金先补满核心 <b>$${th??'—'}</b>，超出进量化 · 期权盈利进量化 · 分红回各自账本 · `+
    (sw.includes(st)?'<b>本月可转：</b>':'偏多/强牛月才转：')+`量化闲钱 25%（≤$${(r.sweep||{}).cap??100}）→ 核心`+
    (wk?` · 本周核心预算 <b class="pv${priv?' priv':''}">$${(wk[1]/100).toFixed(2)}</b>`:'');
}

// ---------------------------------------------------------------- drawing
function rr(x,y,w,h,r){g.beginPath();g.moveTo(x+r,y);g.arcTo(x+w,y,x+w,y+h,r);g.arcTo(x+w,y+h,x,y+h,r);g.arcTo(x,y+h,x,y,r);g.arcTo(x,y,x+w,y,r);g.closePath()}
function alpha(hex,a){const n=parseInt(hex.slice(1),16);return `rgba(${n>>16&255},${n>>8&255},${n&255},${a})`}
function text(s,x,y,{col=C.txt,size=9,align='left',weight=400,ls=0}={}){g.font=`${weight} ${size}px ui-monospace,"SF Mono",Menlo,monospace`;g.fillStyle=col;g.textAlign=align;g.textBaseline='middle';
  if(ls&&'letterSpacing' in g)g.letterSpacing=ls+'px';g.fillText(s,x,y);if('letterSpacing' in g)g.letterSpacing='0px'}
function quantBlocked(){return typeof blocked==='function'&&blocked()}
function drawRoutes(t){
  const qb=quantBlocked(),sw=((cap()||{}).rules||{}).sweep||{},swOn=(sw.states||[]).includes(S.regime);
  for(const r of Object.values(R)){
    const off=(r.key==='QUANT>CORE'&&!swOn)||(r.key.startsWith('QUANT>')&&r.key!=='QUANT>CORE'&&qb);
    const col=r.book?BOOK[r.book].col:C.gold;
    g.beginPath();r.pts.forEach((p,i)=>i?g.lineTo(p.x,p.y):g.moveTo(p.x,p.y));
    g.setLineDash(r.dash?[3,4]:[]);g.lineDashOffset=r.dash?-t*12:0;
    g.strokeStyle=alpha(col,off?.07:.16);g.lineWidth=off?1:2.2;g.stroke();
    if(!off){g.strokeStyle=alpha(col,.32);g.lineWidth=.8;g.stroke()}
    g.setLineDash([]);
  }
  const lab=(k,s,dy=-8,t=.5)=>{const r=R[k];if(!r)return;const p=at(r,t);text(s,p.x,p.y+dy,{col:C.dim,size:8,align:'center'})};
  const cf=((cap()||{}).rules||{}).core_first||{},th=cf[S.regime];
  lab('split>CORE',th == null ? 'Core budget not set' : `Core budget $${th}`,-9,.32);lab('split>QUANT','超出部分',0,.42);
  if(R['QUANT>CORE']){const p=at(R['QUANT>CORE'],.5);text(swOn?'量化闲钱 25% ≤$100 ↑':'偏多/强牛月才转 ↑',p.x-8,p.y,{col:C.dim,size:8,align:'right'})}
  const ql=(N.leaves||[]).find(l=>l.book==='QUANT'),cl=(N.leaves||[]).find(l=>l.book==='CORE');
  if(cl)text('每周两笔 15:55 · 只买不卖',cl.x-12,cl.y-12,{col:C.dim,size:8,align:'right'});
  if(ql)text(qb||S.paused?'暂停新买':'月初 10:00 · 等权',ql.x-12,ql.y-12,{col:qb||S.paused?C.bad:C.dim,size:8,align:'right'});
}
function drawNode(n,t){
  const pulse=.5+.5*Math.sin(t*2.2+n.y*.05);
  rr(n.x-4,n.y-13,48,26,4);g.fillStyle='rgba(12,6,11,.92)';g.fill();g.strokeStyle=alpha(C.gold,.35+.25*pulse);g.lineWidth=1;g.stroke();
  g.beginPath();g.arc(n.x+6,n.y,3.2,0,7);g.fillStyle=alpha(C.gold,.55+.4*pulse);g.fill();
  text(n.label,n.x+13,n.y-3.5,{col:C.hi,size:8.5});text(n.sub,n.x+13,n.y+6,{col:C.mute,size:7});
}
function drawSplit(t){
  const s=N.split,k=9+splitGlow*3;splitGlow*=.96;
  g.save();g.translate(s.x,s.y);g.rotate(Math.PI/4);g.fillStyle=alpha(C.gold,.10+splitGlow*.3);g.strokeStyle=alpha(C.gold,.6+splitGlow*.4);g.lineWidth=1.2;
  g.fillRect(-k,-k,2*k,2*k);g.strokeRect(-k,-k,2*k,2*k);g.restore();
  text('分账',s.x,s.y-22,{col:C.hi,size:9,align:'center',ls:2});text('SPLIT',s.x,s.y+22,{col:C.mute,size:7,align:'center',ls:2});
}
function drawTank(n,t,dt){
  const b=n.book,col=BOOK[b].col,x=n.x-n.w/2,y=n.y-n.h/2;bump[b]*=Math.pow(.35,dt);
  const L=Math.min(.96,lvl[b]+bump[b]),surf=y+n.h*(1-L);
  rr(x,y,n.w,n.h,7);g.fillStyle='rgba(12,6,11,.9)';g.fill();
  g.save();rr(x,y,n.w,n.h,7);g.clip();
  const amp=1.2+bump[b]*40;g.beginPath();g.moveTo(x,y+n.h);
  for(let i=0;i<=24;i++){const px=x+i/24*n.w;g.lineTo(px,surf+Math.sin(i*.9+t*2.4)*amp+Math.sin(i*.37-t*1.3)*amp*.6)}
  g.lineTo(x+n.w,y+n.h);g.closePath();
  const gr=g.createLinearGradient(0,surf,0,y+n.h);gr.addColorStop(0,alpha(col,.55));gr.addColorStop(1,alpha(col,.12));g.fillStyle=gr;g.fill();
  for(const q of bubbles){if(q.book!==b)continue;q.y-=q.v*dt;if(q.y<0){q.y=1;q.x=Math.random()}
    const by=y+n.h-(n.h*L)*(1-q.y),bx=x+6+q.x*(n.w-12);if(by>surf+3){g.beginPath();g.arc(bx,by,q.r,0,7);g.fillStyle=alpha('#ffffff',.16);g.fill()}}
  g.restore();
  rr(x,y,n.w,n.h,7);g.strokeStyle=alpha(col,.55);g.lineWidth=1.1;g.stroke();
  g.beginPath();g.moveTo(x+5,y+8);g.lineTo(x+5,y+n.h-10);g.strokeStyle='rgba(255,255,255,.06)';g.lineWidth=2;g.stroke();
  const c=cap()||{},sum=Object.values((c.bought||{})[b]||{}).reduce((a,v)=>a+Math.max(0,v),0);
  text(`${BOOK[b].name} ${b}`,x+n.w+10,y+8,{col:C.hi,size:9,ls:1.5});
  if(shown[b]==null||shown[b]>sum)shown[b]=sum;else shown[b]+=(sum-shown[b])*Math.min(1,dt*3);   // 新买入时数字往上累加
  text(`累计买入 ${money(Math.round(shown[b]))}`,x+n.w+10,y+21,{col:C.txt,size:8.5});
  if(fullCents)text(`满格 ${money(fullCents)}`,x+12,y+11,{col:C.dim,size:7});
  if(b==='QUANT'&&S.quant_nav_cents!=null)text(`净值 ${money(S.quant_nav_cents)}`,x+n.w+10,y+33,{col:C.dim,size:8.5});
  if(b==='QUANT'&&(S.paused||quantBlocked()))text(S.paused?'回撤暂停':'闸门关闭',x+n.w+10,y+45,{col:C.bad,size:8.5});
}
function drawLeaves(dt){
  const c=cap()||{};
  for(const l of N.leaves||[]){const col=BOOK[l.book].col,f=flash[l.s]||0;flash[l.s]=f*Math.pow(.25,dt);
    const v=((c.bought||{})[l.book]||{})[l.s]||0,r=4+Math.min(5,Math.sqrt(Math.max(0,v))/9);
    if(f>.02){g.beginPath();g.arc(l.x,l.y,r+6*f,0,7);g.fillStyle=alpha(C.gold,.18*f);g.fill()}
    g.beginPath();g.arc(l.x,l.y,r,0,7);g.fillStyle=alpha(col,.22+.5*f);g.fill();g.strokeStyle=alpha(col,.8);g.lineWidth=1;g.stroke();
    text(l.s,l.x+r+7,l.y,{col:C.hi,size:8.5,ls:1});if(v>0)text(money(v),l.x+r+44,l.y,{col:C.dim,size:8})}
}
function drawParticles(dt){
  for(const p of parts){if(p.delay>0){p.delay-=dt;continue}const r=R[p.key];if(!r){p.t=2;continue}
    p.t+=p.dir*p.v*dt/Math.max(20,r.len);
    const pos=at(r,p.t),tan=at(r,Math.min(1,p.t+.01)),nx=-(tan.y-pos.y),ny=tan.x-pos.x,nl=Math.hypot(nx,ny)||1;
    const x=pos.x+nx/nl*p.j,y=pos.y+ny/nl*p.j;
    if(p.big){for(let k=1;k<=4;k++){const q=at(r,p.t-p.dir*k*.018);g.beginPath();g.arc(q.x+nx/nl*p.j,q.y+ny/nl*p.j,p.r*(1-k*.18),0,7);g.fillStyle=alpha(C.gold,.22-k*.04);g.fill()}
      g.beginPath();g.arc(x,y,p.r*2.6,0,7);g.fillStyle=alpha(C.gold,.12);g.fill()}
    g.beginPath();g.arc(x,y,p.r,0,7);g.fillStyle=alpha(p.big?C.gold:(p.book?BOOK[p.book].col:C.gold),p.big?.95:.5);g.fill();
    if((p.dir>0&&p.t>=1)||(p.dir<0&&p.t<=0)){p.t=p.dir>0?2:-2;arrive(p)}}
  parts=parts.filter(p=>p.t>=0&&p.t<=1||p.delay>0||(p.t>-.01&&p.t<1.01));
}
function drawFloats(dt){
  for(const f of floats){if(f.delay>0){f.delay-=dt;continue}f.age+=dt;const k=f.age/3.4,a=k<.12?k/.12:1-ease(Math.max(0,(k-.45)/.55));
    const y=f.y-14*ease(Math.min(1,k));g.globalAlpha=Math.max(0,a);
    text(`${f.text}  +${money(f.cents)}`,f.x,y,{col:f.col,size:9.5,align:'center',weight:500});g.globalAlpha=1}
  floats=floats.filter(f=>f.delay>0||f.age<3.4);
}
function ambient(dt){
  if(RM)return;const qb=quantBlocked(),sw=((cap()||{}).rules||{}).sweep||{},swOn=(sw.states||[]).includes(S.regime);
  const rate={'dep>split':.55,'split>CORE':.42,'split>QUANT':.14,'opt>QUANT':.12,'div>CORE':.05,'div>QUANT':.03,'QUANT>CORE':swOn?.08:0};
  for(const l of N.leaves||[])rate[`${l.book}>${l.s}`]=l.book==='CORE'?(l.s==='QQQ'?.32:.18):(qb||S.paused?0:.09);
  for(const [k,v] of Object.entries(rate)){if(!v||!R[k])continue;ambT[k]=(ambT[k]||Math.random()/v)-dt;if(ambT[k]<=0){ambT[k]=(.6+Math.random()*.8)/v;spawn(k)}}
}
let last=performance.now();
function frame(now){
  const dt=Math.min(.05,(now-last)/1e3);last=now;const t=now/1e3;
  if(S&&cap()){safe(sync);if(!N||!g)safe(layout);
    if(g&&N){safe(()=>{g.clearRect(0,0,W,H);
      if(queue.length){qT-=dt;if(qT<=0){playEvent(queue.shift());qT=1.5}}
      ambient(dt);drawRoutes(t);drawNode(N.dep,t);drawNode(N.opt,t);drawNode(N.div,t);drawSplit(t);
      drawTank(N.core,t,dt);drawTank(N.quant,t,dt);drawLeaves(dt);drawParticles(dt);drawFloats(dt)})}}
  else if(S&&!cap()&&g){g.clearRect(0,0,W,H);text('分账记录不可读（journal）· 其他部分照常',24,H/2,{col:C.dim,size:9})}
  requestAnimationFrame(frame);
}
new ResizeObserver(()=>{if(S)safe(layout)}).observe(band);
document.addEventListener('click',e=>{if(e.target&&e.target.id==='privBtn'){lastKey='';}});
requestAnimationFrame(frame);
})();
