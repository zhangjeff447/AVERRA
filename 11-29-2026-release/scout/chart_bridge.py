"""Single-symbol read-only chart replies; no retained image files."""
import base64,json,os,re,subprocess,uuid
from pathlib import Path
from urllib.request import Request,urlopen
ROOT=Path(__file__).resolve().parent.parent

def chart_symbol(text):
    parts=text.strip().upper().split()
    if len(parts)==2 and parts[0].split('@')[0] in ('/CHART','/图'):parts=parts[1:]
    if len(parts)==1 and re.fullmatch(r'[A-Z]{1,5}(?:[.-][A-Z])?',parts[0]):return parts[0]
    return None

def send_chart(token,chat_id,symbol):
    env=dict(os.environ,PYTHONPATH=str(ROOT/'production/etf-return-first/.venv/lib/python3.14/site-packages'))
    result=subprocess.run([str(ROOT/'work/anchor-trendline-study-20261126/.venv/bin/python3'),'-B',str(ROOT/'work/stock-chart-query-20261126/photo.py'),symbol],env=env,capture_output=True,text=True,timeout=240,check=True)
    value=json.loads(result.stdout);image=base64.b64decode(value['image']);boundary=uuid.uuid4().hex
    body=bytearray()
    for key,text in [('chat_id',str(chat_id)),('caption',value['caption'])]:
        body.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{text}\r\n'.encode())
    body.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="{symbol}.png"\r\nContent-Type: image/png\r\n\r\n'.encode());body.extend(image);body.extend(f'\r\n--{boundary}--\r\n'.encode())
    request=Request(f'https://api.telegram.org/bot{token}/sendPhoto',data=bytes(body),headers={'Content-Type':f'multipart/form-data; boundary={boundary}'})
    with urlopen(request,timeout=30) as response:value=json.load(response)
    mid=value.get('result',{}).get('message_id')
    if not value.get('ok') or not isinstance(mid,int):raise ValueError('TELEGRAM_PHOTO_UNCONFIRMED')
    return mid
