# 被動 ETF 每日「調整」買賣超（扣掉申贖等比例變動），輸出 date,code,etf_lots,etfs
import glob, os, pandas as pd, numpy as np
rows=[]
for e in sorted(os.listdir('data/etf')):
    if e.endswith('A') or e=='intraday' or not os.path.isdir(f'data/etf/{e}'): continue
    fs=sorted(glob.glob(f'data/etf/{e}/*.csv'))
    prev=None
    for f in fs:
        try: d=pd.read_csv(f,dtype={'code':str})
        except Exception: continue
        if 'code' not in d or 'shares' not in d: continue
        try: pass
        except Exception: continue
        d=d[d.code.str.fullmatch(r'\d{4,6}')]
        cur=d.groupby('code').shares.sum()
        if prev is not None and len(cur)>5:
            j=pd.concat([prev.rename('a'),cur.rename('b')],axis=1).fillna(0)
            both=j[(j.a>0)&(j.b>0)]
            r=(both.b/both.a-1).median() if len(both) else 0
            ex=j.b-j.a*(1+r)
            ex=ex[(ex.abs()>=1000)]
            date=os.path.basename(f)[:8]
            for c,v in ex.items(): rows.append((date,c,e,v/1000,r))
        prev=cur
R=pd.DataFrame(rows,columns=['date','code','etf','lots','flow'])
R.to_parquet('/home/user/work/etf_flow.parquet')
print(len(R)); print(R[(R.code=='7769')&(R.date>='20261210')])
