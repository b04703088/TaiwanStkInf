"""Gamma scalping 研究共用：讀 TXO 日資料、Black-76、反推 IV。"""
import glob, math, os
import numpy as np, pandas as pd

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
n = lambda x: math.exp(-x * x / 2) / math.sqrt(2 * math.pi)


def bs(F, K, T, s, cp):
    if T <= 0 or s <= 0:
        return max(F - K, 0) if cp == 'C' else max(K - F, 0)
    d1 = (math.log(F / K) + s * s * T / 2) / (s * math.sqrt(T)); d2 = d1 - s * math.sqrt(T)
    return F * N(d1) - K * N(d2) if cp == 'C' else K * N(-d2) - F * N(-d1)


def straddle(F, K, T, s):
    return bs(F, K, T, s, 'C') + bs(F, K, T, s, 'P')


def straddle_delta(F, K, T, s):
    if T <= 0 or s <= 0:
        return 1.0 if F > K else -1.0
    d1 = (math.log(F / K) + s * s * T / 2) / (s * math.sqrt(T))
    return 2 * N(d1) - 1


def straddle_gamma(F, K, T, s):
    d1 = (math.log(F / K) + s * s * T / 2) / (s * math.sqrt(T))
    return 2 * n(d1) / (F * s * math.sqrt(T))


def iv_straddle(price, F, K, T):
    lo, hi = 1e-4, 5.0
    if price <= abs(F - K) + 1e-9:
        return np.nan
    for _ in range(80):
        m = (lo + hi) / 2
        if straddle(F, K, T, m) > price: hi = m
        else: lo = m
    return (lo + hi) / 2


def load_txo():
    fs = sorted(glob.glob(os.path.join(ROOT, 'data/futures/txo/*/*.csv')))
    out = []
    for f in fs:
        d = pd.read_csv(f)
        d['date'] = pd.to_datetime(os.path.basename(f)[:8])
        out.append(d)
    d = pd.concat(out)
    d['exp_date'] = pd.to_datetime(d.exp_date)
    return d[d.exp_date > d.date]


def load_taiex():
    return pd.read_csv(os.path.join(ROOT, 'data/market/taiex.csv'), parse_dates=['date']).set_index('date')


def load_vix():
    return pd.read_csv(os.path.join(ROOT, 'data/market/vix_calc.csv'), parse_dates=['date']).set_index('date').vix


def tyears(date, exp, cal):
    """從當天收盤(13:45)到到期日早上結算(~09:00)的交易日年化。cal=交易日序列。"""
    k = cal.searchsorted(exp) - cal.searchsorted(date)  # 中間還要經過幾個交易日收盤（含到期日早上那段）
    return max(k - 0.8, 0.05) / 252


def chain(day):
    """一天的每個到期序列：用 C−P 最小的履約價做 put-call parity 求遠期 F。"""
    res = {}
    for exp, g in day.groupby('exp'):
        p = g.pivot_table(index='strike', columns='cp', values='settle')
        if 'C' not in p or 'P' not in p:
            continue
        p = p.dropna()
        if len(p) < 3:
            continue
        k = (p.C - p.P).abs().idxmin()
        F = k + p.C[k] - p.P[k]
        res[exp] = dict(F=F, exp_date=g.exp_date.iloc[0], px=p)
    return res
