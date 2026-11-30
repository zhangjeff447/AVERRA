"""Technical analyst. Input is completed price bars only; no B imports or data."""
import math,statistics


def causal_prices(closes,dividends):
    """Build a total-return index using only distributions through each session."""
    closes=list(closes);dividends=list(dividends)
    out=[100.]
    for i in range(1,len(closes)):out.append(out[-1]*(float(closes[i])+float(dividends[i]))/float(closes[i-1]))
    return out


def analyze(data):
    if set(data)!={'date','provider','bars'}:raise ValueError('a_unexpected_input')
    result=dict(agent='A',date=data['date'],provider=data['provider'],symbols={})
    if data['provider'] not in ('yahoo','robinhood'):raise ValueError('a_provider_not_allowed')
    for symbol in ('SMH','QQQ','TQQQ'):
        bars=data['bars'][symbol]
        dates=[b['date'] for b in bars];px=[float(b['close']) for b in bars]
        if len(px)<200 or dates!=sorted(set(dates)) or dates[-1]!=data['date'] or any(not math.isfinite(p) or p<=0 for p in px):raise ValueError('a_history_invalid')
        fast=statistics.mean(px[-50:]);slow=statistics.mean(px[-200:])
        returns=[math.log(b/a) for a,b in zip(px[-21:-1],px[-20:])]
        changes=[b-a for a,b in zip(px[-15:-1],px[-14:])]
        gains=sum(max(0,c) for c in changes);losses=-sum(min(0,c) for c in changes)
        rsi=100*gains/(gains+losses) if gains+losses else 50
        result['symbols'][symbol]=dict(last_raw_close=bars[-1].get('raw_close'),sma50=fast,sma200=slow,rsi14=rsi,momentum20=px[-1]/px[-21]-1,
          volatility20=statistics.stdev(returns)*math.sqrt(252),drawdown60=1-px[-1]/max(px[-60:]),
          daily_return=px[-1]/px[-2]-1,trend='UP' if fast>slow else 'DOWN',vote='BUY_MORE' if fast>slow and 35<=rsi<=60 else 'BUY_LESS' if fast<=slow else 'BUY_NORMAL')
    return result
