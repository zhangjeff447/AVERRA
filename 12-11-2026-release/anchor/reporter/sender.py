"""Existing ETF Telegram destination only; credentials never logged."""
import json
from pathlib import Path
from urllib.request import Request,urlopen,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError

from reporting import COMMUNITY_LABEL, DETAIL_BREAK, POLYMARKET_LABEL, REVIEW_SYMBOLS, SYMBOLS
from plain import condense
from research.market_odds import TABLE_TITLE

RESEARCH_TITLES = ('独立研究', 'ETF 独立研究')


def review_blocks(text):
    summary, divider, details = text.partition(DETAIL_BREAK)
    if not text.startswith(RESEARCH_TITLES) or not divider:
        return None
    lines = summary.splitlines()
    header = '标的｜复核结论'
    if header not in lines:
        return None
    index = lines.index(header)
    labels = REVIEW_SYMBOLS if lines[index+1:index+2] and lines[index+1].startswith('VOO｜') else SYMBOLS
    end = index+1+len(labels)
    if end<len(lines) and lines[end].startswith(POLYMARKET_LABEL+'｜'):
        labels += (POLYMARKET_LABEL,)
        end += 1
    if end<len(lines) and lines[end].startswith(COMMUNITY_LABEL+'｜'):
        labels += (COMMUNITY_LABEL,)
        end += 1
    rows = [line.partition('｜') for line in lines[index+1:end]]
    if tuple(symbol for symbol, _, _ in rows)!=labels or any(not label or not value.strip() for _,label,value in rows):
        return None
    cells = [[dict(text=label,is_header=True) for label in header.split('｜')]]
    cells.extend([dict(text=symbol,valign='top'),dict(text=value,valign='top')] for symbol,_,value in rows)
    def paragraphs(values):
        blocks = []
        i = 0
        while i < len(values):
            line = values[i]
            i += 1
            if line.strip():
                blocks.append(dict(type='paragraph', text=line))
            if line != TABLE_TITLE or i >= len(values) or not values[i].startswith('标的｜'):
                continue
            header = values[i].split('｜')
            if len(header) != 3:
                continue
            j = i+1
            market = []
            while j < len(values):
                row = values[j].split('｜')
                if len(row) != 3 or row[0] not in ('SPY','QQQ'):
                    break
                market.append([dict(text=entry.replace('；','\n'),valign='top') for entry in row])
                j += 1
            if market:
                blocks.append(dict(type='table',is_bordered=True,is_compact=True,
                                   cells=[[dict(text=entry,is_header=True) for entry in header],*market]))
                i = j
        return blocks
    return [*paragraphs(lines[:index]),dict(type='table',is_bordered=True,is_compact=True,cells=cells),
            *paragraphs(lines[end:]),
            dict(type='details',summary='详情｜点开展开',blocks=paragraphs(details.splitlines()))]


def post(token,method,payload):
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self,*unused):raise ValueError('redirect_denied')
    request=Request('https://api.telegram.org/bot'+token+'/'+method,
        data=json.dumps(payload).encode(),
        headers={'Content-Type':'application/json'},method='POST')
    try:
        with build_opener(NoRedirect()).open(request,timeout=15) as response:
            data=json.loads(response.read(65536))
        result = data.get('result',{})
        if data.get('ok') is True and isinstance(result.get('message_id'),int):
            receipt = dict(status='SENT',message_id=result['message_id'])
            if method=='sendRichMessage':
                blocks = (result.get('rich_message') or {}).get('blocks',[])
                def table_rows(items):
                    return [len(b.get('cells',[])) for b in items if b.get('type')=='table']
                expected = table_rows(payload['rich_message']['blocks'])
                receipt['native_table_confirmed'] = bool(expected) and table_rows(blocks) == expected
            return receipt
        return dict(status='UNKNOWN',reason='NO_CONFIRMED_RECEIPT')
    except HTTPError as error:
        # Explicit rejection can retry safely; ambiguous delivery never retries.
        if error.code==429:
            try:delay=int(json.loads(error.read(65536)).get('parameters',{}).get('retry_after',60))
            except Exception:delay=60
            return dict(status='RETRY',retry_after=max(1,min(delay,900)))
        return dict(status='FAILED' if 400<=error.code<500 else 'UNKNOWN',reason='HTTP_'+str(error.code))
    except Exception as error:
        return dict(status='UNKNOWN',reason=type(error).__name__)


def send(config_path,text,*,entities=None):
    path=Path(config_path)
    if path.is_symlink() or path.stat().st_mode & 0o077:
        return dict(status='FAILED',reason='CREDENTIAL_PERMISSIONS')
    secrets=json.loads(path.read_text())
    # Telegram gets the plain-language details; the stored report keeps every line.
    text = condense(text).removeprefix('ETF ') if text.startswith(RESEARCH_TITLES) else text
    blocks = review_blocks(text)
    if blocks:
        return post(secrets['token'],'sendRichMessage',dict(chat_id=secrets['chat_id'],rich_message=dict(blocks=blocks)))
    payload=dict(chat_id=secrets['chat_id'],text=text,disable_web_page_preview=True)
    if entities:
        payload['entities'] = entities
    summary, divider, details = text.partition(DETAIL_BREAK)
    if text.startswith(RESEARCH_TITLES) and divider and details:
        payload['entities']=[{'type':'expandable_blockquote',
                              'offset':len((summary+'\n\n').encode('utf-16-le'))//2,
                              'length':len((divider[2:]+details).encode('utf-16-le'))//2}]
    return post(secrets['token'],'sendMessage',payload)
