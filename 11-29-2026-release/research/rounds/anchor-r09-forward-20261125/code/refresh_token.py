"""在授权临近过期时，用实盘服务自己的加锁刷新函数（anchor_oauth.refresh_rejected）换一次新令牌。
- 与实盘服务共用 .anchor-oauth.lock，不会并发改写；如果别的进程刚刷新过，直接沿用，不重复刷新。
- 不打印令牌，只打印新的到期时间。"""
import json, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
LIVE = HERE.parents[1]/'Agent Operations'/'quant-anchor-cutover-live-20261124'/'candidate'
sys.path.insert(0, str(LIVE))
from anchor_oauth import refresh_rejected      # 与实盘服务同一份代码（live-release 已记录哈希）
import rh_readonly as r
url = r.server_url()
cred = r.CONFIG.with_name('.credentials.json')
rec = [v for v in json.loads(cred.read_text()).values()
       if isinstance(v, dict) and v.get('server_name') == r.SERVER_NAME and v.get('server_url') == url]
if len(rec) != 1: raise SystemExit('找不到唯一的 Robinhood MCP 授权')
left = (rec[0].get('expires_at', 0)/1000 - time.time())/60
if left > 10:
    print(f'令牌还有 {left:.0f} 分钟才过期，无需刷新'); raise SystemExit(0)
refresh_rejected(r.CONFIG, r.SERVER_NAME, url, rec[0].get('access_token'))
rec = [v for v in json.loads(cred.read_text()).values()
       if isinstance(v, dict) and v.get('server_name') == r.SERVER_NAME and v.get('server_url') == url][0]
print(f"已刷新，新令牌约 {(rec['expires_at']/1000 - time.time())/60:.0f} 分钟后到期")
