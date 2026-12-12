"""蜘蛛（守护者）要去的地方：全部来自真实记录，只读。

- 守护者 v2：~/averra-guardian-v2/state/status.json（最近一次巡检、各类检查通过数、当前问题、修复）和每次巡检的日志行。
- Anchor 实盘：cycles.jsonl 最后几次循环、journal.sqlite 最近成交（只读打开）。
- 定时任务：按守护者清单里每个任务"跑完该留下的文件"，看它今天什么时候真的写出来了。
- 新闻：新抓到的有用新闻。
每个事件带真实时间和页面上的去处（target），前端蜘蛛按事件爬过去。"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3

HOME = Path.home()
G = HOME / '.codex/.chatgpt-projects/<PROJECT>'
GUARD = HOME / 'averra-guardian-v2'
HELM = HOME / 'averra-helm'
LIVE = G / 'state/quant-anchor-live'
ET_OFFSET = None

JOB_TARGET = {
    'com.averra.option-walls': 'market', 'com.averra.r09.forward': 'market', 'com.averra.market-odds': 'vxn',
    'com.averra.etf.duo-analysis-reporter': 'debate', 'com.averra.daily-shadow-check': 'flow',
    'com.averra.anchor-forward': 'flow', 'com.averra.c11-forward': 'flow', 'com.averra.b2-forward': 'flow',
    'com.averra.l2-forward': 'flow', 'com.averra.fomc-pre2pm': 'vxn', 'com.averra.moomoo-health': 'guardian',
}
CHECK_TARGET = [('check_services', 'guardian'), ('check_scheduled', 'flow'), ('check_reporter_windows', 'debate'),
                ('check_anchor', 'decision'), ('check_core_dca', 'core'), ('check_frozen', 'decision'),
                ('check_backups', 'guardian'), ('check_disks', 'guardian'), ('check_calendar', 'guardian')]


def problem_target(key, text):
    k = key.lower()
    if k.startswith('window:') or '辩论' in text or '报告' in text:
        return 'debate'
    if k.startswith('core:') or '定投' in text:
        return 'core'
    if 'anchor' in k or '实盘' in text or '现金' in text:
        return 'decision'
    if 'observer' in k or 'neural' in k:
        return 'guardian'
    if k.startswith('sched:') or k.startswith('job:'):
        for label, t in JOB_TARGET.items():
            if label in key:
                return t
        return 'flow'
    return 'guardian'


def tail_lines(path, size=8192):
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            n = f.tell()
            f.seek(max(0, n - size))
            data = f.read().decode('utf-8', 'replace')
    except OSError:
        return []
    lines = data.splitlines()
    return lines[1:] if n > size else lines


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def expand(p, day, month):
    return Path(p.replace('{G}', str(G)).replace('{date}', day).replace('{month}', month)).expanduser()


class SpiderFeed:
    def __init__(self, news=None, guard=GUARD, live=LIVE, clock=None, helm=HELM):
        self.news, self.guard, self.live, self.helm_home = news, Path(guard), Path(live), Path(helm)
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def guardian(self):
        try:
            s = json.loads((self.guard / 'state/status.json').read_text())
        except (OSError, ValueError):
            return dict(status='UNAVAILABLE')
        problems = [dict(key=k, text=v, target=problem_target(k, v)) for k, v in (s.get('problems') or {}).items()]
        return dict(status='AVAILABLE', checked_at=s.get('checked_at'), checks_ok=s.get('checks_ok'),
                    ok_by=s.get('ok_by') or {}, problems=problems, repairs=s.get('repairs') or [],
                    repairs_off=bool(s.get('repairs_off')), version=s.get('version'),
                    patrol=[dict(check=c, target=t, ok=(s.get('ok_by') or {}).get(c, 0)) for c, t in CHECK_TARGET])

    def helm(self):
        """舵手（~/averra-helm）最近一天封存的总结论，只读。"""
        files = sorted(p for p in (self.helm_home / 'state').glob('20*.json'))
        if not files:
            return dict(status='UNAVAILABLE')
        try:
            d = json.loads(files[-1].read_text())['payload']
            c = d['conclusion']
        except (OSError, ValueError, KeyError, TypeError):
            return dict(status='UNAVAILABLE')
        return dict(status='AVAILABLE', day=d.get('day'), made_at=d.get('made_at'), headline=c.get('headline'),
                    parts=c.get('parts') or {}, actions=c.get('actions') or [], watch=c.get('watch') or [],
                    agree=c.get('agree') or [], against=c.get('against') or [], missing=d.get('missing') or [])

    def events(self, g, h=None):
        ev = []
        now = self.clock()
        try:
            checked = iso(datetime.fromisoformat(g['checked_at']))   # 守护者写的是美东时间，统一成 UTC 才能排序
        except (KeyError, TypeError, ValueError):
            checked = None
        # 守护者每次巡检
        for line in tail_lines(self.guard / 'logs/launchd.out.log', 4096)[-6:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1].startswith('ok='):
                try:
                    at = datetime.fromisoformat(parts[0])
                except ValueError:
                    continue
                ev.append(dict(id='g:' + parts[0], at=iso(at), kind='guardian', target='guardian',
                               text='Guardian 巡检 ' + ' '.join(parts[1:4])))
        for p in g.get('problems', []):
            ev.append(dict(id='p:' + p['key'], at=checked, kind='problem', target=p['target'], text=p['text']))
        for i, r in enumerate(g.get('repairs', [])):
            ev.append(dict(id=f"r:{checked}:{i}", at=checked, kind='repair', target='guardian',
                           text='自动修复 ' + (r if isinstance(r, str) else json.dumps(r, ensure_ascii=False))[:80]))
        # Anchor 循环
        for line in tail_lines(self.live / 'cycles.jsonl', 16384)[-3:]:
            try:
                d = json.loads(line)
                at = datetime.fromisoformat(d['checked_at'])
            except (ValueError, KeyError, TypeError):
                continue
            reason = d.get('reason')
            ev.append(dict(id='c:' + d['checked_at'], at=iso(at), kind='anchor', target='decision',
                           text='量化循环 ' + str(d.get('status')) + (f'（{reason}）' if reason else '')))
        # 最近成交
        try:
            db = sqlite3.connect((self.live / 'journal.sqlite').resolve().as_uri() + '?mode=ro', uri=True, timeout=2)
            try:
                rows = db.execute("SELECT f.id, f.executed_at, COALESCE(json_extract(i.order_json,'$.symbol'), e.symbol), "
                                  "COALESCE(json_extract(i.order_json,'$.side'), e.side) FROM etf_fills f "
                                  "LEFT JOIN native_intents i ON i.ref = f.intent_id LEFT JOIN etf_intents e ON e.id = f.intent_id "
                                  "ORDER BY f.executed_at DESC LIMIT 4").fetchall()
            finally:
                db.close()
        except sqlite3.Error:
            rows = []
        for fid, at, sym, side in rows:
            try:
                t = datetime.fromisoformat(at)
            except (TypeError, ValueError):
                continue
            ev.append(dict(id='f:' + str(fid), at=iso(t), kind='fill', target='feed',
                           text=f"成交 {('买入' if (side or '').lower() == 'buy' else '卖出' if side else '')} {sym or ''}".strip()))
        # 定时任务今天真的写出来的文件
        try:
            reg = json.loads((self.guard / 'registry.json').read_text())
        except (OSError, ValueError):
            reg = {}
        local = now.astimezone()
        day, month = local.strftime('%Y-%m-%d'), local.strftime('%Y-%m')
        seen_paths = set()
        for job in reg.get('scheduled', []):
            path = job.get('path')
            if not path or path in seen_paths:
                continue
            seen_paths.add(path)
            try:
                mt = datetime.fromtimestamp(expand(path, day, month).stat().st_mtime, timezone.utc)
            except OSError:
                continue
            if now - mt > timedelta(hours=20):
                continue
            ev.append(dict(id=f"j:{job.get('label')}:{job.get('name')}:{int(mt.timestamp())}", at=iso(mt), kind='job',
                           target=JOB_TARGET.get(job.get('label'), 'flow'), text=f"{job.get('name')} 写出结果"))
        # 新闻：先是量化系统自己的新闻算法（辩论时段抓的），再是公开补充
        if self.news is not None:
            snap = self.news.snapshot()
            for it in (snap.get('system') or {}).get('items', [])[:12]:
                try:
                    got = datetime.fromisoformat(it.get('fetched_at') or '')
                except ValueError:
                    continue
                if now - got <= timedelta(hours=20):
                    ev.append(dict(id='sn:' + it['id'], at=iso(got), kind='news', target='news:' + it['id'],
                                   text='系统新闻 ' + it['title'][:66]))
            for it in snap['items'][:12]:
                if not it.get('initial'):
                    ev.append(dict(id='n:' + it['id'], at=it['first_seen'], kind='news', target='news:' + it['id'],
                                   text='新闻 ' + it['title'][:70]))
        if h and h.get('status') == 'AVAILABLE' and h.get('made_at'):
            try:
                ev.append(dict(id='h:' + h['day'] + ':' + h['made_at'], at=iso(datetime.fromisoformat(h['made_at'])),
                               kind='helm', target='helm', text='Helm 总结论 ' + str(h.get('headline'))))
            except ValueError:
                pass
        ev = [e for e in ev if e.get('at')]
        ev.sort(key=lambda e: e['at'])
        return ev[-40:]

    def snapshot(self):
        g = self.guardian()
        h = self.helm()
        return dict(generated_at=iso(self.clock()), guardian=g, helm=h, events=self.events(g, h),
                    news=self.news.snapshot() if self.news is not None else None)
