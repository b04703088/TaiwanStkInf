# -*- coding: utf-8 -*-
"""證期局「申報案件彙總表」從 Leo 電腦抓、傳到潮汐 repo（data/cb/sfb_mirror/）。

為什麼：2026-12-18 起 sfb.gov.tw／fsc.gov.tw 整站對 GitHub Actions 回 403，
CB 行事曆的「送件、生效」抓不到。這支在台灣的電腦上正常連證期局網頁，把
  links.json   頁面上的 .ods／.xlsx 連結清單
  <檔名>       跟申報案件有關的彙總表檔
傳到 repo；Actions 上的 fetch_cb_pre.py 連不到證期局時就讀這裡（解析邏輯只放在那邊一份）。

內容跟 repo 上一樣就不傳；有變才用一個 commit 一次更新（不會跟排程的資料 commit 打架）。
需要 settings.json 的 github_token：GitHub fine-grained token，只給 TaiwanStkInf 的 Contents 讀寫權。

用法：python sfb_upload.py [--dry-run]
"""
import argparse
import base64
import hashlib
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
REPO = "b04703088/TaiwanStkInf"
BRANCH = "main"
DIR = "data/cb/sfb_mirror"
SFB_PAGE = "https://www.sfb.gov.tw/ch/home.jsp?id=1016&parentpath=0,6,52"
GH = "https://api.github.com"
# 跟 fetch_cb_pre.fetch_sfb 一樣：這些是同頁其他申報類檔案，不是彙總表
SKIP = r"無償|停止|退件|承銷商輔導|ETN|基金|全權委託"
MAX_FILES = 20
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def log(m):
    print(f"{time.strftime('%H:%M:%S')} {m}", flush=True)


def fname(u):
    return urllib.parse.unquote(u.rsplit("/", 1)[-1])


def blob_sha(b):
    return hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()


def fetch_sfb():
    s = requests.Session()
    s.headers["User-Agent"] = UA
    page = s.get(SFB_PAGE, timeout=60)
    page.raise_for_status()
    links = sorted(set(re.findall(r'href="(https://www\.fsc\.gov\.tw/userfiles/file/[^"]+?\.(?:ods|xlsx))"', page.text)))
    if not links:
        raise RuntimeError("證期局頁面上找不到任何 .ods／.xlsx 連結（網頁改版？）")
    # 民國年開頭或含「申報／彙總」的才傳；排除同頁其他申報類檔案
    want = [u for u in links if not re.search(SKIP, fname(u))
            and (re.match(r"1\d\d", fname(u)) or re.search(r"申報|彙總", fname(u)))][:MAX_FILES]
    files = {}
    for u in want:
        r = s.get(u, timeout=120)
        if r.ok and r.content[:2] == b"PK":
            files[fname(u)] = r.content
        else:
            log(f"  {fname(u)} 下載失敗（{r.status_code}）")
        time.sleep(0.5)
    files["links.json"] = json.dumps(links, ensure_ascii=False, indent=1).encode("utf-8")
    return files


def upload(files, token):
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "tide-sfb"}

    def api(method, path, **kw):
        r = requests.request(method, f"{GH}/repos/{REPO}/{path}", headers=h, timeout=60, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"GitHub {method} {path} → {r.status_code} {r.text[:200]}")
        return r.json()

    for attempt in range(4):
        head = api("GET", f"git/ref/heads/{BRANCH}")["object"]["sha"]
        base_tree = api("GET", f"git/commits/{head}")["tree"]["sha"]
        try:
            cur = {x["name"]: x["sha"] for x in api("GET", f"contents/{DIR}?ref={head}")}
        except RuntimeError as e:
            if "404" not in str(e):
                raise
            cur = {}
        changed = {n: b for n, b in files.items() if cur.get(n) != blob_sha(b)}
        if not changed:
            return []
        tree = []
        for n, b in changed.items():
            blob = api("POST", "git/blobs", json={"content": base64.b64encode(b).decode(), "encoding": "base64"})
            tree.append({"path": f"{DIR}/{n}", "mode": "100644", "type": "blob", "sha": blob["sha"]})
        t = api("POST", "git/trees", json={"base_tree": base_tree, "tree": tree})
        c = api("POST", "git/commits", json={"message": f"data: 證期局申報案件（Leo 電腦）{time.strftime('%Y-%m-%d')}",
                                             "tree": t["sha"], "parents": [head]})
        try:
            api("PATCH", f"git/refs/heads/{BRANCH}", json={"sha": c["sha"], "force": False})
            return sorted(changed)
        except RuntimeError as e:  # 剛好排程也推了 → 拿最新的 head 再做一次
            log(f"  更新 main 失敗，重試：{e}")
            time.sleep(15)
    raise RuntimeError("更新 main 一直失敗")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只抓不傳")
    a = ap.parse_args()
    files = fetch_sfb()
    log(f"證期局：{len(files) - 1} 個檔（" + "、".join(n for n in files if n != "links.json") + "）")
    if a.dry_run:
        return 0
    settings = json.loads((HERE / "settings.json").read_text(encoding="utf-8-sig"))
    token = (settings.get("github_token") or "").strip()
    if not token:
        log("settings.json 沒有 github_token，沒辦法傳到 repo（雙擊 桌面\\tide\\設定GitHub token.bat 貼上，見 README「CB 送件資料」）")
        return 1
    done = upload(files, token)
    log("已傳到 repo：" + "、".join(done) if done else "跟 repo 上一樣，不用傳")
    return 0


if __name__ == "__main__":
    sys.exit(main())
