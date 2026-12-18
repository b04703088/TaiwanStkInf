"""長期合成回測 2016–2026：每天收盤買 ATM 跨式（IV=0.97×推算VIX，週選用 1.0×），每日收盤 delta 避險，持有 H 個交易日。
損益以「權利金 %」表示。用來看隱含 vs 實現波動的長期優劣與什麼條件下做多 Gamma 比較有利。"""
import numpy as np, pandas as pd
from common import *
tai = load_taiex(); vix = load_vix()
d = tai.join(vix.rename('vix'), how='inner')
c = d.close.values; o = d.open.values; h_ = d.high.values; l_ = d.low.values
lr = np.log(d.close).diff()
d['rv10'] = lr.rolling(10).std() * np.sqrt(252) * 100
d['rv20'] = lr.rolling(20).std() * np.sqrt(252) * 100
pk = (np.log(d.high / d.low) ** 2) / (4 * np.log(2))
d['pk20'] = np.sqrt(pk.rolling(20).mean() * 252) * 100
d['vchg5'] = d.vix - d.vix.shift(5)
d['ret5'] = d.close / d.close.shift(5) - 1
d['ret20'] = d.close / d.close.shift(20) - 1

def trade(i, H, ivmult, hedge=True):
    S0 = c[i]; K = S0; s = d.vix.iloc[i] / 100 * ivmult
    prem = straddle(S0, K, H / 252, s)
    pnl = -prem; h = 0.0; last = S0
    for j in range(i, i + H):
        if j > i:
            pnl += h * (c[j] - last); last = c[j]
        if hedge:
            h = -straddle_delta(c[j], K, (i + H - j) / 252, s)
    pnl += h * (c[i + H] - last) + abs(c[i + H] - K)
    return pnl / prem * 100, prem / S0 * 100

if __name__ == '__main__':
    res = {}
    for H, m in [(5, 1.0), (10, 0.97), (21, 0.97)]:
        rows = []
        for i in range(25, len(d) - H):
            p, pr = trade(i, H, m); u, _ = trade(i, H, m, hedge=False)
            rows.append(dict(date=d.index[i], pnl=p, unh=u, prem_pct=pr))
        r = pd.DataFrame(rows).set_index('date').join(d[['vix', 'rv10', 'rv20', 'pk20', 'vchg5', 'ret5', 'ret20']])
        r['ivrv'] = r.vix - r.rv10
        r.to_csv(f'synth_H{H}.csv')
        res[H] = r
        print(f'\n===== 持有 {H} 天（IV={m}×VIX）=====')
        print('全期間 平均損益 %.1f%% 權利金，勝率 %.0f%%，中位數 %.1f%%；不避險平均 %.1f%%；權利金約 %.2f%% 指數'
              % (r.pnl.mean(), (r.pnl > 0).mean() * 100, r.pnl.median(), r.unh.mean(), r.prem_pct.mean()))
        print(r.groupby(r.index.year).pnl.agg(['mean', lambda s: (s > 0).mean()]).round(2).T.to_string())
        for col, bins in [('ivrv', [-99, -5, -2, 0, 2, 5, 99]), ('vix', [0, 15, 20, 25, 30, 40, 99]),
                          ('vchg5', [-99, -3, -1, 1, 3, 99]), ('ret5', [-1, -.04, -.015, .015, .04, 1])]:
            g = r.groupby(pd.cut(r[col], bins), observed=True).pnl
            print(f'-- 依 {col}:'); print(pd.DataFrame({'avg%': g.mean(), 'win': g.apply(lambda s: (s > 0).mean()), 'n': g.size()}).round(2).T.to_string())
