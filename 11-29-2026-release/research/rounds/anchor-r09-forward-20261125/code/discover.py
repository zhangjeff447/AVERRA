"""第一步：只读列出 Robinhood 官方 MCP 的全部工具名称和参数格式，保存到 tools.json，并打印与期权、行情有关的工具。
不调用任何工具，只执行 tools/list。"""
import json
from pathlib import Path
from rh_readonly import ReadOnlyMCP
HERE = Path(__file__).resolve().parent
tools = ReadOnlyMCP().list_tools()
(HERE/'tools.json').write_text(json.dumps(tools, indent=1, ensure_ascii=False))
print(f'共 {len(tools)} 个工具，已保存 tools.json')
for t in tools:
    n = t.get('name', '')
    if any(k in n for k in ('option', 'quote', 'chain', 'market', 'historical', 'instrument')):
        props = list(((t.get('inputSchema') or {}).get('properties') or {}).keys())
        print(f'  {n}: {props}')
