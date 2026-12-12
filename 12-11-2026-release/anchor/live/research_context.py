"""Optional report context. This module has no order or network dependencies."""
import json
from datetime import date
from pathlib import Path


def render_context(path, *, as_of):
    snapshot = json.loads(Path(path).read_text(encoding='utf-8'))
    cutoff = date.fromisoformat(as_of)
    lines = ['研究观察｜信用压力与 AI 现金流']
    for name, label in [('BAA10Y', 'Baa 信用利差'), ('BAMLH0A0HYM2', '高收益债利差')]:
        item = snapshot['credit'].get(name)
        age = (cutoff - date.fromisoformat(item['observation_date'])).days if item else -1
        if not 0 <= age <= 5 or item['available_date'] > as_of:
            lines.append(f'{label}：待更新')
            continue
        lines.append(f'{label} {item["percent"]:.2f}%｜20 日 {item["change_bp"]:+.0f} bp｜{item["observation_date"]}')
    for ticker, item in snapshot['issuers'].items():
        if item and item['filed'] < as_of and 0 <= (cutoff-date.fromisoformat(item['end'])).days <= 170:
            lines.append(f'{ticker} 过去12个月 FCF {item["fcf"]/1e9:+.1f}B 美元｜截至 {item["end"]}')
    return '\n'.join(lines)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot')
    parser.add_argument('--as-of', required=True)
    args = parser.parse_args()
    print(render_context(args.snapshot, as_of=args.as_of))
