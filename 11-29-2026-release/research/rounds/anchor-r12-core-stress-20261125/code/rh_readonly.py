"""R09 前瞻记录用的 Robinhood 官方 MCP 只读连接（标准库实现）。
- 复用 Codex 已保存的 Robinhood MCP 授权：读取 config.toml 的服务器地址和 .credentials.json 的访问令牌。
- 只读：不刷新、不改写授权文件（刷新交给正在运行的实盘服务，避免并发改写）；令牌临近过期时直接退出。
- 白名单：只允许 tools/list 和名单内的 get_ 读取工具；任何下单、撤单、审核类工具在发出请求前就被拒绝。
- 不打印、不保存令牌。
"""
import json, os, re, time
from pathlib import Path
from urllib.request import Request, HTTPRedirectHandler, build_opener

SERVER_NAME = os.environ.get('R09_MCP_SERVER', 'robinhood-trading')
CONFIG = Path(os.environ.get('R09_CODEX_CONFIG', str(Path.home()/'.codex'/'config.toml'))).expanduser()
DENY = re.compile(r'(^|_)(place|cancel|review|replace|submit|approve|transfer|withdraw|deposit|modify|create|delete|update|exercise|add|remove|set|enable|disable)(_|$)', re.I)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None

def server_url():
    text = CONFIG.read_text(encoding='utf-8')
    block = re.search(r'^\[mcp_servers\.["\']?' + re.escape(SERVER_NAME) + r'["\']?\]\s*$(.*?)(?=^\[|\Z)', text, re.M | re.S)
    if not block: raise SystemExit(f'config.toml 中找不到 [mcp_servers.{SERVER_NAME}]，可用 R09_CODEX_CONFIG / R09_MCP_SERVER 指定')
    m = re.search(r'^\s*url\s*=\s*["\']([^"\']+)["\']', block.group(1), re.M)
    if not m or not m.group(1).startswith('https://'): raise SystemExit('MCP 服务器地址缺失或不是 https')
    return m.group(1)

def access_token(url):
    path = CONFIG.with_name('.credentials.json')
    if path.stat().st_mode & 0o077: raise SystemExit('授权文件权限过宽，拒绝读取')
    creds = json.loads(path.read_text(encoding='utf-8'))
    hits = [v for v in creds.values() if isinstance(v, dict) and v.get('server_name') == SERVER_NAME and v.get('server_url') == url]
    if len(hits) != 1: raise SystemExit('找不到唯一的 Robinhood MCP 授权')
    rec = hits[0]
    if not isinstance(rec.get('expires_at'), (int, float)) or rec['expires_at'] <= (time.time() + 120) * 1000:
        raise SystemExit('TOKEN_NEAR_EXPIRY：本次跳过，不自行刷新（由实盘服务刷新）')
    return rec['access_token']

class ReadOnlyMCP:
    def __init__(self, allowed=()):
        self.url = server_url()
        self.allowed = frozenset(allowed)
        self.headers = {'Accept': 'application/json, text/event-stream', 'Content-Type': 'application/json',
                        'Authorization': 'Bearer ' + access_token(self.url)}
        self.opener = build_opener(NoRedirect()); self.rid = 0; self.ready = False

    def _post(self, msg):
        req = Request(self.url, data=json.dumps(msg).encode(), headers=self.headers, method='POST')
        with self.opener.open(req, timeout=30) as r:
            body, hdr = r.read(), r.headers
        sid = hdr.get('Mcp-Session-Id') or hdr.get('mcp-session-id')
        if sid: self.headers['Mcp-Session-Id'] = sid
        if 'text/event-stream' in hdr.get('Content-Type', ''):
            data = None
            for line in body.decode('utf-8', 'replace').splitlines():
                if line.startswith('data:'):
                    try: data = json.loads(line[5:].strip())
                    except json.JSONDecodeError: pass
            return data
        return json.loads(body) if body else None

    def _rpc(self, method, params=None):
        self.rid += 1
        msg = {'jsonrpc': '2.0', 'id': self.rid, 'method': method}
        if params is not None: msg['params'] = params
        res = self._post(msg)
        if isinstance(res, dict) and res.get('error'): raise RuntimeError(f'MCP {method} 失败: {res["error"]}')
        return res.get('result') if isinstance(res, dict) else res

    def _init(self):
        if self.ready: return
        self._rpc('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {}, 'clientInfo': {'name': 'averra-r09-readonly', 'version': '1.0'}})
        self._post({'jsonrpc': '2.0', 'method': 'notifications/initialized', 'params': {}})
        self.headers['MCP-Protocol-Version'] = '2025-03-26'; self.ready = True

    def list_tools(self):
        self._init(); tools, cursor = [], None
        for _ in range(20):
            res = self._rpc('tools/list', {'cursor': cursor} if cursor else {}) or {}
            tools += res.get('tools', []); cursor = res.get('nextCursor')
            if not cursor: return tools
        raise RuntimeError('tools/list 分页异常')

    def call(self, name, args):
        if name not in self.allowed or not name.startswith('get_') or DENY.search(name.replace('get_', '', 1)):
            raise PermissionError('R09 只读白名单拒绝: ' + name)
        self._init()
        res = self._rpc('tools/call', {'name': name, 'arguments': args})
        if isinstance(res, dict) and res.get('isError'): raise RuntimeError(f'{name} 返回错误: {json.dumps(res)[:400]}')
        if isinstance(res, dict) and res.get('structuredContent') is not None: return res['structuredContent']
        for item in (res or {}).get('content', []) if isinstance(res, dict) else []:
            if item.get('type') == 'text':
                try: return json.loads(item['text'])
                except (KeyError, json.JSONDecodeError): pass
        return res
