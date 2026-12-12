/* 守护者蜘蛛 + 新闻栏（2026-12-10，Claude）。
   蜘蛛只去"真实发生事情"的地方：守护者每次巡检（按它真的检查过的几类依次巡一遍）、守护者发现的问题和自动修复、
   Anchor 每次量化循环、每笔真实成交、定时任务真的写出结果、新抓到的有用新闻。数据全部来自 /api/spider（只读）。
   去过的地方之间留一根慢慢变淡的丝，像在一点点织网、学习这个系统。没有事时回到守护者栏；有未解决的问题就守在问题那里。
   最上层透明画布，不拦鼠标。按 S 键显示/隐藏。 */
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const etFmt = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
  const et = iso => { try { const p = Object.fromEntries(etFmt.formatToParts(new Date(iso)).map(x => [x.type, x.value])); return `${p.month}-${p.day} ${p.hour}:${p.minute}`; } catch (e) { return '—'; } };
  const ago = iso => { const s = (Date.now() - new Date(iso)) / 1000; return s < 90 ? `${Math.max(0, s | 0)} 秒前` : s < 5400 ? `${(s / 60) | 0} 分钟前` : `${(s / 3600) | 0} 小时前`; };

  // ---------- 画布
  const cv = document.createElement('canvas');
  cv.id = 'spider';
  cv.style.cssText = 'position:fixed;inset:0;width:100vw;height:100vh;pointer-events:none;z-index:50';
  document.body.appendChild(cv);
  const ctx = cv.getContext('2d');
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let W = 0, H = 0, on = true;
  function size() { const d = Math.min(devicePixelRatio || 1, 2); W = innerWidth; H = innerHeight; cv.width = W * d; cv.height = H * d; ctx.setTransform(d, 0, 0, d, 0, 0); }
  addEventListener('resize', size); size();
  addEventListener('keydown', e => { if ((e.key === 's' || e.key === 'S') && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) { on = !on; cv.style.display = on ? '' : 'none'; } });

  const CY = '#6fe3f5', PK = '#ff4f86';

  // ---------- 去处
  function targetEl(t) {
    if (!t) return null;
    if (t.startsWith('news:')) {                 // 新闻在可滚动的列表里：看不见就停在新闻栏标题
      const el = document.querySelector(`[data-news-id="${CSS.escape(t.slice(5))}"]`), box = $('newsList');
      if (el && box) { const a = el.getBoundingClientRect(), b = box.getBoundingClientRect(); if (a.top >= b.top - 2 && a.bottom <= b.bottom + 2) return el; }
      return $('newsSec') ? $('newsSec').querySelector('h4') : null;
    }
    const mod = name => [...document.querySelectorAll('#mods .mod')].find(m => m.textContent.includes(name));
    return ({ guardian: $('gdSec'), debate: $('deb') || mod('DEBATE'), core: mod('CORE DCA'), decision: $('decision'),
              feed: document.querySelector('#feed .fe') || $('flowFeed'), helm: $('helmSec'), flow: $('flowHead'), market: $('qqq'), vxn: $('bigCard') })[t] || $('gdSec');
  }
  const PRIORITY = { problem: 0, repair: 0, helm: 1, fill: 1, anchor: 2, news: 3, job: 4, guardian: 5, patrol: 6 };

  // ---------- 身体和腿
  // 真蜘蛛的样子：8 条腿长在头胸部四周，前两对朝前、后两对朝后；大腿往外上拱，小腿长、微微弯，末端一小节爪
  const SC = 1.6;                                        // 整只放大（用户：再夸张一点）
  const A = 46 * SC, B = 56 * SC;                        // 腿长约为身体的 3 倍（照视频）
  const MOUNT = [[8, 4], [3, 4], [-3, 4], [-9, 4]];          // 腿沿着细长方块身体的两边长出来（照用户视频）
  const REST = [[80, 34], [32, 74], [-30, 76], [-76, 44]];
  const legs = [];
  for (const side of [1, -1]) for (let i = 0; i < 4; i++)
    legs.push({ side, i, m: [MOUNT[i][0], MOUNT[i][1] * side], r: [REST[i][0], REST[i][1] * side], f: null, from: null, to: null, t: 1, grip: null, group: (i + (side > 0 ? 0 : 1)) % 2 });
  const sp = { x: W * 0.7, y: H * 0.5, a: Math.PI, v: 0 };
  let anchorX = sp.x;
  const bob = { x: 0, y: 0, a: 0 };                     // 身体自己微微晃（呼吸、往前倾），脚踩着不动，腿就会跟着弯
  const toWorld = ([x, y]) => {
    const a = sp.a + bob.a, cx = sp.x + bob.x, cy = sp.y + bob.y;
    x *= SC; y *= SC;
    return [cx + x * Math.cos(a) - y * Math.sin(a), cy + x * Math.sin(a) + y * Math.cos(a)];
  };
  let fidgetAt = 0;

  let grabs = [], grabsAt = 0;
  function scan(now) {
    if (now - grabsAt < 1200) return;
    grabsAt = now; grabs = [];
    for (const el of document.querySelectorAll('#app *')) {
      if (el.tagName === 'CANVAS' || el.children.length > 3) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 10 || r.height < 8 || r.width > 280 || r.height > 44 || r.bottom < 0 || r.top > H) continue;
      if (!(el.textContent || '').trim()) continue;
      grabs.push({ el, r });
    }
  }
  function nearestGrab(p, radius) {
    let best = null, bd = radius;
    for (const g of grabs) {
      const r = g.r, qx = Math.max(r.left, Math.min(p[0], r.right)), qy = Math.max(r.top, Math.min(p[1], r.bottom));
      let ex = qx, ey = qy;
      if (qx > r.left && qx < r.right && qy > r.top && qy < r.bottom) {
        const d = [qx - r.left, r.right - qx, qy - r.top, r.bottom - qy], k = d.indexOf(Math.min(...d));
        if (k === 0) ex = r.left; else if (k === 1) ex = r.right; else if (k === 2) ey = r.top; else ey = r.bottom;
      }
      const dd = Math.hypot(ex - p[0], ey - p[1]);
      if (dd < bd) { bd = dd; best = { g, p: [ex, ey] }; }
    }
    return best;
  }
  const st = document.createElement('style');
  st.textContent = `.sp-grab{outline:1px solid rgba(111,227,245,.8)!important;outline-offset:1px}
.sp-target{outline:1px solid ${CY}!important;outline-offset:2px;background-color:rgba(111,227,245,.14)!important}
.sp-problem{outline:1px solid ${PK}!important;outline-offset:3px}`;
  document.head.appendChild(st);
  function grip(el) { el.classList.add('sp-grab'); clearTimeout(el._spT); el._spT = setTimeout(() => el.classList.remove('sp-grab'), 900); }

  function ik(m, f, side, front) {
    const dx = f[0] - m[0], dy = f[1] - m[1];
    const d = Math.max(Math.abs(A - B) + 1, Math.min(Math.hypot(dx, dy), (A + B) * 0.999));
    const th = Math.atan2(dy, dx), ph = Math.acos((A * A + d * d - B * B) / (2 * A * d));
    const k1 = [m[0] + A * Math.cos(th + ph), m[1] + A * Math.sin(th + ph)], k2 = [m[0] + A * Math.cos(th - ph), m[1] + A * Math.sin(th - ph)];
    const lat = p => (-(p[0] - sp.x) * Math.sin(sp.a) + (p[1] - sp.y) * Math.cos(sp.a)) * side;   // 膝盖总是朝外拱起，不会折到身体下面
    const fwd = p => ((p[0] - m[0]) * Math.cos(sp.a) + (p[1] - m[1]) * Math.sin(sp.a)) * (front ? 1 : -1);
    const score = p => lat(p) + 0.7 * fwd(p);                       // 膝盖朝外，前腿的膝盖偏前、后腿偏后，腿之间不交叉
    return score(k1) > score(k2) ? k1 : k2;
  }

  // ---------- 任务队列（只来自真实事件）
  let seen = null, queue = [], cur = null, dwellUntil = 0, problems = [], lastSpot = null;
  const threads = [], log = [];
  let caption = '', captionAt = 0;
  function enqueue(item) { queue.push(item); queue.sort((a, b) => (PRIORITY[a.kind] ?? 9) - (PRIORITY[b.kind] ?? 9) || a.seq - b.seq); }
  let seq = 0;
  function ingest(data) {
    const ev = data.events || [];
    const g = data.guardian || {};
    problems = g.problems || [];
    if (seen === null) {                       // 第一次打开：每类真事各取最近一件，走最近的三类
      seen = new Set(ev.map(e => e.id));
      const latest = {};
      ev.forEach(e => { latest[e.kind] = e; });
      Object.values(latest).sort((a, b) => a.at < b.at ? -1 : 1).slice(-3).forEach(e => enqueue({ ...e, seq: seq++ }));
      return;
    }
    for (const e of ev) {
      if (seen.has(e.id)) continue;
      seen.add(e.id);
      if (e.kind === 'guardian') {           // 守护者这次真的检查过的几类，依次巡一遍
        (g.patrol || []).filter(p => p.ok > 0).forEach(p => enqueue({ id: e.id + ':' + p.check, kind: 'patrol', target: p.target, text: `巡检 ${p.check.replace('check_', '')} · 通过 ${p.ok}`, at: e.at, seq: seq++ }));
      }
      enqueue({ ...e, seq: seq++ });
    }
  }

  function setTargetClass(el, on) { if (el) el.classList.toggle('sp-target', on); }
  function nextTask(now) {
    if (cur && now < dwellUntil) return cur;
    if (cur) { setTargetClass(cur.el, false); cur = null; }
    while (queue.length) {
      const t = queue.shift();
      const el = targetEl(t.target);
      if (!el) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.bottom < 0 || r.top > H) continue;
      t.el = el; t.arrived = false;
      cur = t; dwellUntil = Infinity;
      caption = t.text || ''; captionAt = now;
      return cur;
    }
    return null;
  }
  function restPoint() {
    const p = problems[0];
    const el = targetEl(p ? p.target : 'guardian');
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return [(r.left + r.right) / 2, (r.top + r.bottom) / 2];
  }

  // ---------- 主循环
  let last = performance.now();
  function frame(now) {
    const dt = Math.min((now - last) / 1000, 0.05); last = now;
    if (!on || document.hidden) { requestAnimationFrame(frame); return; }
    scan(now);
    for (const el of document.querySelectorAll('.sp-problem')) el.classList.remove('sp-problem');
    for (const p of problems) { const el = targetEl(p.target); if (el) el.classList.add('sp-problem'); }

    const task = still ? null : nextTask(now);
    let goal = null, stop = 6;
    if (task) { const r = task.el.getBoundingClientRect(); goal = [(r.left + r.right) / 2, Math.min(Math.max((r.top + r.bottom) / 2, 20), H - 20)]; }
    else if (!still) { goal = restPoint(); stop = 14; }
    let want = 0;
    if (goal) {
      const dx = goal[0] - sp.x, dy = goal[1] - sp.y, d = Math.hypot(dx, dy);
      if (d > stop) {
        const da = ((Math.atan2(dy, dx) - sp.a + Math.PI * 3) % (Math.PI * 2)) - Math.PI;
        sp.a += Math.max(-2.6 * dt, Math.min(2.6 * dt, da));
        want = Math.min(150, 40 + d * 1.2) * Math.max(0.2, Math.cos(da));
      } else if (task && !task.arrived) {
        task.arrived = true;
        dwellUntil = now + (task.kind === 'patrol' ? 900 : task.kind === 'news' || task.kind === 'problem' ? 3200 : 2200);
        setTargetClass(task.el, true);
        if (lastSpot) threads.push({ a: lastSpot, b: [sp.x, sp.y], t: now });
        lastSpot = [sp.x, sp.y];
        if (threads.length > 24) threads.shift();
        if (task.kind !== 'patrol') {
          log.unshift({ at: task.at || new Date().toISOString(), text: task.text, kind: task.kind });   // 事件本身的真实时间
          log.length = Math.min(log.length, 5);
          renderLog();
        }
      }
    }
    sp.v += (want - sp.v) * Math.min(1, dt * 6);
    sp.x = Math.max(20, Math.min(W - 20, sp.x + Math.cos(sp.a) * sp.v * dt));
    sp.y = Math.max(20, Math.min(H - 20, sp.y + Math.sin(sp.a) * sp.v * dt));
    anchorX += (sp.x - anchorX) * Math.min(1, dt * 0.6);

    const stepping = [0, 0];
    for (const L of legs) if (L.t < 1) stepping[L.group]++;
    const lead = 0.22 * sp.v / SC;
    for (const L of legs) {
      const home = toWorld([L.r[0] + lead, L.r[1]]);
      if (!L.f) { L.f = home; continue; }
      if (L.t < 1) {
        L.t = Math.min(1, L.t + dt / (L.dur || 0.16));
        const e = L.t * L.t * (3 - 2 * L.t), lift = Math.sin(Math.PI * L.t);
        const mw0 = toWorld(L.m);
        const bx = L.from[0] + (L.to[0] - L.from[0]) * e, by = L.from[1] + (L.to[1] - L.from[1]) * e;
        L.f = [bx + (mw0[0] - bx) * 0.28 * lift, by + (mw0[1] - by) * 0.28 * lift];   // 抬脚：脚往回收，膝盖折起来
        L.lift = lift;
        if (L.t === 1 && L.grip) grip(L.grip);
        continue;
      }
      const far = Math.hypot(L.f[0] - home[0], L.f[1] - home[1]);
      const mw = toWorld(L.m), reach = Math.hypot(L.f[0] - mw[0], L.f[1] - mw[1]);
      const urgent = reach > (A + B) * 0.95, tidy = sp.v < 4 && far > 14 * SC && stepping[0] + stepping[1] === 0;
      if (urgent || tidy || (far > 34 * SC && stepping[1 - L.group] === 0)) {
        let hit = nearestGrab(home, 24 * SC);
        if (hit && legs.some(o => o !== L && o.f && Math.hypot(o.f[0] - hit.p[0], o.f[1] - hit.p[1]) < 20)) hit = null;
        L.from = L.f; L.to = hit ? hit.p : home; L.grip = hit ? hit.g.el : null; L.t = 0; L.dur = urgent ? 0.11 : 0.16; stepping[L.group]++;
      }
    }
    // 站着不动时：隔一会儿挪一条腿、换个落脚点（像在调整站姿），不会像钉死在那里
    if (sp.v < 4 && stepping[0] + stepping[1] === 0 && now > fidgetAt) {
      fidgetAt = now + 1400 + Math.random() * 2600;
      const L = legs[Math.floor(Math.random() * legs.length)];
      const j = toWorld([L.r[0] + (Math.random() - 0.5) * 22, L.r[1] + (Math.random() - 0.5) * 18 * L.side]);
      L.from = L.f; L.to = j; L.grip = null; L.t = 0; L.dur = 0.22;
    }
    // 身体：慢慢呼吸，走的时候往前倾、左右摆
    const tt = now / 1000, walk = Math.min(1, sp.v / 120);
    bob.x = Math.cos(sp.a) * (1.2 * Math.sin(tt * 1.6) + 4 * walk) ;
    bob.y = Math.sin(sp.a) * (1.2 * Math.sin(tt * 1.6) + 4 * walk) + 0.8 * Math.sin(tt * 2.3);
    bob.a = 0.035 * Math.sin(tt * 1.1) + 0.06 * walk * Math.sin(tt * 9);

    // ---- 画
    ctx.clearRect(0, 0, W, H);
    // 走过的路网不画了（用户 2026-12-10："蜘蛛走过的路网不要有了"）
    const fx = Math.cos(sp.a + bob.a), fy = Math.sin(sp.a + bob.a);                  // 身体朝向（前）和侧向
    const lateral = (q, o) => (-(q[0] - o[0]) * fy + (q[1] - o[1]) * fx);
    // ===== 照用户给的视频（rybinfx "Web crawlers"）：细长方块身体 + 头上一个青色圆点；
    // 每条腿两节直线（大腿、小腿），膝盖和脚各一个红点；膝盖不算"正确"位置，而是软软地被身体带着晃（瘫软）。
    const LEG = 'rgba(160,186,228,.85)', JOINT = '#e5445f';
    ctx.lineCap = 'round'; ctx.lineJoin = 'miter';
    const dot = (q, r, col) => { ctx.fillStyle = col; ctx.beginPath(); ctx.arc(q[0], q[1], r, 0, Math.PI * 2); ctx.fill(); };
    for (const L of legs) {
      const c = toWorld(L.m);
      let foot = L.f;
      if (L.i === 0 && L.t >= 1 && sp.v < 4 && cur && cur.arrived) {               // 到了目标：前腿在上面点一点
        const w = 0.5 + 0.5 * Math.sin(now / 180 + (L.side > 0 ? 0 : 1.7));
        foot = [L.f[0] + (c[0] - L.f[0]) * 0.18 * w, L.f[1] + (c[1] - L.f[1]) * 0.18 * w];
      }
      // 三节腿（用户："腿变成3节式"）：身体 → 关节1 → 关节2 → 脚，三节长度固定；两个关节都软软地随身体晃、略下垂
      const SEG = [(A + B) * 0.36, (A + B) * 0.36, (A + B) * 0.34];
      if (!L.kn) {
        L.kn = [0.33, 0.66].map((u, j) => {
          const k0 = ik(c, foot, L.side, L.i < 2), base = j === 0 ? k0 : [(k0[0] + foot[0]) / 2, (k0[1] + foot[1]) / 2];
          return { p: base.slice(), o: base.slice() };
        });
      }
      for (const q of L.kn) {                                                         // 惯性 + 一点下垂
        const vx = (q.p[0] - q.o[0]) * 0.86, vy = (q.p[1] - q.o[1]) * 0.86;
        q.o = q.p.slice(); q.p = [q.p[0] + vx, q.p[1] + vy + 180 * dt * dt];
      }
      const pts = [c, L.kn[0].p, L.kn[1].p, foot];
      for (let it = 0; it < 12; it++) {                                               // 每节长度不变（两头钉住）
        for (let j = 0; j < 3; j++) {
          const a1 = pts[j], a2 = pts[j + 1], dx = a2[0] - a1[0], dy = a2[1] - a1[1], d = Math.hypot(dx, dy) || 1e-6;
          const diff = (d - SEG[j]) / d, w1 = j === 0 ? 0 : (j === 2 ? 1 : 0.5), w2 = 1 - w1;
          if (w1) { a1[0] += dx * diff * w1; a1[1] += dy * diff * w1; }
          if (w2) { a2[0] -= dx * diff * w2; a2[1] -= dy * diff * w2; }
        }
      }
      L.kn[0].p = pts[1]; L.kn[1].p = pts[2];
      ctx.strokeStyle = LEG; ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.moveTo(c[0], c[1]); ctx.lineTo(pts[1][0], pts[1][1]); ctx.lineTo(pts[2][0], pts[2][1]); ctx.lineTo(foot[0], foot[1]); ctx.stroke();
      dot(pts[1], 3, JOINT); dot(pts[2], 2.6, JOINT); dot(foot, L.t < 1 ? 2.4 : 3.2, JOINT);
    }
    const rect = [[14, -5], [14, 5], [-22, 5], [-22, -5]].map(toWorld);           // 身体：细长方块
    ctx.fillStyle = '#0b1230'; ctx.strokeStyle = '#4a68e0'; ctx.lineWidth = 1.6;
    ctx.beginPath(); rect.forEach((r, i) => i ? ctx.lineTo(r[0], r[1]) : ctx.moveTo(r[0], r[1])); ctx.closePath(); ctx.fill(); ctx.stroke();
    dot(toWorld([9, 0]), 3.2, '#7fe3e6');                                          // 头上的青色圆点
    if (caption && now - captionAt < 6000) {                                         // 正在做什么
      ctx.font = '10px ui-monospace, "SF Mono", Menlo, monospace';
      const txt = caption.length > 46 ? caption.slice(0, 45) + '…' : caption, w = ctx.measureText(txt).width + 12;
      const x = Math.min(Math.max(sp.x - w / 2, 6), W - w - 6), y = sp.y > 240 ? sp.y - 230 : sp.y + 210;   // 放在腿外面
      ctx.fillStyle = 'rgba(6,16,28,.88)'; ctx.fillRect(x, y, w, 17);
      ctx.strokeStyle = 'rgba(111,227,245,.7)'; ctx.lineWidth = 1; ctx.strokeRect(x + 0.5, y + 0.5, w - 1, 16);
      ctx.fillStyle = CY; ctx.fillText(txt, x + 6, y + 12);
    }
    requestAnimationFrame(frame);
  }

  // ---------- 守护者栏和新闻栏
  function renderLog() {
    const el = $('gdLog');
    if (el) el.innerHTML = log.map(l => `<div class="gl"><span>${et(l.at).slice(6)}</span><b class="${l.kind === 'problem' ? 'bad' : ''}">${esc(l.text)}</b></div>`).join('') || '<div class="gl"><span>—</span><b>等真实事件</b></div>';
  }
  let newsIds = new Set();
  function render(data) {
    const g = data.guardian || {};
    if ($('gdRun')) {
      $('gdRun').textContent = g.checked_at ? `${et(g.checked_at)} ET · ${ago(g.checked_at)}` : '读不到';
      $('gdOk').textContent = g.checks_ok != null ? `${g.checks_ok} 项${g.repairs_off ? ' · 只报警' : ' · 可自动修'}` : '—';
      const n = (g.problems || []).length;
      $('gdProb').textContent = n ? `${n} 个` : '没有'; $('gdProb').className = n ? 'bad' : 'ok';
      $('gdProbList').innerHTML = (g.problems || []).map(p => `<div class="gp">${esc(p.text)}</div>`).join('');
    }
    const h = data.helm || {};
    if ($('helmHead')) {
      $('helmDay').textContent = h.day ? `${h.day.slice(5)} 收盘` : '还没有';
      $('helmHead').textContent = h.headline || 'Helm 还没写结论';
      $('helmHead').className = /^偏空/.test(h.headline || '') ? 'bear' : /^偏多/.test(h.headline || '') ? 'bull' : '';
      $('helmBody').innerHTML = (h.actions || []).map(a => `<div class="hl"><b>明天 ·</b> ${esc(a)}</div>`).join('')
        + (h.watch || []).map(w => `<div class="hl w">要盯 · ${esc(w)}</div>`).join('');
    }
    const news = data.news || {};
    const items = (news.items || []).slice(0, 30);
    const sys = (news.system || {}).items || [];
    const okSrc = Object.entries(news.sources || {}).filter(([, v]) => v.ok).length, allSrc = Object.keys(news.sources || {}).length;
    const slots = (news.system || {}).slots || [];
    if ($('newsSrc')) $('newsSrc').textContent = slots.length ? `系统算法 · ${slots[slots.length - 1].slice(5)}` : '系统算法读不到';
    const list = $('newsList');
    if (list) {
      const fresh = new Set();
      const row = (it, isNew) => `<a class="nw${it.system ? ' sys' : ''}${isNew ? ' new' : ''}" data-news-id="${esc(it.id)}" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">
<div class="nh"><span class="nt">${esc(et(it.published))}</span><span class="ns">${esc(it.source)}</span>${(it.tags || []).slice(0, 3).map(t => `<span class="ng">${esc(t)}</span>`).join('')}</div>
<div class="ni">${esc(it.title)}</div></a>`;
      const sysHtml = sys.map(it => { const isNew = newsIds.size > 0 && !newsIds.has(it.id); return row(it, isNew); }).join('')
        || '<div class="gl"><span>—</span><b>系统算法这几个时段没选出新闻</b></div>';
      const pubHead = `<div class="nsub">公开补充 · 每 3 分钟 · ${okSrc}/${allSrc} 个来源${news.status === 'PENDING' ? ' · 正在抓取' : ''}</div>`;
      sys.forEach(it => newsIds.add(it.id));
      list.innerHTML = `<div class="nsub first">量化系统新闻算法 · 辩论时段抓取并筛选</div>` + sysHtml + pubHead + items.map(it => {
        const isNew = !it.initial && !newsIds.has(it.id) && newsIds.size > 0;
        if (isNew) fresh.add(it.id);
        return `<a class="nw${isNew ? ' new' : ''}" data-news-id="${esc(it.id)}" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">
<div class="nh"><span class="nt">${esc(et(it.published))}</span><span class="ns">${esc(it.source)}</span>${(it.tags || []).slice(0, 3).map(t => `<span class="ng">${esc(t)}</span>`).join('')}</div>
<div class="ni">${esc(it.title)}</div></a>`;
      }).join('') || '<div class="gl"><span>—</span><b>还没有抓到有用的新闻</b></div>';
      items.forEach(it => newsIds.add(it.id));
    }
  }
  async function poll() {
    try {
      const r = await fetch('/api/spider', { headers: { 'X-Neural-Local': 'read-only-v1' }, cache: 'no-store' });
      if (!r.ok) throw new Error(r.status);
      const data = await r.json();
      render(data); ingest(data);
    } catch (e) {
      if ($('gdRun')) $('gdRun').textContent = '读不到 Guardian 状态';
    }
  }
  renderLog();
  poll(); setInterval(poll, 4000);
  window.__spider = { sp, legs, queue: () => queue, cur: () => cur };
  requestAnimationFrame(frame);
})();
