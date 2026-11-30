"""只读：列出 agent 账户当前的全部股票持仓，并单独标出 VOO/SMH 以外的标的（例如旧策略的 QQQ/TQQQ）。
只开放 get_accounts、get_equity_positions 两个读取工具；账号只显示后四位。结果同时写入本目录 positions.json。"""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from rh_readonly import ReadOnlyMCP
HERE = Path(__file__).resolve().parent
CORE = {'VOO', 'SMH'}
mcp = ReadOnlyMCP(('get_accounts', 'get_equity_positions'))
data = lambda x: x.get('data', x) if isinstance(x, dict) else {}
accts = [a for a in data(mcp.call('get_accounts', {})).get('accounts') or [] if a.get('agentic_allowed') is True]
if len(accts) != 1: raise SystemExit(f'可由 agent 交易的账户不是唯一的：{len(accts)}')
acct = accts[0]['account_number']
rows, cursor = [], None
for _ in range(50):
    args = {'account_number': acct, 'nonzero': True}
    if cursor: args['cursor'] = cursor
    page = data(mcp.call('get_equity_positions', args))
    rows += page.get('positions') or []
    cursor = page.get('next')
    if not cursor: break
out = [dict(symbol=p.get('symbol'), quantity=p.get('quantity'), average_buy_price=p.get('average_buy_price'),
            available_to_sell=p.get('shares_available_for_sells'), type=p.get('type')) for p in rows]
(HERE/'positions.json').write_text(json.dumps(dict(account='••' + acct[-4:], as_of=datetime.now(ZoneInfo('America/New_York')).isoformat(),
                                                   positions=out), indent=1, ensure_ascii=False))
print(f"账户 ••{acct[-4:]}，共 {len(out)} 个持仓")
for p in sorted(out, key=lambda x: x['symbol'] or ''):
    flag = '' if p['symbol'] in CORE else '   <-- 非核心'
    print(f"  {p['symbol']:6s} 数量 {p['quantity']:>14s}  平均成本 {p['average_buy_price']}{flag}")
others = [p['symbol'] for p in out if p['symbol'] not in CORE]
print('结论：', ('有非核心持仓 ' + ', '.join(others)) if others else '只有 VOO/SMH，没有 TQQQ/QQQ 等旧策略遗留')
