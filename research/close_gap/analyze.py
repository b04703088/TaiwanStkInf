import glob, sys, numpy as np, pandas as pd
D='/home/user/repo/research/close_gap/out'
E=pd.concat([pd.read_csv(f,dtype={'sid':str}) for f in sorted(glob.glob(D+'/events_*.csv'))])
B=pd.concat([pd.read_parquet(f) for f in sorted(glob.glob(D+'/bars_*.parquet'))])
E=E[E.sid.str.fullmatch(r'[1-9]\d{3}')]
E['auc_val']=E.auc_vol*E.close*1000; E['cont_val']=E.cont_val*1000
F=pd.read_parquet('/home/user/work/etf_flow.parquet')
F['date']=pd.to_datetime(F.date).dt.strftime('%Y-%m-%d')
pos=F.groupby(['date','code']).lots.sum().rename('etf_lots')
E=E.join(pos,on=['date','sid'])
nx=pos.rename('etf_lots_next'); E=E.join(nx,on=['next_date','sid'])
E[['etf_lots','etf_lots_next']]=E[['etf_lots','etf_lots_next']].fillna(0)
E['dir']=np.sign(E.gap)
E['etf_hard']=(E.etf_lots*E.dir>=0.3*E.auc_vol)
E['etf_more']=E.etf_hard&(E.etf_lots_next*E.dir>=0.1*E.etf_lots.abs())
E['etf_cov']=E.date>='2023-01-04'
E.to_parquet('/home/user/work/E.parquet')
B.to_parquet('/home/user/work/B.parquet')
print(len(E), E.etf_hard.sum(), E.etf_more.sum())
