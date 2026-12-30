/* 共用導覽列：每頁 <header> 裡放 <nav class="gnav"></nav>，緊接著同步載入本檔。
   新增頁面只要在 GROUPS 加一行；子頁（例如 watch、cb-calendar）用 also 歸到主頁簽。 */
(function () {
  /* 淺色模式：存在這台裝置；預設深色 */
  var theme = "dark";
  try { theme = localStorage.getItem("tide.theme") || "dark"; } catch (e) {}
  var setTheme = function (t) {
    theme = t;
    document.documentElement.setAttribute("data-theme", t);
    var m = document.querySelector('meta[name="theme-color"]');
    if (m) m.content = t === "light" ? "#F6F7F8" : "#101419";
  };
  setTheme(theme);

  /* 換頁加速（Chrome／Edge）：滑鼠停在站內連結上（手機是手指按下）就先在背景把那頁載好，點下去幾乎立刻出現 */
  try {
    if (HTMLScriptElement.supports && HTMLScriptElement.supports("speculationrules")) {
      var sr = document.createElement("script");
      sr.type = "speculationrules";
      sr.textContent = JSON.stringify({ prerender: [{ where: { and: [{ href_matches: "/*" }, { not: { selector_matches: "[target=_blank], [download]" } }] }, eagerness: "moderate" }] });
      document.head.appendChild(sr);
    }
  } catch (e) {}

  /* 單獨一個頁簽、不放下拉選單的頁面（接在「首頁」後面） */
  var TOP = [
    ["digest.html", "盤後摘要", "每晚的新聞、盤面現象、資金流向與 CB／ETF／內部人重點"],
    ["events.html", "行事曆", "CPI、非農、FOMC、台灣央行、輝達財報、法說會、台指期結算、指數審核、處置出關排成一條時間軸；指數調整明細在「指數調整」分頁，00919、00713、00929、00918 定審預估在「定審預估」分頁", ["calendar", "review", "review713", "review929", "review918"]],
    ["stock.html", "個股查詢", "輸入一檔股票，把重訊、處置、內部人、庫藏股、CB、ETF 換股、外資報告、分點大單集中成一條時間軸"],
  ];

  var GROUPS = [
    ["市場總覽", [
      ["market.html", "大盤", "誰在推・資金・輪動・寬度", null, "誰在推指數（今天／5／20／60 日／今年）、期貨散戶與外資部位、法人與融資金額、族群輪動、指數均線位階、市場寬度與恐慌度"],
      ["ranking.html", "成交排行", "上市・上櫃・ETF"],
      ["rotation.html", "族群輪動", "輪動圖・資金流向・細產業", ["flow", "industry", "supply", "net"], "AI 供應鏈細分族群對加權指數的相對強弱與動能（領先／轉弱／落後／改善），成交值佔比流向熱力圖，細產業今日強弱與個股歸屬查詢，供應鏈神經圖（終端客戶、零組件、上游瓶頸與證據等級），法說會整理的全產業神經圖（每家公司連到它提到的主題、客戶）"],
      ["screen.html", "選股", "技術・財報・籌碼條件", null, "技術面掃描、營收財報、籌碼條件混搭篩選；除權息與填息紀錄"],
      ["signal.html", "策略名單", "弱勢股異常上漲・隔日空", null, "每天收盤後照「弱勢股異常上漲」選出隔天開盤放空的候選，附明天開盤要落的價格區間，以及過去 20 天的成立與報酬"],
      ["closegap.html", "收盤利差", "尾盤競價跳空・隔天收斂", null, "每檔收盤競價價對 13:25 前最後一筆跳了多少、ETF 有沒有在推、延緩收盤，隔天開盤、09:30、收盤收斂多少，以及歷史上反向做的勝率"],
      ["newhigh.html", "強勢股", "創新高・漲停", ["limitup"], "最近哪些股票、族群在創新高；每天收漲停、觸及漲停打開的股票，連板天數與隔日表現"],
      ["us.html", "美股連動", "供應鏈・隔日反應", null, "美股大廠的台灣供應鏈、昨夜美股大漲大跌後台股怎麼走、誰跟得最緊"],
      ["commod.html", "原物料", "運價・記憶體", null, "原油、銅、鋼、農產品、BDI／SCFI 運價、DRAM 現貨的漲跌與一年位置，對照受惠或吃成本的台股族群"],
    ]],
    ["籌碼動向", [
      ["broker.html", "分點籌碼", "前15大・集中度・盤中・重點・地方", ["watch", "local", "conc", "rtbrk"], "全市場前 15 大分點、每檔前 15 大分點集中度（1／5／20 日）、盤中上櫃熱門股券商買超、重點分點、地方主力"],
      ["chipdiff.html", "籌碼差", "集保・融資借券・大盤量", null, "筆記裡的籌碼差觀察畫成走勢：大盤成交值、外資買賣超、融資與不限用途、借券；個股集保大戶與人數、融資／借券跟自己近一年比的位置、籌碼分數排行"],
      ["chips.html", "法人籌碼", "法人・投信明細・借券・集保", ["trust"], "三大法人買賣超、投信全部個股與佔成交量、借券賣出、集保千張大戶"],
      ["etf.html#active", "主動式ETF買賣超", "佔當日・近5日成交量", null, "主動式 ETF 每天公布持股換算的買賣超，佔當日／近 5 日成交量（扣當沖）"],
      ["daytrade.html", "當沖與隔日沖", "當沖率・當沖客損益・隔日沖", null, "大盤與個股當沖比重、當日／5 日平均當沖率、當沖客扣稅費損益，隔日沖分點今天買了什麼、昨天買的今天倒了幾成"],
      ["futures.html", "期權籌碼", "台指期・選擇權・Gamma・結算日套利", ["settle", "txo", "gex"], "外資台指期與選擇權未平倉、P/C Ratio、大額交易人；台指選擇權各履約價未平倉、壓力支撐、最大痛點；自營商與散戶的選擇權淨 gamma、翻轉點；股期十大特法對現貨量倍數、正逆價差，找結算日被套利平倉影響的個股"],
      ["margin.html", "融資融券"],
      ["heavy.html", "權值股槓桿", "漲跌・融資・質借", null, "0050 成分股近 5／20／60 日漲跌，融資與不限用途借貸張數變化、合併維持率，依族群彙總"],
      ["cost.html", "持股成本", "主動ETF・融資・質借", null, "推估主動式 ETF、融資、不限用途借貸的平均成本、維持率與追繳價"],
      ["fragility.html", "籌碼脆弱", "散戶接手・融資・當沖", null, "六項籌碼結構訊號加總成脆弱分數：大戶賣散戶接、融資過熱、當沖、短線分點、借券、投信成本，附回測"],
      ["insider.html", "內部人"],
    ]],
    ["公司事件", [
      ["news.html", "重大訊息"],
      ["alert.html", "處置注意"],
      ["treasury.html", "庫藏股"],
      ["memo.html", "法說memo", "語氣・反應", null, "法說會簡報整理成 memo：一句話重點、數字、展望、要追的點，標語氣並對照法說後超額報酬"],
      ["capital.html", "現增・GDR", "進度・稀釋", null, "現金增資與海外存託憑證：董事會決議、認股基準日、訂價、收足股款，新股占股本與相當幾天成交量"],
      ["cb.html", "CB詢圈", "行事曆・常客分點", [/^cb-/]],
    ]],
    ["個股研究", [
      ["kline.html", "K線"],
      ["fin.html", "財報"],
      ["analyst.html", "外資報告"],
    ]],
    ["ETF", [
      ["etf.html", "ETF持股", "持股變化・買賣超・規模", null, "個股被哪些 ETF 持有、每日持股變化、主動式／被動式買賣超、主動調倉、全體 ETF 規模與折溢價"],
      ["rebaltrack.html", "ETF調整進度", "換股每日買賣・完成度・累積利差", null, "被動 ETF 定審換股期間，每天各成分股買賣多少張、完成幾成、還剩多少，以及從調整前一天收盤算的累積利差；2025 年起歷次換股可比較"],
      ["etfcrowd.html", "ETF擁擠度", "占股本・申贖帶動・重疊", null, "個股被 ETF 合計持有多少股本、幾天量才消化得完，近 5 日申購贖回帶動的被動買賣，大型 ETF 持股重疊度"],
    ]],
  ];

  /* 同一個導覽項目底下的分頁（2026-11-11 精簡頁面：合併成一個入口、頁面上方用分頁切換）。
     頁面放 <nav class="ptabs"></nav>，本檔自動填入；第一個是主頁，其餘要在 GROUPS／TOP 的 also 裡。 */
  var PTABS = [
    [["broker.html", "全市場前 15 大"], ["conc.html", "集中度"], ["rtbrk.html", "盤中上櫃券商買超"], ["watch.html", "重點分點"], ["local.html", "地方主力"]],
    [["chips.html", "法人・借券・集保"], ["trust.html", "投信明細"]],
    [["newhigh.html", "創新高"], ["limitup.html", "漲停"]],
    [["rotation.html", "族群輪動"], ["flow.html", "資金流向熱力圖"], ["industry.html", "細產業強弱・查詢"], ["supply.html", "供應鏈圖"], ["net.html", "產業神經圖"]],
    [["futures.html", "台指期・選擇權"], ["txo.html", "台指選擇權未平倉"], ["gex.html", "選擇權 Gamma"], ["settle.html", "結算日套利"]],
    [["events.html", "市場行事曆"], ["calendar.html", "指數調整"], ["review.html", "00919 定審預估"], ["review713.html", "00713 定審預估"], ["review929.html", "00929 定審預估"], ["review918.html", "00918 定審預估"]],
  ];

  /* 各頁資料來源（附在頁尾） */
  var SRC = {
    index: "證交所、櫃買中心、富邦證券分點、臺灣指數公司、公開資訊觀測站",
    memo: "公開資訊觀測站法說會一覽與簡報、重大訊息；證交所、櫃買中心每日收盤行情；memo 由 AI 摘要",
    capital: "公開資訊觀測站重大訊息；證交所、櫃買中心每日收盤行情；集保結算所",
    etfcrowd: "各投信申購買回清單、證交所 ETF 淨值揭露、證交所與櫃買中心每日收盤行情、集保結算所",
    daytrade: "證交所、櫃買中心現股當沖統計與每日收盤行情；富邦證券分點進出",
    market: "證交所、櫃買中心每日收盤行情與融資融券、臺灣期貨交易所、集保結算所",
    ranking: "證交所、櫃買中心每日收盤行情", flow: "證交所、櫃買中心每日收盤行情", rotation: "證交所、櫃買中心每日收盤行情、櫃買中心產業價值鏈平台", industry: "證交所、櫃買中心產業分類與產業價值鏈平台", net: "法說會簡報（公開資訊觀測站）與本站法說 memo、證交所與櫃買中心每日收盤行情", supply: "法說會簡報（公開資訊觀測站）、公開新聞、櫃買中心產業價值鏈平台、證交所與櫃買中心每日收盤行情、鉅亨網外資報告",
    newhigh: "證交所、櫃買中心每日收盤行情；產業分類與產業價值鏈平台",
    rebaltrack: "各投信 ETF 每日持股；臺灣指數公司定審結果；證交所、櫃買中心每日收盤行情與除權息",
    closegap: "FinMind 台股逐筆成交（整天全市場）；證交所、櫃買中心每日收盤行情；各投信 ETF 每日持股",
    limitup: "證交所、櫃買中心每日收盤行情；產業價值鏈平台",
    signal: "證交所、櫃買中心每日收盤行情與現股當沖統計；除權息參考價；產業價值鏈平台",
    commod: "Yahoo Finance 國外期貨、新浪財經 中國期貨與 LME、鉅亨網 波羅的海指數、上海航運交易所 SCFI／CCFI、DRAMeXchange 記憶體現貨；台股為證交所、櫃買中心行情",
    us: "Yahoo Finance 美股收盤、Nasdaq 財報行事曆；證交所、櫃買中心行情；供應鏈名單為法說、年報與新聞整理",
    screen: "證交所、櫃買中心行情與法人資料；公開資訊觀測站財報", chips: "證交所、櫃買中心三大法人／借券／當沖；集保結算所股權分散表",
    trust: "證交所、櫃買中心三大法人買賣超、當沖與每日收盤行情；產業價值鏈平台",
    futures: "臺灣期貨交易所", txo: "臺灣期貨交易所", gex: "臺灣期貨交易所（三大法人選擇權買賣權分計、各序列行情；gamma 為本站推估）", settle: "臺灣期貨交易所、臺灣證券交易所、證券櫃檯買賣中心", broker: "富邦證券券商分點進出", watch: "富邦證券券商分點進出", local: "富邦證券券商分點進出", conc: "富邦證券券商分點進出、證交所與櫃買中心每日收盤行情", rtbrk: "櫃買中心盤中熱門股證券商進出排行",
    chipdiff: "證交所、櫃買中心三大法人／借券／融資融券／借貸款項擔保品與每日行情；集保結算所股權分散表；富邦證券分點進出",
    margin: "證交所、櫃買中心融資融券", fragility: "證交所、櫃買中心行情、三大法人、借券、當沖、融資融券；富邦證券分點", heavy: "投信 0050 每日持股；證交所、櫃買中心融資融券、借貸款項擔保品與每日行情", cost: "各投信 ETF 每日持股；證交所、櫃買中心融資融券、借貸款項擔保品與每日行情", insider: "公開資訊觀測站內部人申報", news: "公開資訊觀測站重大訊息與行事曆",
    alert: "證交所、櫃買中心處置及注意股公告", treasury: "公開資訊觀測站庫藏股；富邦證券分點", cb: "公開資訊觀測站、金管會、證交所、櫃買中心", "cb-broker": "公開資訊觀測站、金管會、富邦證券分點",
    digest: "本站各頁資料彙整（證交所、櫃買中心、臺灣期貨交易所、產業價值鏈平台）；判讀參考公開新聞",
    stock: "本站各頁資料彙整（公開資訊觀測站、證交所、櫃買中心、集保、各投信、富邦證券分點、鉅亨網）",
    kline: "證交所、櫃買中心每日收盤行情（還原權息自算）", fin: "公開資訊觀測站月營收與季報", analyst: "鉅亨網（FactSet 共識、外資報告）",
    etf: "各投信官網每日持股、證交所 ETF 淨值揭露、集保結算所", calendar: "臺灣指數公司、MSCI、富時", review: "臺灣指數公司編製規則；證交所股利分派情形與除權除息；櫃買中心除權除息；公開資訊觀測站季報、重訊、內部人持股；群益投信 00919 持股；證交所、櫃買中心行情", review713: "元大投信 00713 公開說明書與每日持股；FinMind 現金流量表與股利政策；公開資訊觀測站季報、內部人持股；證交所行情與除權息", review929: "臺灣指數公司公告；證交所、櫃買中心行情與除權除息；證交所股利分派情形；公開資訊觀測站季報、重訊、內部人持股、股利分派頻率；FinMind 股利政策；復華投信 00929 每日持股", review918: "公開資訊觀測站季報、內部人持股；集保結算所；證交所、櫃買中心行情與除權息；FinMind 股利政策、除權息結果、歷史股價；臺灣指數公司公告；大華銀投信 00918 每日持股", events: "美國勞工統計局、經濟分析局、普查局、聯準會、中央銀行、財政部、經濟部、主計總處、國發會年度發布時程；Nasdaq 財報行事曆；公開資訊觀測站法說會與除權息；本站指數、處置、期貨資料", health: "本站各項資料抓取紀錄",
  };

  var CSS = `
  .nav-row{gap:0 28px;}
  .brand{text-decoration:none; flex-shrink:0; white-space:nowrap;}
  @media (max-width:860px){ .nav-row{gap:0 10px !important;} .brand{gap:6px !important;} .brand-mark{font-size:19px !important;} }
  .gnav{flex:1; display:flex; align-items:center; font-size:14px; white-space:nowrap;}
  .gnav a{text-decoration:none;}
  .gnav .gs{display:flex; align-items:center; gap:6px;}
  .gnav .gl, .gnav .home{display:flex; align-items:center; gap:5px; padding:8px 10px; background:none; border:0; font:inherit; color:var(--text-muted); cursor:pointer; transition:color .15s ease;}
  .gnav .gl::after{content:""; width:5px; height:5px; border-right:1.5px solid currentColor; border-bottom:1.5px solid currentColor; transform:rotate(45deg); margin:-3px 0 0 3px; opacity:.7;}
  .gnav .gl:hover, .gnav .home:hover, .gnav .g:hover .gl{color:var(--text);}
  .gnav .cur > .gl, .gnav .home[aria-current]{color:var(--text); font-weight:600;}
  .gnav .g{position:relative;}
  .gnav .gm{display:none; position:absolute; left:0; top:100%; min-width:210px; padding:8px 0; background:var(--panel-2, #182531); border:1px solid var(--line-strong); border-radius:var(--radius-m, 6px); box-shadow:0 12px 32px rgba(0,0,0,.45); z-index:50;}
  .gnav .g:hover .gm, .gnav .g.open .gm{display:block;}
  .gnav .g::before{content:""; position:absolute; left:0; right:0; top:100%; height:6px;}
  .gnav .gm a{display:block; padding:8px 16px; color:var(--text);}
  .gnav .gm a:hover{background:var(--active);}
  .gnav .gm a[aria-current]{background:var(--active); font-weight:600;}
  .gnav .gm small{display:block; font-size:11.5px; color:var(--text-faint); margin-top:2px;}
  .gnav .side{margin-left:auto; font-size:12.5px; color:var(--text-faint);}
  .gnav .side:hover, .gnav .side[aria-current]{color:var(--text);}
  .gnav-btn{display:none;}
  .ds-asof{display:flex; flex-wrap:wrap; align-items:baseline; gap:4px 14px; margin:6px 0 10px; font-size:12.5px; color:var(--text-faint);}
  .ds-asof > span:first-child{color:var(--text-muted);}
  .ds-asof b{font-weight:600; color:var(--text-muted); font-variant-numeric:tabular-nums; margin-left:4px;}
  .ds-asof .old b, .ds-asof .old em{color:#E0A84E;}
  .ds-asof em{font-style:normal; font-size:11.5px; margin-left:4px;}
  /* 外觀（2026-10 改版）：低彩度深海藍底、單一黑體、強調色只用在資料上；各頁 :root 的同名變數由這裡蓋過 */
  html[data-theme="dark"]{
    --ink:#101419; --panel:#171C22; --panel-2:#1E242B; --active:#262D35;
    --line:rgba(220,235,255,.08); --line-strong:rgba(220,235,255,.15);
    --text:#E6EBF0; --text-muted:#A9B2BC; --text-faint:#8B95A0;
    --brass:#C9A45E; --brass-dim:#8A7240; --brass-soft:rgba(201,164,94,.14); --rise:#EB5B50; --fall:#3DB474;
    color-scheme:dark;
  }
  html[data-theme="light"]{
    --ink:#F6F7F8; --panel:#FFFFFF; --panel-2:#EFF0F2; --active:#E8E9EC;
    --line:rgba(0,0,0,.09); --line-strong:rgba(0,0,0,.16);
    --text:#121417; --text-muted:#4A4F57; --text-faint:#666B73;
    --brass:#8C6420; --brass-dim:#C4A469; --brass-soft:rgba(140,100,32,.12); --rise:#CC2F25; --fall:#127A45;
    color-scheme:light;
  }
  body{background:var(--ink);}
  h1, h2, h3, .brand-mark{font-family:'Noto Sans TC','PingFang TC','Microsoft JhengHei',sans-serif !important; letter-spacing:0 !important;}
  h1{font-weight:700;} h2, h3{font-weight:600;}
  :root h1{font-size:26px; line-height:1.3;}
  .eyebrow{display:none !important;}
  header.site{background:var(--ink) !important; -webkit-backdrop-filter:none; backdrop-filter:none;}
  .brand-mark{font-weight:700;}
  @media (max-width: 860px){ :root h1{font-size:22px;} }
  :root .page-head{padding-top:32px;}
  /* 切換鈕：選中＝中性底色加粗，不再用金色框（金色留給資料） */
  :root main button[aria-pressed="true"]{background:var(--active); border-color:var(--line-strong); color:var(--text); font-weight:600;}
  :root main button[aria-pressed="false"]:hover{color:var(--text); border-color:var(--text-faint);}
  html[data-theme="light"] .gnav .gm{box-shadow:0 12px 32px rgba(14,22,32,.14);}
  html[data-theme="light"] .gs-modal{background:rgba(14,22,32,.35);}
  html[data-theme="light"] .gs-box{box-shadow:0 20px 50px rgba(14,22,32,.2);}
  html[data-theme="light"] .tx-over{box-shadow:inset -16px 0 14px -14px rgba(148,108,37,.5);}
  .gtheme{order:6; display:flex; align-items:center; justify-content:center; width:34px; height:32px; margin-left:8px; background:none; border:1px solid var(--line-strong); border-radius:var(--radius-s, 3px); color:var(--text-muted); cursor:pointer;}
  .gtheme:hover{color:var(--text); border-color:var(--text-faint);}
  .gnav .side{display:flex; align-items:center; gap:6px; color:var(--text-muted);}
  .hdot{width:7px; height:7px; border-radius:50%; background:var(--text-faint); flex:none;}
  .hdot.ok{background:var(--fall, #3FAE72);} .hdot.warn{background:var(--brass);} .hdot.error{background:var(--rise, #E1594F);}
  /* 個股搜尋 */
  .gsearch{order:5; display:flex; align-items:center; gap:8px; margin-left:14px; padding:6px 8px 6px 10px; min-width:150px; background:var(--panel, #141F2B); border:1px solid var(--line-strong); border-radius:var(--radius-s, 3px); color:var(--text-faint); font:inherit; font-size:13px; cursor:pointer; white-space:nowrap;}
  .gsearch:hover{border-color:var(--text-faint); color:var(--text-muted);}
  .gsearch svg{flex:none;}
  .gsearch kbd{margin-left:auto; font-family:'IBM Plex Mono',monospace; font-size:11px; padding:0 5px; border:1px solid var(--line-strong); border-radius:3px; color:var(--text-faint);}
  .gs-modal{position:fixed; inset:0; z-index:100; background:rgba(0,0,0,.6); display:flex; justify-content:center; align-items:flex-start; padding:9vh 12px 12px;}
  .gs-modal[hidden]{display:none;}
  .gs-box{width:min(600px,100%); max-height:80vh; display:flex; flex-direction:column; background:var(--panel-2, #182531); border:1px solid var(--line-strong); border-radius:var(--radius-m, 6px); box-shadow:0 20px 50px rgba(0,0,0,.5); overflow:hidden;}
  .gs-in{display:flex; align-items:center; gap:10px; padding:12px 14px; border-bottom:1px solid var(--line-strong); color:var(--text-faint);}
  .gs-in input::-webkit-search-cancel-button{display:none;}
  .gs-in input{flex:1; min-width:0; background:none; border:0; outline:none; color:var(--text); font:inherit; font-size:16px;}
  .gs-in button{background:none; border:1px solid var(--line-strong); border-radius:3px; color:var(--text-faint); font:inherit; font-size:12px; padding:2px 8px; cursor:pointer;}
  .gs-list{overflow-y:auto; padding:4px 0;}
  .gs-head{padding:10px 16px 4px; font-size:12px; color:var(--text-faint);}
  .gs-empty{padding:18px 16px; font-size:13.5px; color:var(--text-muted); line-height:1.8;}
  .gs-row{display:grid; grid-template-columns:minmax(0,1fr) auto; align-items:center; gap:2px 10px; padding:9px 12px 9px 16px; border-left:2px solid transparent;}
  .gs-row.on{background:var(--active); border-left-color:var(--text-faint);}
  .gs-main{display:flex; align-items:baseline; gap:8px; text-decoration:none; color:var(--text); font-size:15px; min-width:0;}
  .gs-main b{font-family:'IBM Plex Mono',monospace; font-weight:500; font-size:13.5px; color:var(--text-muted);}
  .gs-main small{font-size:11.5px; color:var(--text-faint);}
  .gs-star{background:none; border:0; padding:4px 6px; font-size:18px; line-height:1; color:var(--text-faint); cursor:pointer;}
  .gs-star[aria-pressed="true"]{color:var(--brass);}
  .gs-links{grid-column:1/-1; display:flex; flex-wrap:wrap; gap:4px 14px; font-size:12.5px;}
  .gs-links a{color:var(--text-muted); text-decoration:none; padding:2px 0;}
  .gs-links a:hover{color:var(--text);}
  .gs-tip{padding:8px 16px; border-top:1px solid var(--line); font-size:11.5px; color:var(--text-faint);}
  /* 表格：橫向捲動提示、數字等寬 */
  td, th{font-variant-numeric:tabular-nums;}
  .tx-auto{overflow-x:auto;}
  .tx-over{-webkit-overflow-scrolling:touch; box-shadow:inset -16px 0 14px -14px rgba(198,161,91,.55);}
  .tx-over.tx-end{box-shadow:none;}
  .tx-hint{display:none; font-size:12px; color:var(--text-faint); margin:6px 0 4px; text-align:right;}
  .tx-hint.show{display:block;}
  .tx-hint::before{content:"← "; color:var(--brass);} .tx-hint::after{content:" →"; color:var(--brass);}
  /* 表格排序（共用）：點欄位標題切換 大→小／小→大／原順序 */
  th.ts{cursor:pointer; user-select:none; -webkit-user-select:none;}
  th.ts:hover, th.ts.ts-on{color:var(--text);}
  th.ts:focus-visible{outline:1px solid var(--brass); outline-offset:-2px;}
  th.ts::after{content:"⇅"; margin-left:3px; font-size:.85em; opacity:.28;}
  th.ts[aria-sort="descending"]::after{content:"▼"; opacity:1; color:var(--brass);}
  th.ts[aria-sort="ascending"]::after{content:"▲"; opacity:1; color:var(--brass);}
  tr.ts-hide{display:none;}
  /* 載入中骨架 */
  .skel-box{display:block; padding:6px 0;}
  .skel{display:block; height:12px; margin:9px 0; border-radius:3px; background:var(--panel-2);}
  .foot-extra{margin:14px 0 0; font-size:12px; color:var(--text-faint); line-height:1.8;}
  .foot-extra a{color:var(--text-muted); text-decoration:none;} .foot-extra a:hover{color:var(--text);}
  .foot-extra kbd{font-family:'IBM Plex Mono',monospace; font-size:11px; padding:0 4px; border:1px solid var(--line-strong); border-radius:3px;}
  @media (max-width:1180px) and (min-width:861px){ .gsearch{min-width:0;} .gsearch span, .gsearch kbd{display:none;} }
  @media (max-width:860px){
    .nav-row{flex-wrap:wrap;}
    .gnav-btn{order:2; display:flex; align-items:center; justify-content:center; width:44px; height:40px; margin-left:8px; background:none; border:1px solid var(--line-strong); border-radius:var(--radius-s, 3px); color:var(--text); cursor:pointer;}
    .gnav-btn span, .gnav-btn span::before, .gnav-btn span::after{display:block; position:relative; width:16px; height:1.5px; background:currentColor; transition:transform .2s ease;}
    .gnav-btn span::before, .gnav-btn span::after{content:""; position:absolute; left:0;}
    .gnav-btn span::before{top:-5px;} .gnav-btn span::after{top:5px;}
    .gnav-btn[aria-expanded="true"] span{background:transparent;}
    .gnav-btn[aria-expanded="true"] span::before{transform:translateY(5px) rotate(45deg);}
    .gnav-btn[aria-expanded="true"] span::after{transform:translateY(-5px) rotate(-45deg);}
    .gnav{display:none; order:3; flex-basis:100%; flex-direction:column; align-items:stretch; font-size:15px; max-height:calc(100vh - 70px); overflow-y:auto; margin-top:8px;}
    .gnav.show{display:flex;}
    .gnav .gs{flex-direction:column; align-items:stretch; gap:0;}
    .gnav .gl, .gnav .home{width:100%; justify-content:space-between; padding:13px 2px; border-bottom:1px solid var(--line); color:var(--text);}
    .gnav .gl::after{margin:-4px 4px 0 0; transition:transform .2s ease;}
    .gnav .g.x > .gl::after{transform:rotate(-135deg); margin-top:3px;}
    .gnav .g::before{display:none;}
    .gnav .gm, .gnav .g:hover .gm, .gnav .g.open .gm{display:none; position:static; min-width:0; padding:4px 0 8px 14px; background:none; border:0; box-shadow:none;}
    .gnav .g.x .gm{display:block;}
    .gnav .gm a{padding:12px 0; font-size:15px;}
    .gnav .gm small{display:inline; margin:0 0 0 8px;}
    .gsearch{order:1; margin-left:auto; min-width:0; height:40px; padding:0 12px; color:var(--text-muted);}
    .gsearch span, .gsearch kbd{display:none;}
    .gtheme{order:1; width:40px; height:40px; margin-left:8px;}
    .tx-stick table tr > :first-child, .tx-stick2 table tr > :nth-child(2){position:sticky; left:0; z-index:1; background:var(--tx-bg, var(--ink));}
    .tx-stick table tr > :first-child, .tx-stick2 table tr > :nth-child(2){box-shadow:6px 0 8px -6px rgba(0,0,0,.6);}
    .tx-stick2 table tr > :first-child{position:sticky; left:0; z-index:1; background:var(--tx-bg, var(--ink));}
    .tx-stick2 table tr > :nth-child(2){left:var(--tx-l1, 40px);}
    .gs-modal{padding-top:8px;}
    .gs-box{max-height:calc(100vh - 16px);}
    .gs-links{gap:2px 16px;} .gs-links a{padding:6px 0;}
    .gnav .gm a:hover{background:none;}
    .gnav .side{margin:12px 0 4px; padding:10px 2px; font-size:14px;}
  }`;

  var path = location.pathname.split("/").pop().replace(/\.html$/, "") || "index";
  var hit = function (href, also) {
    var p = href.split("#")[0].replace(/\.html$/, "");
    if (href.indexOf("#") < 0 && p === path) return true;
    return (also || []).some(function (a) { return a instanceof RegExp ? a.test(path) : a === path; });
  };
  var cur = function (on) { return on ? ' aria-current="page"' : ""; };

  var mobileNow = window.matchMedia("(max-width:860px)").matches;
  var html = '<a class="home" href="index.html"' + cur(path === "index") + ">首頁</a>";
  TOP.forEach(function (t) {
    html += '<a class="home" href="' + t[0] + '" title="' + t[2] + '"' + cur(hit(t[0], t[3])) + ">" + t[1] + "</a>";
  });
  GROUPS.forEach(function (g) {
    var on = false, items = g[1].map(function (it) {
      var h = hit(it[0], it[3]);
      on = on || h;
      return '<a href="' + it[0] + '"' + cur(h) + (it[4] ? ' title="' + it[4] + '"' : "") + ">" + it[1] + (it[2] ? "<small>" + it[2] + "</small>" : "") + "</a>";
    }).join("");
    html += '<div class="g' + (on ? " cur x" : "") + '"><button type="button" class="gl" aria-expanded="' + (on && mobileNow) + '">' + g[0] +
      '</button><div class="gm">' + items + "</div></div>";
  });

  var style = document.createElement("style");
  style.textContent = CSS;
  document.head.appendChild(style);

  /* ---------- 成交值濾網（全站共用，選擇存在這台裝置） ----------
     2026-11-04 Leo：所有拿全市場或超過 200 檔個股排名的表都要有。資料 data/liq.json＝近 5 日平均成交值（億）。
     頁面用法：TideLiq.mount(容器元素, 重畫函式)；篩選時 rows.filter(r => TideLiq.pass(r.code))，搜尋代號時可略過。 */
  window.TideLiq = (function () {
    var OPTS = [[0, "不限"], [0.5, "≥ 0.5 億"], [1, "≥ 1 億"], [5, "≥ 5 億"], [20, "≥ 20 億"]];
    var KEY = "tide.liq", th = 1, V = null, subs = [], boxes = [];
    try { var sv = localStorage.getItem(KEY); if (sv != null && sv !== "" && !isNaN(+sv)) th = +sv; } catch (e) {}
    var fire = function () { subs.forEach(function (f) { try { f(th); } catch (e) { console.error(e); } }); };
    var paint = function () {
      boxes.forEach(function (b) {
        b.querySelectorAll("button").forEach(function (x) { x.setAttribute("aria-pressed", +x.dataset.v === th); });
      });
    };
    var ready = fetch("data/liq.json", { cache: "no-cache" }).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { V = d && d.v ? d.v : {}; api.date = d && d.date; api.n = d && d.n; fire(); })
      .catch(function () { V = {}; });
    var api = {
      ready: ready,
      get: function () { return th; },
      val: function (code) { return V ? V[code] : undefined; },
      /* 沒載入完或「不限」時全部通過；沒有成交值資料的代號當成 0 */
      pass: function (code) { return !th || !V || (V[code] || 0) >= th; },
      set: function (v) { th = +v || 0; try { localStorage.setItem(KEY, th); } catch (e) {} paint(); fire(); },
      mount: function (el, onChange) {
        if (typeof el === "string") el = document.getElementById(el);
        if (onChange) subs.push(onChange);
        if (!el) return;
        el.classList.add("liq");
        el.title = "近 5 個交易日平均成交值；選擇會套用到全站的排名表";
        el.innerHTML = '<span class="liq-k">日均成交值</span>' + OPTS.map(function (o) {
          return '<button type="button" data-v="' + o[0] + '" aria-pressed="' + (o[0] === th) + '">' + o[1] + "</button>";
        }).join("");
        el.addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) api.set(b.dataset.v); });
        boxes.push(el);
      },
    };
    var st = document.createElement("style");
    st.textContent = ".liq{display:inline-flex;flex-wrap:wrap;align-items:center;gap:6px}.liq[hidden]{display:none}" +
      ".liq .liq-k{font-size:12px;color:var(--text-faint);margin-right:2px}" +
      ".liq button{background:none;border:1px solid var(--line-strong);color:var(--text-muted);padding:5px 11px;border-radius:3px;cursor:pointer;font:inherit;font-size:13px}" +
      ".liq button[aria-pressed=true]{border-color:var(--text-faint);color:var(--text)}";
    document.head.appendChild(st);
    return api;
  })();

  window.TideNav = { TOP: TOP, GROUPS: GROUPS, PTABS: PTABS };

  /* 頁面分頁列 */
  (function () {
    var set = PTABS.filter(function (g) { return g.some(function (t) { return t[0].replace(/\.html$/, "") === path; }); })[0];
    var fill = function () {
      document.querySelectorAll("nav.ptabs").forEach(function (el) {
        if (!set) { el.remove(); return; }
        el.setAttribute("aria-label", "分頁");
        el.innerHTML = set.map(function (t) {
          return '<a href="' + t[0] + '"' + cur(t[0].replace(/\.html$/, "") === path) + ">" + t[1] + "</a>";
        }).join("");
      });
    };
    var st = document.createElement("style");
    st.textContent = "nav.ptabs{display:flex;gap:6px;margin-top:24px;border-bottom:1px solid var(--line);overflow-x:auto;scrollbar-width:none}" +
      "nav.ptabs::-webkit-scrollbar{display:none}" +
      "nav.ptabs a{padding:10px 16px;font-size:14px;color:var(--text-muted);text-decoration:none;border-bottom:2px solid transparent;margin-bottom:-1px;white-space:nowrap}" +
      "nav.ptabs a:hover{color:var(--text)}nav.ptabs a[aria-current=page]{color:var(--text);border-bottom-color:var(--text);font-weight:500}" +
      "@media (max-width:860px){nav.ptabs a{padding:10px 12px}}";
    document.head.appendChild(st);
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fill); else fill();
  })();

  var nav = document.querySelector("nav.gnav");
  if (!nav) return;
  nav.setAttribute("aria-label", "主選單");
  nav.innerHTML = '<div class="gs">' + html + '</div><a class="side" href="health.html" title="每天的資料是否都有正確抓到"' + cur(path === "health") + '><i class="hdot"></i>資料健檢</a>';

  var btn = document.createElement("button");
  btn.type = "button";
  btn.className = "gnav-btn";
  btn.setAttribute("aria-label", "選單");
  btn.setAttribute("aria-expanded", "false");
  btn.innerHTML = "<span></span>";
  nav.parentNode.insertBefore(btn, nav);
  btn.addEventListener("click", function () {
    var open = nav.classList.toggle("show");
    btn.setAttribute("aria-expanded", open);
  });

  var mobile = window.matchMedia("(max-width:860px)");
  var closeAll = function (except) {
    nav.querySelectorAll(".g.open").forEach(function (g) {
      if (g !== except) { g.classList.remove("open"); g.firstChild.setAttribute("aria-expanded", "false"); }
    });
  };
  nav.querySelectorAll(".gl").forEach(function (b) {
    b.addEventListener("click", function () {
      var g = b.parentNode;
      if (mobile.matches) {
        b.setAttribute("aria-expanded", g.classList.toggle("x"));
      } else {
        closeAll(g);
        b.setAttribute("aria-expanded", g.classList.toggle("open"));
      }
    });
  });
  document.addEventListener("click", function (e) { if (!nav.contains(e.target)) closeAll(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeAll(); });
  /* ---------- 資料健檢燈號 ---------- */
  var loadLater = window.requestIdleCallback || function (f) { setTimeout(f, 300); };
  loadLater(function () {
    fetch("data/health.json", { cache: "no-cache" }).then(function (r) { return r.ok ? r.json() : null; }).then(function (h) {
      var dot = nav.querySelector(".hdot");
      if (!h || !dot || !h.count) return;
      var c = h.count, k = c.error ? "error" : c.warn ? "warn" : "ok";
      dot.className = "hdot " + k;
      dot.parentNode.title = c.error ? c.error + " 項資料異常，點開看細節" : c.warn ? c.warn + " 項需留意" : "資料全部正常（" + (h.generated || "") + "）";
    }).catch(function () {});
  });

  /* ---------- 自選股（存在這台裝置的瀏覽器） ---------- */
  var WKEY = "tide.watch";
  var Watch = window.TideWatch = {
    list: function () { try { return JSON.parse(localStorage.getItem(WKEY)) || []; } catch (e) { return []; } },
    has: function (c) { return Watch.list().indexOf(c) >= 0; },
    toggle: function (c) {
      var l = Watch.list(), i = l.indexOf(c);
      if (i >= 0) l.splice(i, 1); else l.push(c);
      try { localStorage.setItem(WKEY, JSON.stringify(l)); } catch (e) {}
      document.dispatchEvent(new CustomEvent("tide:watch", { detail: l }));
      return i < 0;
    },
  };

  /* ---------- 個股搜尋（/ 開啟） ---------- */
  var esc = function (x) { return String(x == null ? "" : x).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); };
  var ICON = '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="5"/><path d="M11 11l3.5 3.5"/></svg>';
  var sbtn = document.createElement("button");
  sbtn.type = "button";
  sbtn.className = "gsearch";
  sbtn.setAttribute("aria-label", "搜尋個股");
  sbtn.innerHTML = ICON + "<span>搜尋個股</span><kbd>/</kbd>";
  nav.parentNode.insertBefore(sbtn, btn);

  var SUN = '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="8" cy="8" r="3"/><path d="M8 1v2M8 13v2M1 8h2M13 8h2M3 3l1.4 1.4M11.6 11.6L13 13M3 13l1.4-1.4M11.6 4.4L13 3"/></svg>';
  var MOON = '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M13.5 9.5A5.5 5.5 0 1 1 6.5 2.5a4.5 4.5 0 0 0 7 7z"/></svg>';
  var tbtn = document.createElement("button");
  tbtn.type = "button";
  tbtn.className = "gtheme";
  var paintT = function () {
    tbtn.innerHTML = theme === "light" ? MOON : SUN;
    tbtn.title = theme === "light" ? "切換深色模式" : "切換淺色模式";
    tbtn.setAttribute("aria-label", tbtn.title);
  };
  paintT();
  tbtn.addEventListener("click", function () {
    setTheme(theme === "light" ? "dark" : "light");
    try { localStorage.setItem("tide.theme", theme); } catch (e) {}
    paintT();
    document.dispatchEvent(new CustomEvent("tide:theme", { detail: theme }));
  });
  nav.parentNode.insertBefore(tbtn, btn);

  var modal = document.createElement("div");
  modal.className = "gs-modal";
  modal.hidden = true;
  modal.innerHTML = '<div class="gs-box" role="dialog" aria-modal="true" aria-label="搜尋個股">' +
    '<div class="gs-in">' + ICON + '<input type="search" placeholder="代號或名稱，例如 2330、台積電" autocomplete="off" enterkeyhint="go" aria-label="股票代號或名稱"><button type="button">Esc</button></div>' +
    '<div class="gs-list"></div><div class="gs-tip">Enter 看綜合查詢・↑↓ 選擇・☆ 加入自選（存在這台裝置）</div></div>';
  document.body ? document.body.appendChild(modal) : document.addEventListener("DOMContentLoaded", function () { document.body.appendChild(modal); });
  var input = modal.querySelector("input"), list = modal.querySelector(".gs-list");
  var STOCKS = null, NAMES = {}, hits = [], sel = 0;
  var MKT = { TWSE: "上市", TPEx: "上櫃", TPEX: "上櫃", OTC: "上櫃" };
  var LINKS = [["K線", "kline.html#s="], ["財報", "fin.html#s="], ["分點", "broker.html?s="], ["重訊", "news.html#s="], ["內部人", "insider.html#s="], ["ETF持有", "etf.html?stock="]];

  var loadStocks = function () {
    if (STOCKS) return Promise.resolve();
    return (window.TideJSON ? window.TideJSON("data/kline/index.json") : fetch("data/kline/index.json").then(function (r) { return r.json(); })).then(function (d) {
      STOCKS = d.stocks;
      STOCKS.forEach(function (x) { NAMES[x[0]] = x; });
    }).catch(function () { STOCKS = []; });
  };
  var row = function (x, i) {
    var on = Watch.has(x[0]);
    return '<div class="gs-row' + (i === sel ? " on" : "") + '" data-i="' + i + '">' +
      '<a class="gs-main" href="stock.html#s=' + encodeURIComponent(x[0]) + '"><b>' + esc(x[0]) + "</b>" + esc(x[1]) + "<small>" + (MKT[x[2]] || esc(x[2] || "")) + "</small></a>" +
      '<button type="button" class="gs-star" data-code="' + esc(x[0]) + '" aria-pressed="' + on + '" title="' + (on ? "移出自選" : "加入自選") + '">' + (on ? "★" : "☆") + "</button>" +
      '<div class="gs-links">' + LINKS.map(function (l) { return '<a href="' + l[1] + encodeURIComponent(x[0]) + '">' + l[0] + "</a>"; }).join("") + "</div></div>";
  };
  var render = function () {
    var q = input.value.trim().toUpperCase();
    if (!STOCKS) { list.innerHTML = '<div class="gs-empty">載入股票清單…</div>'; return; }
    if (!q) {
      hits = Watch.list().map(function (c) { return NAMES[c] || [c, "", ""]; });
      list.innerHTML = hits.length ? '<div class="gs-head">我的自選 ' + hits.length + " 檔</div>" + hits.map(row).join("")
        : '<div class="gs-empty">輸入股票代號或名稱，看它最近的重訊、籌碼、內部人等所有動作，或直接跳到 K 線、財報、分點。<br>按 ☆ 可以把常看的股票加入自選，首頁會列出自選股的最新漲跌。</div>';
      return;
    }
    var exact = [], pre = [], name = [];
    STOCKS.forEach(function (x) {
      if (x[0] === q) exact.push(x);
      else if (x[0].indexOf(q) === 0) pre.push(x);
      else if (x[1].toUpperCase().indexOf(q) >= 0) name.push(x);
    });
    hits = exact.concat(pre, name).slice(0, 12);
    if (sel >= hits.length) sel = 0;
    list.innerHTML = hits.length ? hits.map(row).join("") : '<div class="gs-empty">找不到「' + esc(input.value.trim()) + "」</div>";
  };
  var go = function (href) {
    var u = new URL(href, location.href);
    var same = u.pathname.replace(/\.html$/, "") === location.pathname.replace(/\.html$/, "");
    location.href = u.href;
    if (same && u.hash) location.reload();  // 同一頁只換 hash 的頁面不一定會重新讀取
  };
  var openSearch = function () {
    modal.hidden = false;
    document.documentElement.style.overflow = "hidden";
    input.value = "";
    sel = 0;
    render();
    input.focus();
    loadStocks().then(render);
  };
  var closeSearch = function () {
    modal.hidden = true;
    document.documentElement.style.overflow = "";
  };
  sbtn.addEventListener("click", openSearch);
  modal.addEventListener("click", function (e) {
    var star = e.target.closest(".gs-star");
    if (star) { Watch.toggle(star.dataset.code); render(); return; }
    var a = e.target.closest("a");
    if (a) { e.preventDefault(); closeSearch(); go(a.getAttribute("href")); return; }
    if (e.target === modal || e.target.closest(".gs-in button")) closeSearch();
  });
  input.addEventListener("input", function () { sel = 0; render(); });
  input.addEventListener("keydown", function (e) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!hits.length) return;
      sel = (sel + (e.key === "ArrowDown" ? 1 : hits.length - 1)) % hits.length;
      render();
      var on = list.querySelector(".gs-row.on");
      if (on) on.scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter" && hits[sel]) {
      e.preventDefault();
      closeSearch();
      go("stock.html#s=" + encodeURIComponent(hits[sel][0]));
    } else if (e.key === "Escape") {
      closeSearch();
    }
  });
  document.addEventListener("keydown", function (e) {
    var t = e.target, typing = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
    if (e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey && modal.hidden) {
      e.preventDefault();
      openSearch();
    }
  });

  /* ---------- 頁面載入後：骨架、表格捲動提示、頁尾 ---------- */
  var onReady = function () {
    // 「載入中…」換成骨架條，資料到了頁面程式會整個換掉
    document.querySelectorAll("main td, main p, main div").forEach(function (el) {
      if (el.childElementCount || !/^載入中/.test(el.textContent.trim())) return;
      var n = el.tagName === "TD" ? 4 : 2;
      el.setAttribute("aria-label", "載入中");
      el.innerHTML = '<span class="skel-box">' + Array.apply(null, Array(n)).map(function (_, i) {
        return '<span class="skel" style="width:' + [92, 78, 86, 64][i % 4] + '%"></span>';
      }).join("") + "</span>";
    });

    var foot = document.querySelector("footer .wrap") || document.querySelector("footer");
    if (foot && !foot.querySelector(".foot-extra")) {
      var p = document.createElement("p");
      p.className = "foot-extra";
      var src = SRC[path] || SRC[path.replace(/-.*/, "")];
      p.innerHTML = (src ? "資料來源：" + src + "。" : "") + '各表標題旁標示資料日期；抓取狀況見 <a href="health.html">資料健檢 →</a>' +
        '<br>按 <kbd>/</kbd> 搜尋個股，☆ 加入自選。';
      foot.appendChild(p);
    }
    showAsof();
    scanTables();
    sortScan();
    document.addEventListener("click", sortClick);
    document.addEventListener("keydown", function (e) { if ((e.key === "Enter" || e.key === " ") && e.target.matches && e.target.matches("th.ts")) { e.preventDefault(); sortClick(e); } });
    // 頁面重畫表格後馬上（畫面更新前）套回原本的排序
    new MutationObserver(sortScan).observe(document.querySelector("main") || document.body, { childList: true, subtree: true });
    var t = 0;
    new MutationObserver(function () { clearTimeout(t); t = setTimeout(scanTables, 150); })
      .observe(document.querySelector("main") || document.body, { childList: true, subtree: true });
    addEventListener("resize", function () { clearTimeout(t); t = setTimeout(scanTables, 150); });
  };


  // ── 各頁資料日期 ──
  // data/asof.json 由 scripts/asof_site.py 在部署時算好；每天都該更新的資料落後最新收盤日就標黃色「未更新」
  var WD = "日一二三四五六";
  var fmtAsof = function (d) {
    var v = d.date;
    if (d.kind === "month") return v.slice(0, 4) + "/" + v.slice(4, 6);
    if (d.kind === "quarter") return v;
    var m = /^(\d{4})-(\d{2})-(\d{2})(?: (\d{2}:\d{2}))?/.exec(v);
    if (!m) return v;
    var s = +m[2] + "/" + +m[3];
    if (m[4]) return s + " " + m[4];
    return s + "（" + WD[new Date(+m[1], +m[2] - 1, +m[3]).getDay()] + "）";
  };
  var showAsof = function () {
    var h1 = document.querySelector("main h1") || document.querySelector("h1");
    if (!h1 || document.querySelector(".ds-asof")) return;
    fetch("data/asof.json", { cache: "no-cache" }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      var keys = j && (j.pages[path] || j.pages[path.replace(/-.*/, "")]);
      if (!keys || !keys.length || document.querySelector(".ds-asof")) return;
      var el = document.createElement("div");
      el.className = "ds-asof";
      el.innerHTML = '<span title="來源還沒公布時，頁面上是前一次的資料">資料日期</span>' + keys.map(function (k) {
        var d = j.datasets[k];
        var old = d.daily && j.ref && d.date < j.ref;
        return "<span" + (old ? ' class="old" title="最新收盤是 ' + j.ref + '，這份資料來源還沒更新"' : "") + ">" + d.label +
          "<b>" + fmtAsof(d) + "</b>" + (old ? "<em>未更新</em>" : d.note ? "<em>" + d.note + "</em>" : "") + "</span>";
      }).join("");
      (h1.closest(".title-row") || h1).insertAdjacentElement("afterend", el);
    }).catch(function () {});
  };

  // ── 表格排序 ──
  // 所有 <main> 裡有 <thead> 的表格都能點欄位標題排序：數字欄先大→小，文字欄先小→大，第三下回原順序。
  // 頁面自己做排序的表格（標題有 data-k／data-sort）或 <table data-nosort> 不套用；
  // 欄位可用 <td data-v="數值"> 指定排序值；明細列（colspan、.sub-row、.detail）會跟著上一列走。
  var SORTS = {};
  var sortHead = function (tb) {
    var h = tb.tHead;
    if (!h || h.rows.length !== 1 || tb.hasAttribute("data-nosort")) return null;
    var ths = h.rows[0].cells;
    for (var i = 0; i < ths.length; i++)
      if (ths[i].colSpan > 1 || ths[i].rowSpan > 1 || ths[i].hasAttribute("data-k") || ths[i].hasAttribute("data-sort") || ths[i].classList.contains("sortable")) return null;
    return ths;
  };
  var sortKey = function (tb) {
    var a = tb.id ? tb : tb.closest("[id]") || document.body;
    return (a.id || "") + ":" + Array.prototype.indexOf.call(a.querySelectorAll("table"), tb);
  };
  var UNIT = { "萬": 1e4, "億": 1e8, "兆": 1e12, "k": 1e3, "K": 1e3, "M": 1e6, "B": 1e9 };
  var cellVal = function (td) {
    if (!td) return null;
    var v = td.getAttribute("data-v");
    if (v != null) return v === "" ? null : isNaN(+v) ? { s: v } : { n: +v, lead: 1 };
    var t = td.textContent.replace(/\s+/g, " ").trim();
    if (!t || /^[–—\-－]+$|^N\/?A$/i.test(t)) return null;
    var d = t.match(/^(\d{2,4})[\/.\-](\d{1,2})(?:[\/.\-](\d{1,2}))?(?!\d)/);
    if (d && !/^\d+\.\d+$/.test(t)) return { n: d[3] ? (+d[1] < 1000 ? +d[1] + 1911 : +d[1]) * 1e4 + +d[2] * 100 + +d[3] : +d[1] * 100 + +d[2], lead: 1 };
    var m = t.match(/([▲▼△▽+＋\-−－]?)\s*(\d[\d,]*(?:\.\d+)?|\.\d+)\s*([萬億兆kKMB])?/);
    if (!m) return { s: t };
    var n = +m[2].replace(/,/g, "") * (UNIT[m[3]] || 1);
    if (/[▼▽\-−－]/.test(m[1]) || /^連?[賣跌]/.test(t)) n = -n;
    return { n: n, s: t, lead: t.indexOf(m[0]) <= 1 || /^連[買賣漲跌]/.test(t) };
  };
  var isChild = function (tr) {
    return /(^|\s)(sub-row|detail|child)(\s|$)/.test(tr.className) || (tr.cells.length === 1 && tr.cells[0].colSpan > 1);
  };
  // 有「顯示更多」的表：排序時先把頁面自己的「顯示更多」按到底（全部列都進表格），排完只顯示頁面原本的前 N 列，
  // 下面換成共用的「顯示更多」接著往下開。這樣排的是全部資料，不是只有畫面上那幾列。
  var LIMS = {}, TPL = {};
  // 頁面按「顯示更多」時可能整張表重畫（換成新的 <table>），用 sortKey 找回同一張表
  var tableByKey = function (key) {
    var p = key.lastIndexOf(":"), id = key.slice(0, p), i = +key.slice(p + 1);
    var a = id ? document.getElementById(id) : document.body;
    return a ? a.querySelectorAll("table")[i] || null : null;
  };
  var isMoreBtn = function (b) { return !b.classList.contains("ts-more") && /^\s*顯示更多/.test(b.textContent); };
  var visible = function (el) { return el.isConnected && !el.hidden && !el.closest("[hidden]") && el.offsetParent !== null; };
  var after = function (a, b) { return !!(a.compareDocumentPosition(b) & 4); };
  var findMore = function (tb) {
    if (!tb.isConnected) return null;
    for (var el = tb.parentElement; el && el !== document.body; el = el.parentElement) {
      var bs = Array.prototype.filter.call(el.querySelectorAll("button"), isMoreBtn), ts = el.querySelectorAll("table");
      for (var i = 0; i < bs.length; i++) {
        if (!after(tb, bs[i])) continue;
        var ok = true;  // 表格和按鈕中間不能隔著另一張表
        for (var j = 0; j < ts.length; j++) if (ts[j] !== tb && !tb.contains(ts[j]) && after(tb, ts[j]) && after(ts[j], bs[i])) { ok = false; break; }
        if (ok) return bs[i];
      }
      if (el.tagName === "MAIN") break;
    }
    return null;
  };
  var groupCount = function (tb) {
    var n = 0, body = tb.tBodies[0];
    if (body) for (var i = 0; i < body.rows.length; i++) { var r = body.rows[i]; if (!isChild(r) && !/(^|\s)(sum|total)(\s|$)/.test(r.className) && r.style.display !== "none") n++; }
    return n;
  };
  var expanding = false;
  var expand = function (tb, key) {
    if (expanding) return tb;
    var b = findMore(tb);
    if (!b || !visible(b)) return tb;
    LIMS[key] = groupCount(tb);  // 頁面原本顯示幾列
    var w = b.parentElement && b.parentElement.classList.contains("more") && b.parentElement.tagName !== "BUTTON" ? b.parentElement : b;
    TPL[key] = w.cloneNode(true);
    expanding = true;
    try {
      for (var n = 0; n < 300 && b && visible(b); n++) {
        b.click();
        if (!tb.isConnected) tb = tableByKey(key) || tb;
        b = findMore(tb);
      }
    } finally { expanding = false; }
    return tb;
  };
  var cut = function (tb, key, groups) {
    var lim = LIMS[key];
    if (lim == null) return;
    var hid = 0;
    groups.forEach(function (g, i) {
      var h = i >= lim;
      if (h) hid++;
      g.forEach(function (r) { var d = h ? "none" : ""; if (r.style.display !== d) r.style.display = d; });
    });
    var m = tb._tsMore;
    if (!m || !m.wrap.isConnected) {
      var a = TPL[key];
      var wrap = a ? a.cloneNode(true) : document.createElement("button");
      if (!a) { wrap.className = "more"; wrap.type = "button"; }
      [wrap].concat(Array.prototype.slice.call(wrap.querySelectorAll("*"))).forEach(function (e) { e.removeAttribute("id"); e.hidden = false; });
      var btn = wrap.tagName === "BUTTON" ? wrap : wrap.querySelector("button") || wrap;
      btn.classList.add("ts-more");
      btn.type = "button";
      btn.addEventListener("click", function () { LIMS[key] += 200; applySort(tb, SORTS[key] || null); });
      var at = tb.closest(".tbl-wrap, .table-wrap, .ts-wrap") || tb;
      at.parentNode.insertBefore(wrap, at.nextSibling);
      m = tb._tsMore = { wrap: wrap, btn: btn };
    }
    if (m.wrap.hidden !== !hid) m.wrap.hidden = !hid;
    if (m.wrap.style.display !== (hid ? "" : "none")) m.wrap.style.display = hid ? "" : "none";
    var txt = "顯示更多（還有 " + hid + " 列）";
    if (hid && m.btn.textContent !== txt) m.btn.textContent = txt;  // 只在變了才寫，避免觸發 MutationObserver 無限迴圈
  };
  var applySort = function (tb, st) {
    var ths = sortHead(tb), body = tb.tBodies[0];
    if (!ths || !body) return;
    var key = sortKey(tb);
    for (var i = 0; i < ths.length; i++) {
      ths[i].removeAttribute("aria-sort");
      ths[i].classList.toggle("ts-on", st && i === st.col);
    }
    var rows = Array.prototype.slice.call(body.rows), seq = 0;
    rows.forEach(function (r) { if (r._tsi != null) seq = Math.max(seq, r._tsi + 1); });
    rows.forEach(function (r) { if (r._tsi == null) r._tsi = seq++; });
    // 依原順序分組：一般列 + 其後的明細列
    var orig = rows.slice().sort(function (a, b) { return a._tsi - b._tsi; }), head = [], groups = [], tail = [];
    orig.forEach(function (r) {
      if (/(^|\s)(sum|total)(\s|$)/.test(r.className)) (groups.length ? tail : head).push(r);
      else if (isChild(r) && groups.length) groups[groups.length - 1].push(r);
      else if (isChild(r)) head.push(r);
      else groups.push([r]);
    });
    if (st && st.col < ths.length && groups.length > 1) {
      ths[st.col].setAttribute("aria-sort", st.dir > 0 ? "ascending" : "descending");
      var vals = groups.map(function (g) { return cellVal(g[0].cells[st.col]); });
      var nums = vals.filter(function (v) { return v && v.n != null && v.lead; }).length, all = vals.filter(Boolean).length;
      var numeric = all && nums >= all * 0.6;
      var idx = groups.map(function (g, i) { return i; });
      idx.sort(function (a, b) {
        var x = vals[a], y = vals[b];
        if (numeric) { x = x && x.n != null ? x.n : null; y = y && y.n != null ? y.n : null; }
        else { x = x && (x.s != null ? x.s : String(x.n)); y = y && (y.s != null ? y.s : String(y.n)); }
        if (x == null || y == null) return x == null && y == null ? a - b : x == null ? 1 : -1;
        var c = numeric ? x - y || ((vals[a].s || "").localeCompare(vals[b].s || "", "zh-Hant", { numeric: true })) : x.localeCompare(y, "zh-Hant", { numeric: true });
        return c * st.dir || a - b;
      });
      groups = idx.map(function (i) { return groups[i]; });
    }
    cut(tb, key, groups);
    var want = [];
    head.concat.apply(head, groups).concat(tail).forEach(function (r) { want.push(r); });
    for (var k = 0; k < want.length; k++) if (want[k] !== body.rows[k]) break;
    if (k === want.length) return;
    want.forEach(function (r) { body.appendChild(r); });
  };
  var sortScan = function () {
    document.querySelectorAll("main table").forEach(function (tb) {
      var ths = sortHead(tb);
      if (!ths) return;
      for (var i = 0; i < ths.length; i++) {
        var th = ths[i];
        if (th.classList.contains("ts") || !th.textContent.trim()) continue;
        th.classList.add("ts");
        th.tabIndex = 0;
        if (!th.title) th.title = "點一下排序";
      }
      var st = SORTS[sortKey(tb)];
      if (st && ths[st.col] && ths[st.col].textContent.trim() === st.name) { tb = expand(tb, sortKey(tb)); applySort(tb, st); }
      else if (tb._ts || LIMS[sortKey(tb)] != null) { tb._ts = 0; applySort(tb, null); }
      tb._ts = st ? 1 : 0;
    });
  };
  var sortClick = function (e) {
    var th = e.target.closest && e.target.closest("th.ts");
    if (!th || (e.target !== th && e.target.closest("a,button,input,select,label"))) return;
    var tb = th.closest("table"), ths = sortHead(tb);
    if (!ths) return;
    var key = sortKey(tb), col = Array.prototype.indexOf.call(ths, th), st = SORTS[key];
    if (st && st.col === col) {
      // 第二下反向，第三下回原順序
      if (st.dir === st.first) st.dir = -st.dir; else { delete SORTS[key]; tb._ts = 0; applySort(tb, null); return; }
    } else {
      var body = tb.tBodies[0], rows = body ? Array.prototype.slice.call(body.rows).filter(function (r) { return !isChild(r); }) : [];
      var vals = rows.map(function (r) { return cellVal(r.cells[col]); }).filter(Boolean);
      var nums = vals.filter(function (v) { return v.n != null && v.lead; }).length;
      // 數字欄先大→小；名次欄與文字欄先小→大
      var first = vals.length && nums >= vals.length * 0.6 && !/^(#|No\.?|名次|排名)$/i.test(th.textContent.trim()) ? -1 : 1;
      st = SORTS[key] = { col: col, name: th.textContent.trim(), dir: first, first: first };
    }
    tb._ts = 1;
    tb = expand(tb, key);
    tb._ts = 1;
    applySort(tb, st);
  };

  // 表格比容器寬：包一層可橫向捲動的框，右緣加陰影，上方加「左右滑動」提示
  var scanTables = function () {
    document.querySelectorAll("main table").forEach(function (tb) {
      var w = tb.parentElement;
      if (!w || tb.offsetParent === null) return;
      if (!/auto|scroll/.test(getComputedStyle(w).overflowX)) {
        if (tb.scrollWidth <= w.clientWidth + 2) return;
        var d = document.createElement("div");
        d.className = "tx-auto";
        w.insertBefore(d, tb);
        d.appendChild(tb);
        w = d;
      }
      var over = w.scrollWidth > w.clientWidth + 2;
      var end = function () { w.classList.toggle("tx-end", w.scrollLeft + w.clientWidth >= w.scrollWidth - 2); };
      w.classList.toggle("tx-over", over);
      // 手機橫向捲動時，股票名稱那欄固定在左邊（第一欄是名次「#」就連第二欄一起固定）
      var th = tb.querySelector("tr > :first-child");
      var rankCol = th && /^#?$/.test(th.textContent.trim());
      var stick = over && th && !(th.rowSpan > 1);
      if (stick && rankCol) w.style.setProperty("--tx-l1", th.getBoundingClientRect().width + "px");
      if (stick && !w.style.getPropertyValue("--tx-bg")) {
        for (var a = w, bg = ""; a && a !== document.documentElement; a = a.parentElement) {
          bg = getComputedStyle(a).backgroundColor;
          if (bg && !/rgba\(.*,\s*0\)$|transparent/.test(bg)) break;
        }
        w.style.setProperty("--tx-bg", bg && !/transparent|, 0\)$/.test(bg) ? bg : "#0E1620");
      }
      w.classList.toggle("tx-stick", !!stick && !rankCol);
      w.classList.toggle("tx-stick2", !!stick && !!rankCol);
      end();
      var hint = w.previousElementSibling && w.previousElementSibling.classList.contains("tx-hint") ? w.previousElementSibling : null;
      if (over && !hint) {
        hint = document.createElement("div");
        hint.className = "tx-hint";
        hint.textContent = "左右滑動查看更多欄位";
        w.parentNode.insertBefore(hint, w);
      }
      if (hint) hint.classList.toggle("show", over && !w._moved);
      if (!w._tx) {
        w._tx = 1;
        w.addEventListener("scroll", function () {
          end();
          if (!w._moved && w.scrollLeft > 20) {
            w._moved = 1;
            var h = w.previousElementSibling;
            if (h && h.classList.contains("tx-hint")) h.classList.remove("show");
          }
        }, { passive: true });
      }
    });
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", onReady); else onReady();
})();
