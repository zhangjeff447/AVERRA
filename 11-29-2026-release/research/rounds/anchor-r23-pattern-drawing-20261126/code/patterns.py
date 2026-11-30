"""Confirmed W/M structures with causal neckline break and retest stages."""
import numpy as np

def detect(bars):
    c,h,l=bars.c,bars.h,bars.l
    atr=np.maximum(h-l,np.maximum((h-c.shift()).abs(),(l-c.shift()).abs())).rolling(14).mean()
    pivots=[];seen=set();records=[]
    for i in range(4,len(bars)):
        center=i-2
        if not np.isfinite(atr.iloc[i]):continue
        candidates=[]
        if l.iloc[center]==l.iloc[i-4:i+1].min():candidates.append(('L',float(l.iloc[center])))
        if h.iloc[center]==h.iloc[i-4:i+1].max():candidates.append(('H',float(h.iloc[center])))
        if len(candidates)!=1:continue
        kind,value=candidates[0];point=dict(kind=kind,index=center,price=value,known_at=i)
        if pivots and pivots[-1]['kind']==kind:
            if (kind=='L' and value<pivots[-1]['price']) or (kind=='H' and value>pivots[-1]['price']):
                pivots[-1]=point
            else:continue
        else:pivots.append(point)
        if len(pivots)<3:continue
        first,neck,last=pivots[-3:]
        signature=tuple(p['index'] for p in (first,neck,last))
        if signature in seen:continue
        seen.add(signature)
        shape=''.join(p['kind'] for p in (first,neck,last))
        if shape not in ('LHL','HLH'):continue
        width=last['index']-first['index'];unit=float(atr.iloc[i])
        if not 6<=width<=60 or abs(first['price']-last['price'])>unit:continue
        height=abs(neck['price']-(first['price']+last['price'])/2)
        if height<1.5*unit:continue
        records.append(dict(kind='W' if shape=='LHL' else 'M',points=[first,neck,last],known_at=i,
                            neck=neck['price'],atr=unit,height_atr=height/unit))
    # Stage dates are discovered only from bars at/after pattern confirmation.
    for pattern in records:
        k=pattern['known_at'];neck=pattern['neck'];unit=pattern['atr']
        bottom=min(p['price'] for p in pattern['points']);top=max(p['price'] for p in pattern['points'])
        sign=1 if pattern['kind']=='W' else -1
        broken=None;retest=None;invalid=None
        for i in range(k,min(k+21,len(bars))):
            row=bars.iloc[i]
            if (sign==1 and row.c<bottom-.5*unit) or (sign==-1 and row.c>top+.5*unit):
                invalid=i;break
            if sign*(row.c-neck)>0:broken=i;break
        if broken is not None:
            for i in range(broken+1,min(broken+11,len(bars))):
                row=bars.iloc[i]
                if (sign==1 and row.c<bottom-.5*unit) or (sign==-1 and row.c>top+.5*unit):
                    invalid=i;break
                touched=row.l<=neck+.25*unit and row.h>=neck-.25*unit
                if touched and sign*(row.c-neck)>=0 and sign*(row.c-row.o)>=0:
                    retest=i;break
        pattern.update(break_at=broken,retest_at=retest,invalid_at=invalid)
    return records
