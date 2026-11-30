from pathlib import Path
import sys,json
import numpy as np
import pandas as pd
from patterns import detect
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE/'source'))
import trendlines as r23

data=json.load(open(HERE.parent/'anchor-sector-reclaim-20261124/split-sip.json'))
bars={s:pd.DataFrame.from_dict(records,orient='index').sort_index() for s,records in data['bars'].items()}
daily=Path('<EXTERNAL_DRIVE>/Averra Archives/Quant Research/SP500-daily-2018-2026')
for symbol in ('AAPL','NVDA','MSFT'):
    bars[symbol]=pd.read_csv(daily/symbol/'daily-split.csv',index_col='day').sort_index().loc[:'2026-11-24']
examples={}
all_patterns={}
for symbol,frame in bars.items():
    detected=detect(frame);all_patterns[symbol]=detected
for kind in ('W','M'):
    eligible=[]
    for symbol,records in all_patterns.items():
        frame=bars[symbol]
        for pattern in records:
            if pattern['retest_at'] is None:continue
            if frame.index[pattern['known_at']]<'2024-01-01':continue
            # Prefer clear geometry as of the retest, never a later price outcome.
            balance=(pattern['points'][1]['index']-pattern['points'][0]['index'])/(pattern['points'][2]['index']-pattern['points'][0]['index'])
            if pattern['kind']==kind and .2<=balance<=.8:
                eligible.append((pattern['height_atr'],frame.index[pattern['known_at']],symbol,pattern))
    assert eligible,kind
    _,_,symbol,pattern=max(eligible,key=lambda x:(x[0],x[1]))
    examples[kind]=dict(symbol=symbol,pattern=pattern)

waits=[]
for symbol,frame in bars.items():
    if symbol not in ('AAPL','NVDA','MSFT'):continue
    close=frame[['c']].rename(columns={'c':symbol})
    high=frame[['h']].rename(columns={'h':symbol});low=frame[['l']].rename(columns={'l':symbol})
    lv=r23.levels(high,low,close)
    atr=np.maximum(frame.h-frame.l,np.maximum((frame.h-frame.c.shift()).abs(),(frame.l-frame.c.shift()).abs())).rolling(14).mean()
    support=frame.l.shift().rolling(20).quantile(.1)
    center=lv['center20'].iloc[:,0]
    for start in range(60,len(frame)-11):
        if frame.index[start]<'2024-01-01' or frame.index[start][:7]==frame.index[start-1][:7]:continue
        for offset in range(11):
            day=start+offset;prior=day-1
            allowed=frame.c.iloc[prior]<=center.iloc[prior] or frame.c.iloc[prior]-support.iloc[prior]<=atr.iloc[prior]
            if allowed or offset>=10:
                if allowed and 3<=offset<=9:waits.append((frame.index[start],symbol,start,offset))
                break
    frame['r23_center']=center
    frame['r23_support']=support
    frame['r23_atr']=atr
assert waits
_,symbol,start,offset=max(waits)
examples['R23']=dict(symbol=symbol,selected_at=start,allowed_at=start+offset,waited_sessions=offset,
  assumption='Illustration assumes newly selected with no existing position; no historical actual trade claim')
for name,row in examples.items():
    frame=bars[row['symbol']]
    if name!='R23':
        pattern=row['pattern']
        pattern['dates']={k:(frame.index[pattern[k]] if pattern[k] is not None else None)
                          for k in ('known_at','break_at','retest_at','invalid_at')}
        pattern['point_dates']=[frame.index[p['index']] for p in pattern['points']]
(HERE/'examples.json').write_text(json.dumps(examples,indent=2))
(HERE/'pattern-records.json').write_text(json.dumps(all_patterns,indent=2))
# Save only the displayed source slices to make the chart portable and auditable.
for name,row in examples.items():
    f=bars[row['symbol']]
    if name=='R23':start=max(0,row['selected_at']-25);stop=row['allowed_at']+1
    else:start=max(0,row['pattern']['points'][0]['index']-10);stop=row['pattern']['retest_at']+1
    f.iloc[start:stop].to_csv(HERE/f'{name}-bars.csv')
    row['slice_start']=start
(HERE/'examples.json').write_text(json.dumps(examples,indent=2))
print(json.dumps(examples,indent=2))
