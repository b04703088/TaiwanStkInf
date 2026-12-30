# 個股業務與供應鏈整理（逐家讀年報＋法說）

每檔一個 `<代號>.json`，人工（Claude）逐家讀原文整理，**原文沒寫就留空、不猜**。

欄位：
- `business`：一句話主業（原文摘要）
- `chain`：在產業鏈的位置（上／中／下游＋做什麼）
- `revenue_mix`：營收占比 `[{item, pct, period, src}]`
- `customers` / `suppliers`：占營收／進貨 10% 以上或原文點名的對象 `[{name, pct, period, note, src}]`；年報用代號（甲客戶、廠商 A）就照寫代號
- `products`：主要產品／應用
- `tags`：族群標籤 `[{tag, basis, src}]`，`basis`＝`原文`（原文直接寫）或 `推論`（由原文內容推得，`src` 說明根據）
- `watch`：法說提到、跟族群判斷有關的重點
- `sources`：原文出處；`src` 欄的「年報 p.N」指年報 PDF 頁碼，「法說 YYYY-MM-DD」指 data/conf/memo 該日 memo

年報：證交所電子書 https://doc.twse.com.tw/server-java/t57sb01?step=1&colorchip=1&mtype=F&co_id=<代號>&year=115（114 年度年報）
只放整理後的事實與出處，不放原文全文。
