import numpy as np, pandas as pd
R=pd.read_parquet('/home/user/work/R.parquet'); B=pd.read_parquet('/home/user/work/B.parquet')
R=R[(R.ret_open.abs()<0.105)&(R.dir>0)&(R.etf_hard|((R.cont_val>=1e8)&(R.gap>=0.04)))]
keys=set(zip(R.date,R.sid)); B=B[[k in keys for k in zip(B.date,B.sid)]].sort_values(['date','sid','m'])
G={k:v for k,v in B.groupby(['date','sid'])}
COST=0.0045  # 手續費雙邊+證交稅0.3%+借券費 約略
def run(e,b,legs,windows,stop=None,tstop=180):
    """legs: [(lots, open_limit_pct)]; windows: [(end_minute, limit_pct)] 之後剩餘部位依序用的限價（相對 C 的 %）;
    stop: 價格停損 % (相對 C，例 0.02)；tstop: 時間停損分鐘（180=12:00）。回傳加權報酬（空單）"""
    C=e.C; op=e.ret_open  # ret_open = 1-op/C
    opp=C*(1-op); fills=[]; rem=0
    for lots,lim in legs:
        if opp<=C*(1-lim): fills.append((lots,opp))
        else: rem+=lots
    if rem:
        m=b.m.values; h=b.h.values; l=b.l.values; o=b.o.values; c=b.c.values
        done=False; first=True
        for i in range(len(m)):
            if m[i]>=tstop:
                fills.append((rem,o[i])); done=True; break
            lim=None
            for end,lp in windows:
                if m[i]<end: lim=lp; break
            # 開盤第一筆屬開盤競價，已處理；同分鐘先看停損（保守）
            lo=l[i]; hi=h[i]
            if i==0: lo=min(lo,o[i]); 
            if stop is not None and hi>=C*(1+stop):
                fills.append((rem,max(C*(1+stop),o[i]))); done=True; break
            if lim is not None:
                L=C*(1-lim)
                if lo<=L:
                    fills.append((rem,min(L,o[i]))); done=True; break
            first=False
        if not done: fills.append((rem,c[-1]))
    tot=sum(x for x,_ in fills)
    return sum(x*(1-p/C) for x,p in fills)/tot
PLANS={
 '你的計畫':dict(legs=[(3,.05),(4,.07)],windows=[(30,.05),(60,.03),(180,.03)]),
 '你的計畫+停損+2%':dict(legs=[(3,.05),(4,.07)],windows=[(30,.05),(60,.03),(180,.03)],stop=.02),
 '你的計畫+停損+3%':dict(legs=[(3,.05),(4,.07)],windows=[(30,.05),(60,.03),(180,.03)],stop=.03),
 '你的計畫 10:00 就時間停損':dict(legs=[(3,.05),(4,.07)],windows=[(30,.05),(60,.03)],tstop=60),
 '你的計畫 10:30 時間停損':dict(legs=[(3,.05),(4,.07)],windows=[(30,.05),(90,.03)],tstop=90),
 '開盤全部回補':dict(legs=[(7,-1)],windows=[]),
 '09:30 市價回補':dict(legs=[(7,9)],windows=[],tstop=30),
 '10:00 市價回補':dict(legs=[(7,9)],windows=[],tstop=60),
 '10:30 市價回補':dict(legs=[(7,9)],windows=[],tstop=90),
 '12:00 市價回補':dict(legs=[(7,9)],windows=[],tstop=180),
 '收盤回補':dict(legs=[(7,9)],windows=[],tstop=999),
}
def gaprel(e,fr):  # 依跳空幅度：回補價=收斂 fr 成
    return fr*e.gap/(1+e.gap)
out=[]
for e in R.itertuples():
    b=G.get((e.date,e.sid))
    if b is None: continue
    r={'sid':e.sid,'date':e.date}
    for k,p in PLANS.items(): r[k]=run(e,b,**p)
    for fr in (.5,.7):
        x=gaprel(e,fr)
        r[f'限價收斂{int(fr*100)}%，12點停損']=run(e,b,[(7,x)],[(180,x)])
        r[f'限價收斂{int(fr*100)}%，+3%停損，12點']=run(e,b,[(7,x)],[(180,x)],stop=.03)
    out.append(r)
P=pd.DataFrame(out).merge(R,on=['sid','date'])
P.to_parquet('/home/user/work/P.parquet'); print(len(P))
