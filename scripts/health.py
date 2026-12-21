#!/usr/bin/env python3
"""資料健檢：檢查股價、ETF 持股、ETF 規模是否都有按時、完整地抓到。

檢查項目
  股價   最近一個應開盤日（今天之前、平日、不在 no_trading_days.txt）有沒有收盤檔、筆數是否正常
  ETF   每檔最新持股落後幾個交易日、成分股數、權重加總、檔數與前一份相比是否暴增暴減、股數是否缺漏
  分點   最新一天是否落後、檔數是否齊全
  規模   data/etf/aum/ 最新一天是否落後
  交叉驗證 本來可以互相印證的數字（法人合計、融資券餘額、官方法人金額、網站 JSON 對原始資料…），見 scripts/crosscheck.py

等級：ok 正常 / warn 需留意（可能是投信資料本身的狀況）/ error 幾乎可以確定漏抓或抓錯

用法：
  python scripts/health.py            印出報告
  python scripts/health.py --strict   有 error 就回傳 1（GitHub Actions 會因此寄失敗通知信）
  python scripts/health.py --json out.json
"""
import argparse
import csv
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fetch_broker import MIN_VALUE as BROKER_MIN_VALUE  # noqa: E402  分點全市場只抓成交金額 ≥ 這個數字的股票
sys.path.insert(0, str(ROOT / "scripts"))
import crosscheck  # noqa: E402
TPE = timezone(timedelta(hours=8))

# 門檻
ETF_UNTRACKED_OK = {"00996A"}  # 兆豐官網擋雲端主機，刻意不抓（見 fetch_etf.py）
ETF_LAG_ERROR = 2     # 持股落後 ≥ 2 個交易日 → error（T+1 公告的投信早上本來就落後 1 天）
ETF_OVERSEAS_LAG_ERROR = 4  # 海外成分為主的 ETF：遇美國等海外市場休市（感恩節、耶誕），投信那幾天不公布持股，落後 2～3 天只算 warn
OVERSEAS_SHARE = 0.5        # 成分股代號有市場後綴（'NVDA US'）的比例 ≥ 這個值就當海外 ETF
AUM_LAG_WARN = 2
BROKER_LAG_ERROR = 2   # 分點落後 ≥ 2 個交易日 → error
WEIGHT_LOW_ERROR, WEIGHT_LOW_WARN, WEIGHT_HIGH_ERROR = 70.0, 80.0, 105.0
COUNT_JUMP_WARN = 0.25  # 成分股數與前一份相差超過 25%
PRICE_MIN_ROWS = 1000   # 上市櫃合計一天應有數千檔

# 每一項的爬蟲資料來源（可以直接打開看的網頁；爬蟲實際打的是同一站的 API）
TWSE, TPEX = "https://www.twse.com.tw/zh/", "https://www.tpex.org.tw/zh-tw/"
FUBON_DJ = "https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco.djhtm"
MOPS = "https://mops.twse.com.tw/mops/"
SOURCES = {
    "price": [("證交所", TWSE + "trading/historical/mi-index.html"),
              ("櫃買中心", "https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes")],
    "broker": [("富邦證券 分點進出", FUBON_DJ)],
    "watch": [("富邦證券 分點進出", "https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm")],
    "tip": [("臺灣指數公司 技術通告", "https://taiwanindex.com.tw/downloads/technical_notice")],
    "msci": [("MSCI 審核", "https://app2.msci.com/eqb/gimi/stdindex/index_review.html")],
    "cb": [("證券商業同業公會 承銷公告", "https://web.twsa.org.tw/Edoc2/Default.aspx"),
           ("櫃買中心 轉債發行", "https://www.tpex.org.tw/openapi/v1/bond_ISSBD5_data")],
    "cb-pre": [("證期局 申報案件", "https://www.sfb.gov.tw/ch/home.jsp?id=1016&parentpath=0,6,52"),
               ("公開資訊觀測站", MOPS)],
    "mops": [("公開資訊觀測站 重大訊息", MOPS)],
    "industry": [("櫃買中心 產業價值鏈", "https://ic.tpex.org.tw/")],
    "aum": [("證交所 ETF 淨值揭露", "https://mis.twse.com.tw/stock/etf_nav.jsp?ex=tse")],
    "chips": [("證交所 三大法人", TWSE + "trading/foreign/t86.html"),
              ("證交所 借券", TWSE + "trading/margin/twt93u.html"),
              ("證交所 當沖", TWSE + "trading/day-trading/twtb4u.html"),
              ("櫃買中心 三大法人", "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW")],
    "futures": [("期交所 三大法人", "https://www.taifex.com.tw/cht/3/futContractsDate")],
    "market": [("證交所 指數歷史", "https://www.twse.com.tw/zh/indices/taiex/mi-5min-hist.html"), ("櫃買指數歷史", "https://www.tpex.org.tw/zh-tw/mainboard/trading/info/index-history.html"),
               ("證交所 個股本益比", "https://www.twse.com.tw/zh/trading/historical/bwibbu-day.html"), ("證交所 三大法人金額", "https://www.twse.com.tw/zh/trading/foreign/bfi82u.html"),
               ("期交所 VIX", "https://www.taifex.com.tw/cht/7/vixMinNew")],
    "tdcc": [("集保 股權分散表", "https://opendata.tdcc.com.tw/getOD.ashx?id=1-5")],
}
# ETF 持股：各投信官網（{code} 會換成代號）
ETF_SOURCES = {
    "yuanta": "https://www.yuantaetfs.com/",
    "fubon": "https://websys.fsit.com.tw/FubonETF/Trade/Assets.aspx",
    "cathay": "https://www.cathaysite.com.tw/",
    "capital": "https://www.capitalfund.com.tw/",
    "fuhhwa": "https://www.fhtrust.com.tw/",
    "president": "https://www.ezmoney.com.tw/ETF/Transaction/PCF",
    "ctbc": "https://www.ctbcinvestments.com.tw/",
    "nomura": "https://www.nomurafunds.com.tw/",
    "allianz": "https://etf.allianzgi.com.tw/",
    "kgi": "https://www.kgifund.com.tw/",
    "taishin": "https://www.tsit.com.tw/ETF/Home/ETFSeriesDetail/{code}",
    "sinopac": "https://sitc.sinopac.com/SinopacEtfs/Etfs/SinglePcf/{code}",
    "mega": "https://www.megafunds.com.tw/MEGA/etf/trade_pcf.aspx",
    "firstsec": "https://www.fsitc.com.tw/",
    "ab": "https://www.alliancebernstein.com/tw/zh-tw/investor.html",
    "jpmorgan": "https://am.jpmorgan.com/tw/zh/asset-management/per/",
    "franklin": "https://www.ftft.com.tw/",
    "uob": "https://www.uobam.com.tw/",
    "esun": "https://www.esunam.com/",
    "union": "https://www.usitc.com.tw/",
    "schroders": "https://www.moneydj.com/ETF/X/Basic/Basic0007B.xdjhtm?etfid={code}.TW",
    "hnitc": "https://www.hnfunds.com.tw/",
}


def sources(item, issuer=None, issuer_name=""):
    """這一項的資料來源 [[名稱, 網址], …]。"""
    if item["kind"] == "etf":
        url = ETF_SOURCES.get(issuer or "")
        label = "MoneyDJ 全部持股" if "moneydj" in (url or "") else f"{issuer_name or issuer}投信官網"
        return [[label, url.format(code=item["id"])]] if url else []
    return [list(x) for x in SOURCES.get(item["id"], SOURCES.get(item["kind"], []))]


def _num(s):
    try:
        return float(s) if s not in (None, "") else None
    except ValueError:
        return None


def _date(stem):
    return f"{stem[:4]}-{stem[4:6]}-{stem[6:8]}"


def _read(path):
    with open(path, encoding="utf-8") as fp:
        return list(csv.DictReader(fp))


def expected_trading_day(now, holidays):
    """今天之前最近一個應開盤日（平日且不在已知休市日）。"""
    d = now.date()
    for _ in range(20):
        d -= timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in holidays:
            return d.isoformat()
    return None


def commit_times(paths):
    """{檔案絕對路徑: 最後一次 commit 的時間（unix 秒）}。

    用 author time：資料 commit 是爬蟲一抓完就 git commit，之後 pull --rebase 只會改 committer time。
    淺層 clone（只有最新一個 commit）看不出時間，回傳空的；網站部署要 fetch-depth: 0。
    """
    paths = {Path(p).resolve() for p in paths}
    if not paths:
        return {}
    try:
        top = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=ROOT, capture_output=True,
                                  text=True, check=True).stdout.strip()).resolve()
        if subprocess.run(["git", "rev-parse", "--is-shallow-repository"], cwd=top, capture_output=True,
                          text=True).stdout.strip() == "true":
            return {}
        rel = sorted(str(p.relative_to(top)) for p in paths if p.is_relative_to(top))
        out = subprocess.run(["git", "log", "--since=120 days ago", "--format=@%at", "--name-only",
                              "--no-renames", "--", *rel], cwd=top, capture_output=True, text=True,
                             check=True).stdout
    except (OSError, subprocess.CalledProcessError, ValueError):
        return {}
    res, t = {}, None
    for line in out.splitlines():
        if line.startswith("@"):
            t = int(line[1:])
        elif line and t:
            res.setdefault((top / line).resolve(), t)
    return res


def check(data_dir=ROOT / "data", now=None, site_dir=None):
    """site_dir：網站輸出資料夾（build_site 跑完各頁才呼叫），給了就連網站 JSON 一起交叉驗證。"""
    data_dir = Path(data_dir)
    now = now or datetime.now(TPE)
    hp = data_dir / "no_trading_days.txt"
    holidays = set(hp.read_text().split()) if hp.exists() else set()
    expected = expected_trading_day(now, holidays)
    items = []

    def add(kind, key, name, level, date, msg, issuer=None, issuer_name="", path=None, **stats):
        it = {"kind": kind, "id": key, "name": name, "level": level, "date": date, "msg": msg, **stats}
        it["src"] = sources(it, issuer, issuer_name)
        if path is not None:
            it["_path"] = Path(path)
        items.append(it)

    # ---------- 股價 ----------
    price_files = sorted(data_dir.glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv"), key=lambda p: p.name)
    trading_days = [_date(f.stem) for f in price_files]
    latest_price = trading_days[-1] if trading_days else None
    if not latest_price:
        add("price", "prices", "每日股價", "error", None, "沒有任何股價檔")
    else:
        n = len(_read(price_files[-1]))
        if expected and latest_price < expected:
            add("price", "prices", "每日股價", "error", latest_price,
                f"缺 {expected} 的收盤資料（若當天休市，排程會自動記進 no_trading_days.txt）", rows=n, path=price_files[-1])
        elif n < PRICE_MIN_ROWS:
            add("price", "prices", "每日股價", "error", latest_price, f"只有 {n} 檔，資料可能不完整", rows=n, path=price_files[-1])
        else:
            add("price", "prices", "每日股價", "ok", latest_price, f"{n} 檔", rows=n, path=price_files[-1])

    # 交易日序列（含應開盤但還沒抓到的那天），用來算 ETF 落後幾個交易日
    days = sorted(set(trading_days) | ({expected} if expected else set()))

    def lag(d):
        return sum(1 for x in days if x > d and (expected is None or x <= expected)) if d else None

    # ---------- ETF 持股 ----------
    etf_dir = data_dir / "etf"
    lst = etf_dir / "etf_list.csv"
    for info in (_read(lst) if lst.exists() else []):
        code, name = info["etf"], f'{info["name"]}（{info.get("issuer_name", "")}）'
        who = {"issuer": info.get("issuer"), "issuer_name": info.get("issuer_name", "")}
        files = sorted((etf_dir / code).glob("[0-9]*.csv"))
        if not files:
            add("etf", code, name, "error", None, "還沒有任何持股資料", **who)
            continue
        d = _date(files[-1].stem)
        rows = _read(files[-1])
        prev = _read(files[-2]) if len(files) > 1 else None
        w = sum(_num(r["weight"]) or 0 for r in rows)
        has_w = any(r["weight"] for r in rows)
        null_sh = sum(1 for r in rows if not r["shares"])
        prev_null = sum(1 for r in prev if not r["shares"]) if prev else 0
        lg = lag(d)
        stats = {"n": len(rows), "prev_n": len(prev) if prev else None, "wsum": round(w, 1) if has_w else None,
                 "lag": lg, "files": len(files)}
        errs, warns = [], []
        overseas = rows and sum(1 for r in rows if " " in (r.get("code") or "").strip()) >= OVERSEAS_SHARE * len(rows)
        if overseas and lg is not None and ETF_LAG_ERROR <= lg < ETF_OVERSEAS_LAG_ERROR:
            warns.append(f"落後 {lg} 個交易日（海外成分為主，多半是海外市場休市投信沒更新，來源公布後會自動補上）")
        elif lg is not None and lg >= ETF_LAG_ERROR:
            errs.append(f"落後 {lg} 個交易日")
        if len(rows) < 5:
            errs.append(f"只有 {len(rows)} 檔成分股")
        if has_w and (w < WEIGHT_LOW_ERROR or w > WEIGHT_HIGH_ERROR):
            errs.append(f"權重加總 {w:.1f}%")
        elif has_w and w < WEIGHT_LOW_WARN:
            warns.append(f"權重加總偏低 {w:.1f}%")
        if not has_w:
            warns.append("沒有權重")
        if null_sh and null_sh > prev_null:
            errs.append(f"{null_sh} 檔沒有股數")
        if prev and abs(len(rows) - len(prev)) > COUNT_JUMP_WARN * len(prev):
            warns.append(f"成分股數 {len(prev)} → {len(rows)}")
        if lg == 1:
            msg = "T+1 公告，等下一次排程"
        else:
            msg = ""
        level = "error" if errs else ("warn" if warns else "ok")
        add("etf", code, name, level, d, "；".join(errs + warns) or msg, path=files[-1], **who, **stats)

    # 新上市的主動式 ETF 由 fetch_etf.discover_new_active 自動加入；投信沒有 adapter 的才會留在這裡 → 提醒補上
    if lst.exists() and price_files:
        tracked = {r["etf"] for r in _read(lst)} | ETF_UNTRACKED_OK
        new = [(r["code"], r["name"]) for r in _read(price_files[-1])
               if r.get("code", "").startswith("00") and r["code"].endswith("A") and r["code"] not in tracked]
        if new:
            add("etf", "untracked", "未追蹤的主動式 ETF", "warn", latest_price,
                "已上市但沒有抓（新投信要在 etf_adapters.py 寫 adapter）：" + "、".join(f"{c} {n}" for c, n in new))

    # ---------- 券商分點 ----------
    bfiles = sorted((f for f in (data_dir / "broker").glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv")
                     if f.stem.endswith("_total")), key=lambda p: p.name)
    if bfiles:
        f = bfiles[-1]
        d = _date(f.stem)
        tot = _read(f)
        with_data = sum(1 for r in tot if r["buy_total"])
        pf = data_dir / d[:4] / f"{d.replace('-', '')}.csv"
        # 應抓檔數：跟 fetch_broker.py 同一個門檻（有成交、成交金額 ≥ MIN_VALUE）
        n_stocks = sum(1 for r in _read(pf) if (_num(r.get("volume")) or 0) > 0
                       and (_num(r.get("value")) or 0) >= BROKER_MIN_VALUE) if pf.exists() else None
        lg = lag(d)
        errs, warns = [], []
        if lg is not None and lg >= BROKER_LAG_ERROR:
            errs.append(f"落後 {lg} 個交易日")
        if n_stocks and len(tot) < n_stocks:
            (errs if len(tot) < 0.9 * n_stocks else warns).append(f"只抓到 {len(tot)}/{n_stocks} 檔")
        if tot and with_data < 0.9 * len(tot):
            warns.append(f"{len(tot) - with_data} 檔查無分點資料")
        level = "error" if errs else ("warn" if warns else "ok")
        add("broker", "broker", "券商分點（前 15 大）", level, d,
            "；".join(errs + warns) or f"{with_data} 檔" + ("，T+1 等下一次排程" if lg == 1 else ""),
            rows=len(tot), lag=lg, path=f)
    else:
        add("broker", "broker", "券商分點（前 15 大）", "warn", None, "還沒有分點資料")

    # ---------- 重點分點 ----------
    cfg = ROOT / "config" / "broker_watch.csv"
    wfiles = sorted((data_dir / "broker" / "watch").glob("[0-9][0-9][0-9][0-9]/[0-9]*.csv"), key=lambda p: p.name)
    if cfg.exists():
        n_cfg = sum(1 for r in _read(cfg) if (r.get("branch") or "").strip())
        if not wfiles:
            add("watch", "watch", "重點分點", "warn", None, "還沒有重點分點資料")
        else:
            d = _date(wfiles[-1].stem)
            n_have = len({r["bid"] for r in _read(wfiles[-1])})
            lg = lag(d)
            errs = [f"落後 {lg} 個交易日"] if lg is not None and lg >= BROKER_LAG_ERROR else []
            warns = [f"只有 {n_have}/{n_cfg} 個分點有資料"] if n_have < n_cfg else []
            add("watch", "watch", "重點分點", "error" if errs else ("warn" if warns else "ok"), d,
                "；".join(errs + warns) or f"{n_have} 個分點", rows=n_have, lag=lg, path=wfiles[-1])

    # ---------- 臺灣指數公司 審核行事曆 ----------
    src = data_dir / "etf" / "tip" / "sources.json"
    if src.exists():
        latest = max((v.get("file_date", "") for v in json.loads(src.read_text(encoding="utf-8")).values()), default="")
        sched = _read(data_dir / "etf" / "tip" / "schedule.csv") if (data_dir / "etf" / "tip" / "schedule.csv").exists() else []
        upcoming = sum(1 for r in sched if r["announce_date"] >= now.date().isoformat())
        stale = latest and (now.date() - datetime.strptime(latest, "%Y-%m-%d").date()).days > 40
        add("tip", "tip", "指數調整行事曆（TIP）", "warn" if stale or not upcoming else "ok", latest or None,
            (f"日程表 {latest} 之後沒有新的一份" if stale else "") or (f"即將公告 {upcoming} 筆" if upcoming else "沒有即將公告的審核"), path=src)

    # ---------- MSCI 審核名單 ----------
    mres = data_dir / "etf" / "msci" / "results.csv"
    if mres.exists():
        rows_m = _read(mres)
        unmatched = sorted({r["en_name"] for r in rows_m if r["en_name"] and not r["code"]})
        latest_m = max((r["announce_date"] for r in rows_m), default=None)
        add("msci", "msci", "MSCI 臺灣指數審核", "warn" if unmatched else "ok", latest_m,
            ("英文名稱對不到代號：" + "、".join(unmatched[:5]) + "（請加到 config/msci_names.csv）") if unmatched
            else f"{len({r['review'] for r in rows_m})} 期名單", path=mres)

    # ---------- CB 詢圈 ----------
    cb_src = data_dir / "cb" / "sources.json"
    if cb_src.exists():
        src = json.loads(cb_src.read_text(encoding="utf-8"))
        gen = (src.get("generated") or "")[:10] or None
        cases = _read(data_dir / "cb" / "cases.csv") if (data_dir / "cb" / "cases.csv").exists() else []
        nts = _read(data_dir / "cb" / "notices.csv") if (data_dir / "cb" / "notices.csv").exists() else []
        bad = [n for n in nts if n.get("parsed") == "0"]
        stale = gen and (now.date() - datetime.strptime(gen, "%Y-%m-%d").date()).days > 4
        errs = src.get("errors") or []
        level = "error" if stale or not cases else "warn" if errs or bad or src.get("unmapped") else "ok"
        msg = f"{len(cases)} 檔"
        if stale:
            msg += "，超過 4 天沒更新"
        if errs:
            msg += f"，抓取錯誤 {len(errs)} 筆：{errs[0]}"
        if bad:
            msg += "，PDF 欄位不完整：" + "、".join(f"{n['sn']}{n['company'][:6]}" for n in bad[:3])
        if src.get("unmapped"):
            msg += "，對不到代號：" + "、".join(src["unmapped"][:3])
        add("cb", "cb", "CB 詢圈", level, gen, msg, rows=len(cases), path=cb_src)

    # ---------- CB 詢圈前（董事會／送件／生效） ----------
    pre_src = data_dir / "cb" / "pre_sources.json"
    if pre_src.exists():
        src = json.loads(pre_src.read_text(encoding="utf-8"))
        gen = (src.get("generated") or "")[:10] or None
        stale = gen and (now.date() - datetime.strptime(gen, "%Y-%m-%d").date()).days > 4
        sfb = _read(data_dir / "cb" / "sfb.csv") if (data_dir / "cb" / "sfb.csv").exists() else []
        mops = src.get("mops") or {}
        errs = src.get("errors") or []
        left = mops.get("left_days") or 0
        level = "warn" if stale or errs or not sfb or left > 3 else "ok"
        msg = f"證期局申報 {len(sfb)} 筆、審查中 {sum(r['status'] == '審查中' for r in sfb)} 筆；CB 重訊 {mops.get('events', 0)} 則"
        if left > 3:
            msg += f"，重訊回補中（還剩 {left} 天）"
        if stale:
            msg += "，超過 4 天沒更新"
        if errs:
            msg += f"，錯誤：{errs[0]}"
        add("cb", "cb-pre", "CB 董事會／送件", level, gen, msg, rows=len(sfb), path=pre_src)

    # ---------- 重大訊息 ----------
    mops_src = data_dir / "mops" / "sources.json"
    if mops_src.exists():
        src = json.loads(mops_src.read_text(encoding="utf-8"))
        gen = (src.get("generated") or "")[:10] or None
        stale = gen and (now.date() - datetime.strptime(gen, "%Y-%m-%d").date()).days > 3
        errs, left, miss = src.get("errors") or [], src.get("left_days") or 0, src.get("unparsed") or []
        level = "error" if stale else "warn" if errs or left > 3 or miss else "ok"
        msg = f"本次 {src.get('fetched_days', 0)} 天、{src.get('news', 0)} 則；股東會／法說會 {src.get('events', 0)} 則"
        if left > 3:
            msg += f"，回補中（還剩 {left} 天）"
        if miss:
            msg += "，開會日期沒解析到：" + "、".join(miss[:3])
        if stale:
            msg += "，超過 3 天沒更新"
        if errs:
            msg += f"，錯誤：{errs[0]}"
        add("mops", "mops", "重大訊息", level, gen, msg, rows=src.get("news"), path=mops_src)

    # ---------- 產業分類 ----------
    ind_src = data_dir / "industry" / "sources.json"
    if ind_src.exists():
        src = json.loads(ind_src.read_text(encoding="utf-8"))
        gen = (src.get("generated") or "")[:10] or None
        age = (now.date() - datetime.strptime(gen, "%Y-%m-%d").date()).days if gen else 99
        errs = src.get("errors") or []
        level = "warn" if age > 14 or errs else "ok"
        msg = f"{len(src.get('industries') or {})} 個產業、{src.get('chain_stocks', 0)} 檔有細分類"
        if age > 14:
            msg += f"，已 {age} 天沒更新（每週六更新）"
        if errs:
            msg += f"，錯誤：{errs[0]}"
        add("industry", "industry", "產業分類", level, gen, msg, rows=src.get("chain_rows"), path=ind_src)

    # ---------- ETF 規模 ----------
    aum_files = sorted((etf_dir / "aum").glob("[0-9]*.csv"))
    if not aum_files:
        add("aum", "aum", "全體 ETF 規模", "warn", None, "沒有規模資料")
    else:
        d = _date(aum_files[-1].stem)
        n = len(_read(aum_files[-1]))
        lg = lag(d)
        level = "warn" if (lg or 0) >= AUM_LAG_WARN or n < 100 else "ok"
        add("aum", "aum", "全體 ETF 規模", level, d, f"{n} 檔" + (f"，落後 {lg} 個交易日" if lg else ""), rows=n, lag=lg, path=aum_files[-1])

    # ---------- 三大法人、借券、當沖 ----------
    chip_files = sorted(data_dir.glob("chips/[0-9][0-9][0-9][0-9]/[0-9]*.csv"), key=lambda p: p.name)
    if not chip_files:
        add("chips", "chips", "三大法人／借券／當沖", "warn", None, "還沒有籌碼資料")
    else:
        rows = _read(chip_files[-1])
        d = _date(chip_files[-1].stem)
        lg = lag(d)
        miss = [k for k, col in (("借券", "sbl_bal"), ("當沖", "dt_vol")) if not any(r.get(col) for r in rows)]
        level = "warn" if (lg or 0) >= 2 or miss or len(rows) < 1500 else "ok"
        add("chips", "chips", "三大法人／借券／當沖", level, d,
            f"{len(rows)} 檔" + (f"，缺{'、'.join(miss)}" if miss else "") + (f"，落後 {lg} 個交易日" if lg else ""), rows=len(rows), lag=lg, path=chip_files[-1])

    # ---------- 期貨選擇權 ----------
    fut = _read(data_dir / "futures" / "inst.csv") if (data_dir / "futures" / "inst.csv").exists() else []
    if not fut:
        add("futures", "futures", "期貨選擇權籌碼", "warn", None, "還沒有期交所資料")
    else:
        d = max(r["date"] for r in fut)
        lg = lag(d)
        add("futures", "futures", "期貨選擇權籌碼", "warn" if (lg or 0) >= 2 else "ok", d,
            "三大法人未平倉" + (f"，落後 {lg} 個交易日" if lg else ""), lag=lg,
            path=data_dir / "futures" / "inst.csv")

    # ---------- 大盤頁：指數、估值、法人金額、VIX（fetch_market.py） ----------
    for key, name, src in (("taiex", "加權／櫃買指數開高低收", "taiex.csv"), ("val", "大盤估值（本益比等）", "val.csv"),
                           ("inst", "三大法人買賣金額", "inst.csv"), ("vix", "台指 VIX", "vix.csv")):
        p = data_dir / "market" / src
        rows = _read(p) if p.exists() else []
        if not rows:
            add("market", key, name, "warn", None, "還沒有資料", path=p)
            continue
        d = max(r["date"] for r in rows)
        lg = lag(d)
        add("market", key, name, "warn" if (lg or 0) >= 2 else "ok", d, f"{len(rows)} 筆" + (f"，落後 {lg} 個交易日" if lg else ""), lag=lg, path=p)

    # ---------- 集保股權分散 ----------
    tdcc = sorted((data_dir / "tdcc").glob("[0-9]*.csv"))
    if not tdcc:
        add("tdcc", "tdcc", "集保大戶持股", "warn", None, "還沒有集保資料（每週六抓）")
    else:
        d = _date(tdcc[-1].stem)
        age = (now.date() - datetime.strptime(d, "%Y-%m-%d").date()).days
        add("tdcc", "tdcc", "集保大戶持股", "warn" if age > 9 else "ok", d,
            f"{len(tdcc)} 週" + (f"，已 {age} 天沒更新（每週六更新）" if age > 9 else ""), rows=len(_read(tdcc[-1])), path=tdcc[-1])

    # ---------- 交叉驗證 ----------
    items.extend(crosscheck.check(data_dir, site_dir, ROOT))

    # 爬蟲完成時間：這一項資料檔最後一次被 commit 的時間（爬蟲抓完就 commit）
    times = commit_times([i["_path"] for i in items if "_path" in i])
    for i in items:
        p = i.pop("_path", None)
        t = times.get(p.resolve()) if p else None
        i["fetched"] = datetime.fromtimestamp(t, TPE).strftime("%Y-%m-%d %H:%M") if t else None

    count = {k: sum(1 for i in items if i["level"] == k) for k in ("ok", "warn", "error")}
    return {"generated": now.strftime("%Y-%m-%d %H:%M"), "expected": expected, "latest_price": latest_price,
            "count": count, "items": items}


def report(h):
    lines = [f"資料健檢 {h['generated']}（應有交易日 {h['expected']}，最新股價 {h['latest_price']}）",
             f"正常 {h['count']['ok']}、留意 {h['count']['warn']}、異常 {h['count']['error']}"]
    for lv, tag in (("error", "✗ 異常"), ("warn", "! 留意")):
        for i in h["items"]:
            if i["level"] == lv:
                lines.append(f"{tag}  {i['id']:8} {i['name']}  資料日 {i['date'] or '-'}"
                             f"  抓完 {i.get('fetched') or '-'}  {i['msg']}")
                if i.get("src"):
                    lines.append("          來源 " + "  ".join(f"{n} {u}" for n, u in i["src"]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strict", action="store_true", help="有 error 就回傳 1")
    ap.add_argument("--json", help="另存 JSON")
    a = ap.parse_args(argv)
    h = check()
    text = report(h)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fp:
            fp.write("```\n" + text + "\n```\n")
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(json.dumps(h, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return 1 if a.strict and h["count"]["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
