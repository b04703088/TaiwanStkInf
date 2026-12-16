import numpy as np, pandas as pd
E=pd.read_parquet('/home/user/work/E.parquet'); B=pd.read_parquet('/home/user/work/B.parquet')
B=B.sort_values(['date','sid','m'])
G={k:v for k,v in B.groupby(['date','sid'])}
CK={'open':None,'09:05':5,'09:15':15,'09:30':30,'10:00':60,'10:30':90,'11:00':120,'12:00':180,'13:00':240,'收盤':999}
def price_at(b,m):
    x=b[b.m<m]  # 該時點以前最後一筆
    return x.c.iloc[-1] if len(x) else np.nan
rows=[]
for e in E.itertuples():
    b=G.get((e.date,e.sid))
    if b is None or not len(b) or pd.isna(e.op1): continue
    C=e.close; d=e.dir; gapamt=C-e.pre
    # 方向化：fav=對空方(上跳)有利的價格變動
    pts={}
    for k,m in CK.items():
        p=e.op1 if m is None else (b.c.iloc[-1] if m==999 else price_at(b,m))
        pts[k]=p
    r={'sid':e.sid,'date':e.date,'gap':e.gap,'dir':d,'C':C,'pre':e.pre}
    for k,p in pts.items():
        r['conv_'+k]=(C-p)/gapamt          # 收斂比例（1=完全回到競價前價格）
        r['ret_'+k]=-d*(p/C-1)             # 反向單報酬（上跳=空、下跳=多）
    cont=b[b.m<270]
    if not len(cont): continue
    # 盤中最有利/最不利（收盤前）
    if d>0:
        r['best']=1-cont.l.min()/C; r['worst']=1-cont.h.max()/C
        r['t_best']=cont.m.iloc[cont.l.values.argmin()]
    else:
        r['best']=cont.h.max()/C-1; r['worst']=cont.l.min()/C-1
        r['t_best']=cont.m.iloc[cont.h.values.argmax()]
    rows.append(r)
R=pd.DataFrame(rows)
R=R.merge(E[['sid','date','auc_val','auc_vol','cont_val','etf_lots','etf_lots_next','etf_hard','etf_more','etf_cov','opv','hi','lo']],on=['sid','date'])
R.to_parquet('/home/user/work/R.parquet'); print(len(R))
