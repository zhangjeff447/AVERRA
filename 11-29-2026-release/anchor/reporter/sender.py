"""Existing ETF Telegram destination only; credentials never logged."""
import json
from pathlib import Path
from urllib.request import Request,urlopen,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError

from reporting import DISCORD_LABEL, DETAIL_BREAK, POLYMARKET_LABEL, REVIEW_SYMBOLS, SYMBOLS
from plain import condense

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
    if end<len(lines) and lines[end].startswith(DISCORD_LABEL+'｜'):
        labels += (DISCORD_LABEL,)
        end += 1
    rows = [line.partition('｜') for line in lines[index+1:end]]
    if tuple(symbol for symbol, _, _ in rows)!=labels or any(not label or not value.strip() for _,label,value in rows):
        return None
    cells = [[dict(text=label,is_header=True) for label in header.split('｜')]]
    cells.extend([dict(text=symbol,valign='top'),dict(text=value,valign='top')] for symbol,_,value in rows)
    def paragraphs(values):
        return [dict(type='paragraph',text=line) for line in values if line.strip()]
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
                expected_rows = next((len(b['cells']) for b in payload['rich_message']['blocks'] if b['type']=='table'),None)
                receipt['native_table_confirmed'] = any(
                    b.get('type')=='table' and len(b.get('cells',[]))==expected_rows for b in blocks)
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


def send(config_path,text):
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
    summary, divider, details = text.partition(DETAIL_BREAK)
    if text.startswith(RESEARCH_TITLES) and divider and details:
        payload['entities']=[{'type':'expandable_blockquote',
                              'offset':len((summary+'\n\n').encode('utf-16-le'))//2,
                              'length':len((divider[2:]+details).encode('utf-16-le'))//2}]
    return post(secrets['token'],'sendMessage',payload)
