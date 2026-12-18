"""ATM 隱含波動 vs 推算 VIX（2026-06 起有 TXO 日資料的期間）。"""
import numpy as np, pandas as pd
from common import *
tx = load_txo(); tai = load_taiex(); vix = load_vix()
cal = tai.index.append(pd.bdate_range(tai.index[-1] + pd.Timedelta(days=1), periods=60))
rows = []
for d, day in tx.groupby('date'):
    ch = chain(day)
    for exp, c in ch.items():
        T = tyears(d, c['exp_date'], cal)
        p = c['px']; F = c['F']
        k = p.index[np.abs(p.index - F).argmin()]
        iv = iv_straddle(p.C[k] + p.P[k], F, k, T)
        rows.append(dict(date=d, exp=exp, dte=round(T * 252, 1), F=F, K=k, strad=p.C[k] + p.P[k], iv=iv * 100))
r = pd.DataFrame(rows)
r.to_csv('atm_iv.csv', index=False)
r['kind'] = np.where(r.exp.str.len() == 6, 'M', np.where(r.exp.str.contains('W'), 'W', 'F'))
near = r[(r.dte >= 3) & (r.dte <= 40)]
m = near[near.kind == 'M'].sort_values('dte').groupby('date').first()
m = m.join(vix.rename('vix'))
m['ratio'] = m.iv / m.vix
print(m[['dte', 'iv', 'vix', 'ratio']].describe().round(2))
w = near[near.dte <= 6].groupby('date').iv.mean()
print('weekly(<=6d) ATM IV mean', w.mean().round(1), ' monthly ATM IV', m.iv.mean().round(1), ' VIX', m.vix.mean().round(1))
