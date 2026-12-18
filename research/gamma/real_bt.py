"""真實 TXO 結算價回測（2026-06 起）：買 ATM 跨式，收盤用微台(TMF) delta 避險，持有到結算。
點數皆為 TXO 點（1 點 = 50 元）。1 個 delta 單位 = 1 口 MTX = 5 口 TMF。"""
import sys, numpy as np, pandas as pd
from common import *

def tick(p):
    return 0.1 if p < 10 else 0.5 if p < 50 else 1 if p < 500 else 5 if p < 1000 else 10

OPT_FEE_NT, TMF_FEE_NT = 25, 12        # 每口手續費（含期交所費，網路折扣價估）
OPT_TAX, FUT_TAX = 0.001, 0.00002      # 選擇權權利金千分之1、期貨契約值十萬分之2

def run(kind, hold, band, slip_ticks=1.0, cost=True):
    tx = load_txo(); tai = load_taiex()
    cal = tai.index.append(pd.bdate_range(tai.index[-1] + pd.Timedelta(days=1), periods=60))
    days = sorted(tx.date.unique()); byday = {d: chain(g) for d, g in tx.groupby('date')}
    exps = tx.groupby('exp').exp_date.first()
    sel = exps[exps.index.str.len() == 6] if kind == 'M' else exps[exps.index.str.len() > 6]
    trades = []
    for exp, ed in sel.items():
        if ed not in tai.index:  # 結算價用加權開盤近似，需要有資料
            continue
        i_exp = cal.searchsorted(ed); entry = cal[i_exp - hold]
        if entry not in byday or exp not in byday[entry]:
            continue
        c = byday[entry][exp]; F = c['F']; p = c['px']
        K = p.index[np.abs(p.index - F).argmin()]
        prem = p.C[K] + p.P[K]
        T = tyears(entry, ed, cal); iv0 = iv_straddle(prem, F, K, T)
        slip = slip_ticks * (tick(p.C[K]) + tick(p.P[K]))
        cash = -prem - slip; fees = 2 * OPT_FEE_NT / 50 + OPT_TAX * prem
        h = 0.0; nhedge = 0; lastF = F; iv = iv0; rv = []
        for d in cal[cal.searchsorted(entry):i_exp]:
            if d in byday and exp in byday[d]:
                cc = byday[d][exp]; Fd = cc['F']; pp = cc['px']
                if K in pp.index:
                    v = iv_straddle(pp.C[K] + pp.P[K], Fd, K, tyears(d, ed, cal))
                    if v == v: iv = v
            else:
                Fd = lastF
            if d != entry: rv.append(np.log(Fd / lastF))
            cash += h * (Fd - lastF) if False else 0
            # 期貨損益
            cash += h * (Fd - lastF); lastF = Fd
            tgt = -straddle_delta(Fd, K, tyears(d, ed, cal), iv)
            tgt = round(tgt * 5) / 5  # TMF 顆粒 0.2
            if abs(tgt - h) >= band - 1e-9:
                q = abs(tgt - h) * 5  # TMF 口數
                fees += q * (TMF_FEE_NT + FUT_TAX * Fd * 10) / 50; cash -= q * 1 * 10 / 50  # 滑價 1 點 TMF
                h = tgt; nhedge += 1
        S = tai.loc[ed, 'open']  # 最後結算價≈到期日加權開盤
        rv.append(np.log(S / lastF))
        cash += h * (S - lastF) + abs(S - K)
        pnl = cash - (fees if cost else 0)
        rvol = np.sqrt(np.sum(np.square(rv)) * 252 / len(rv)) * 100
        trades.append(dict(exp=exp, entry=entry.date(), K=K, prem=prem, iv=iv0 * 100, rv=rvol, pnl_pt=pnl,
                           pnl_pct_prem=pnl / prem * 100, fee_pt=fees + slip, hedges=nhedge, unhedged=abs(S - K) - prem))
    return pd.DataFrame(trades)

if __name__ == '__main__':
    pd.set_option('display.width', 200)
    out = []
    for kind, hold in [('W', 3), ('W', 5), ('M', 10), ('M', 20)]:
        for band in [0.2, 0.6, 1.0]:
            t = run(kind, hold, band)
            if len(t) == 0: continue
            out.append(dict(kind=kind, hold=hold, band=band, n=len(t), win=(t.pnl_pt > 0).mean(), avg_pt=t.pnl_pt.mean(),
                            med_pt=t.pnl_pt.median(), avg_pct=t.pnl_pct_prem.mean(), iv=t.iv.mean(), rv=t.rv.mean(),
                            cost_pt=t.fee_pt.mean(), hedges=t.hedges.mean(), unhedged=t.unhedged.mean()))
            if band == 0.2:
                t.to_csv(f'trades_{kind}{hold}.csv', index=False)
    print(pd.DataFrame(out).round(2).to_string())
