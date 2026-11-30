"""Confirmed-pivot trend lines and regression channels, using completed bars only."""
import numpy as np
import pandas as pd

def levels(high,low,close):
    """Pivots need two bars on each side. Future projection uses confirmed anchors."""
    n,m=close.shape
    result={}
    for side,values,extreme in [('support',low,low.rolling(5).min()),('resistance',high,high.rolling(5).max())]:
        points=values.shift(2).to_numpy()
        confirmed=values.shift(2).eq(extreme).to_numpy() & np.isfinite(points)
        last_t=np.full(m,np.nan);prev_t=last_t.copy();last_p=last_t.copy();prev_p=last_t.copy()
        lines=np.full((n,m),np.nan);slopes=lines.copy();latest=lines.copy();previous=lines.copy()
        for i in range(4,n):
            new=confirmed[i]
            prev_t[new]=last_t[new];prev_p[new]=last_p[new]
            last_t[new]=i-2;last_p[new]=points[i,new]
            gap=last_t-prev_t
            usable=(gap>=3)&(i-prev_t<=60)&np.isfinite(gap)
            slope=np.divide(last_p-prev_p,gap,out=np.zeros(m),where=usable)
            projected=last_p+slope*(i-last_t)
            valid=usable&(projected>0)
            lines[i]=np.where(valid,projected,np.nan)
            slopes[i]=np.where(valid,slope,np.nan)
            latest[i]=last_t
            previous[i]=prev_t
        for label,a in [('line',lines),('slope',slopes),('anchor',latest),('prev_anchor',previous)]:
            result[f'{side}_{label}']=pd.DataFrame(a,index=close.index,columns=close.columns)
    clock=pd.Series(np.arange(n),index=close.index)
    for window in (20,60):
        mean=close.rolling(window).mean()
        mx=clock.rolling(window).mean()
        vx=clock.rolling(window).var(ddof=0)
        cov=close.mul(clock,axis=0).rolling(window).mean()-mean.mul(mx,axis=0)
        slope=cov.div(vx,axis=0)
        variance=close.rolling(window).var(ddof=0)
        explained=(slope*cov)
        residual=(variance-explained).clip(lower=0).pow(.5)
        center=mean+slope*((window-1)/2)
        result[f'center{window}']=center
        result[f'width{window}']=residual*2
        result[f'slope{window}']=slope
        result[f'r2_{window}']=(explained/variance).clip(0,1)
    return result

def features(high,low,close):
    drawing=levels(high,low,close)
    atr=np.maximum(high-low,np.maximum((high-close.shift()).abs(),(low-close.shift()).abs())).rolling(14).mean()
    output={}
    for side in ('support','resistance'):
        value=drawing[side+'_line'];distance=(close-value)/atr
        output[side+'_available']=value.notna().astype(float)
        output[side+'_distance']=distance.fillna(0).clip(-10,10)
        output[side+'_slope']=(drawing[side+'_slope']/close).fillna(0)
    for window in (20,60):
        output[f'channel_position{window}']=((close-drawing[f'center{window}'])/drawing[f'width{window}'].replace(0,np.nan)).clip(-10,10)
        output[f'channel_slope{window}']=drawing[f'slope{window}']/close
        output[f'channel_r2_{window}']=drawing[f'r2_{window}']
    return output


def zone_features(opened,high,low,close,volume):
    """Prior-20-bar support/resistance zones; no future pivots or price levels."""
    atr=np.maximum(high-low,np.maximum((high-close.shift()).abs(),(low-close.shift()).abs())).rolling(14).mean()
    support=low.shift().rolling(20).quantile(.1)
    resistance=high.shift().rolling(20).quantile(.9)
    support_touches=close*0
    resistance_touches=close*0
    for lag in range(1,21):
        support_touches+=((low.shift(lag)-support).abs()<=.5*atr).astype(float)
        resistance_touches+=((high.shift(lag)-resistance).abs()<=.5*atr).astype(float)
    relative_volume=volume/volume.shift().rolling(20).median()
    return {
      'zone_support_distance':((close-support)/atr).clip(-10,10),
      'zone_resistance_distance':((close-resistance)/atr).clip(-10,10),
      'zone_support_touches':support_touches/20,
      'zone_resistance_touches':resistance_touches/20,
      'zone_reclaim':((low<support)&(close>support)&(close>opened)).astype(float),
      'zone_reject':((high>resistance)&(close<resistance)&(close<opened)).astype(float),
      'zone_reclaim_volume':relative_volume*((low<support)&(close>support)&(close>opened)),
      'zone_reject_volume':relative_volume*((high>resistance)&(close<resistance)&(close<opened)),
    }
