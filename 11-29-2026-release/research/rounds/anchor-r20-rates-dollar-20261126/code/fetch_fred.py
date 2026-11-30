"""R20 数据：10 年期/2 年期美债收益率 + 美元指数，存到本文件夹 data/（外置盘）。只读公开数据。
顺序：FRED（重试 3 次）→ 收益率改用美国财政部官网逐年 CSV → 美元改用 Alpaca 的 UUP 日线（需 --env）。
用法：/usr/bin/python3 -B fetch_fred.py [--env 路径/.env]"""
import urllib.request, pathlib, hashlib, datetime, csv, io, sys, time
HERE = pathlib.Path(__file__).resolve().parent; OUT = HERE/'data'; OUT.mkdir(exist_ok=True)
UA = {'User-Agent': 'Mozilla/5.0 (Macintosh) research-readonly', 'Accept': 'text/csv,*/*'}
def get(url, tries=3, timeout=90):
    for k in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()
        except Exception as e:
            print(f'  第 {k+1} 次失败：{type(e).__name__} {e}'[:160]); time.sleep(5*(k+1))
    return None
def save(name, rows, source):
    rows = sorted(r for r in rows if r[1] not in ('', '.', None))
    text = 'date,value\n' + ''.join(f'{d},{v}\n' for d, v in rows)
    (OUT/f'{name}.csv').write_text(text); (OUT/f'{name}.source.txt').write_text(source + '\n')
    print(f'{name}: {len(rows)} 行 {rows[0][0]} 至 {rows[-1][0]}，来源 {source}，sha256 {hashlib.sha256(text.encode()).hexdigest()[:12]}')
def fred(sid):
    print(f'FRED {sid} …')
    raw = get(f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd=2014-01-01')
    if not raw: return False
    lines = raw.decode().strip().splitlines()
    if len(lines) < 1000 or not lines[0].lower().startswith(('observation_date', 'date')): print('  返回内容异常'); return False
    save(sid, [tuple(l.split(',')[:2]) for l in lines[1:]], 'FRED ' + sid); return True
def treasury():
    print('美国财政部 逐年收益率 …'); t10, t2 = [], []
    for y in range(2014, datetime.date.today().year + 1):
        url = (f'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all'
               f'?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv')
        raw = get(url)
        if not raw: raise SystemExit(f'财政部 {y} 年下载失败，请稍后重跑')
        for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
            d = datetime.datetime.strptime(r['Date'], '%m/%d/%Y').date().isoformat()
            t10.append((d, r.get('10 Yr', ''))); t2.append((d, r.get('2 Yr', '')))
        print(f'  {y} 年 ok')
    save('DGS10', t10, 'US Treasury daily par yield curve 10 Yr'); save('DGS2', t2, 'US Treasury daily par yield curve 2 Yr')
def uup(env):
    sys.path.insert(0, str(HERE.parent/'SP500-data-20261125'))
    import sp500_download as S
    c = S.Client(S.credentials(env))
    rows = c.bars('UUP', '1Day', '2014-01-01T00:00:00Z', datetime.datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'), 'all')
    save('UUP', [(b['t'][:10], b['c']) for b in rows], 'Alpaca SIP UUP 日线 all 复权收盘（美元指数替代）')
if __name__ == '__main__':
    env = sys.argv[sys.argv.index('--env')+1] if '--env' in sys.argv else None
    ok10 = fred('DGS10'); ok2 = ok10 and fred('DGS2')
    if not (ok10 and ok2): treasury()
    if not fred('DTWEXBGS'):
        if not env: raise SystemExit('美元指数 FRED 失败：请加 --env 路径/.env 用 Alpaca 下载 UUP 替代')
        uup(env)
    print('完成', datetime.datetime.now().isoformat(timespec='seconds'), '→', OUT)
