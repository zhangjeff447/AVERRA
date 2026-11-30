import math
from datetime import datetime, timezone

def trade(bars,limit,fee,reclaim):
    if reclaim:
        weighted=volume=0.
        levels=[]
        for bar in bars:
            weighted+=(bar['high']+bar['low']+bar['close'])/3*bar['volume']
            volume+=bar['volume']
            levels.append(weighted/volume)
        signal=next((i for i in range(15,90) if bars[i-1]['close']<=levels[i-1] and bars[i]['close']>levels[i]),None)
        if signal is None:
            return None
        entry=signal+1
        stop=next((i for i in range(entry,len(bars)-2) if bars[i]['close']<levels[i]),None)
        exit_=stop+1 if stop is not None else len(bars)-1
        reason='VWAP_LOST' if stop is not None else 'SESSION_EXIT'
    else:
        entry,exit_,reason=0,len(bars)-1,'SESSION_EXIT'
    buy=bars[entry]['open']*(1+fee)
    sell=bars[exit_]['open']*(1-fee)
    qty=math.floor(limit/buy*1e6)/1e6
    assert entry<exit_ and qty*buy<=limit
    def start(index):
        return datetime.fromtimestamp(bars[index]['time_key']/1000-60,timezone.utc).isoformat()
    return dict(entry=start(entry),exit=start(exit_),buy=buy,sell=sell,quantity=qty,pnl=qty*(sell-buy),
                reason=reason,note='完成分钟确认，下一分钟开盘模拟；收盘前清仓。' if reclaim else '同一候选名单开盘入场，收盘前清仓。')


