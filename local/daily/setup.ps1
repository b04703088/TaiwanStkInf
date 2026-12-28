# 潮汐本機資料：一鍵安裝／更新（分點＋逐筆＋回測資料，一份設定、一個每日排程）
# 用法（PowerShell）：
#   iwr https://raw.githubusercontent.com/b04703088/TaiwanStkInf/main/local/daily/setup.ps1 -OutFile $env:TEMP\tide_setup.ps1
#   powershell -ExecutionPolicy Bypass -File $env:TEMP\tide_setup.ps1
# 重跑＝更新程式（不會動你的設定、資料、策略）。
param([string]$Hour = "19:00", [switch]$NoRun)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo = "b04703088/TaiwanStkInf"
# 還沒合併進 main 的工具先從開發分支拿
$Tools = [ordered]@{
  "daily"    = "claude/project-thread-kuvqbb"
  "broker"   = "claude/project-thread-kuvqbb"
  "tick"     = "claude/project-thread-60icvs"
  "backtest" = "claude/project-thread-g0pcdg"
  "intraday" = "main"
}
$Desk = [Environment]::GetFolderPath("Desktop")
$Hub = Join-Path $Desk "tide"
$Folders = @{ daily = $Hub; broker = (Join-Path $Desk "broker"); tick = (Join-Path $Desk "tick"); backtest = (Join-Path $Desk "backtest"); intraday = (Join-Path $Desk "intraday") }

function Say($m) { Write-Host $m -ForegroundColor Cyan }

# ---- 1. Python（PATH、py 啟動器、常見安裝位置都找；真的沒有就用 winget 裝）
function Test-Py($exe, $pre = @()) {
  try {
    $out = & $exe @pre -c "import sys; print(sys.executable) if sys.version_info >= (3, 9) else None" 2>$null
    if ($LASTEXITCODE -eq 0 -and $out -and (Test-Path ($out | Select-Object -Last 1))) { return ($out | Select-Object -Last 1).Trim() }
  } catch {}
  return $null
}
function Find-Py {
  foreach ($c in @(Get-Command python, python3 -All -ErrorAction SilentlyContinue)) {
    $r = Test-Py $c.Source; if ($r) { return $r }
  }
  if (Get-Command py -ErrorAction SilentlyContinue) { $r = Test-Py "py" @("-3"); if ($r) { return $r } }
  $globs = @("$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe",
             "${env:ProgramFiles(x86)}\Python3*\python.exe", "C:\Python3*\python.exe",
             "$env:USERPROFILE\anaconda3\python.exe", "$env:USERPROFILE\miniconda3\python.exe",
             "$env:LOCALAPPDATA\anaconda3\python.exe", "C:\ProgramData\anaconda3\python.exe")
  foreach ($g in $globs) {
    foreach ($f in @(Get-ChildItem $g -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)) {
      $r = Test-Py $f.FullName; if ($r) { return $r }
    }
  }
  return $null
}
$py = Find-Py
if (-not $py) {
  if (Get-Command winget -ErrorAction SilentlyContinue) {
    Say "電腦上找不到 Python，用 winget 自動安裝 Python 3.12（約 1～3 分鐘）..."
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
    $py = Find-Py
  }
}
if (-not $py) {
  Write-Host "還是找不到 Python。請到 https://www.python.org/downloads/ 下載安裝（勾 Add python.exe to PATH），裝好後重開 PowerShell 再跑一次。" -ForegroundColor Red
  exit 1
}
$pyw = Join-Path (Split-Path $py) "pythonw.exe"
if (-not (Test-Path $pyw)) { $pyw = $py }
Say "Python：$py"

# ---- 2. 下載程式
function Get-Listing($path, $ref) {
  $u = "https://api.github.com/repos/$Repo/contents/$([uri]::EscapeDataString($path).Replace('%2F','/'))?ref=$ref"
  try { return Invoke-RestMethod $u -Headers @{ "User-Agent" = "tide-setup" } } catch { return $null }
}
function Get-Files($path, $ref) {
  $items = Get-Listing $path $ref
  if (-not $items) { return @() }
  $out = @()
  foreach ($it in $items) {
    if ($it.type -eq "dir") { $out += Get-Files $it.path $ref }
    elseif ($it.type -eq "file") { $out += $it }
  }
  return $out
}
foreach ($name in $Tools.Keys) {
  $dest = $Folders[$name]
  $files = $null; $used = $null
  foreach ($ref in @("main", $Tools[$name])) {
    $files = Get-Files "local/$name" $ref
    if ($files.Count -gt 0) { $used = $ref; break }
  }
  if (-not $used) { Write-Host "下載 $name 失敗（GitHub 連不到？），先跳過" -ForegroundColor Yellow; continue }
  $n = 0
  foreach ($f in $files) {
    $rel = $f.path.Substring(("local/$name/").Length)
    $target = Join-Path $dest ($rel -replace "/", "\")
    # 你的策略檔不覆蓋
    if ($rel -like "strategies/*" -and (Test-Path $target)) { continue }
    # 分點排行在你電腦上大改過（自選股、分點查詢、ETF 換股、快取），已經有的就不覆蓋
    if ($name -eq "broker" -and $rel -in @("broker_app.py", "launch.pyw", "etf_mirror.py", "viewer.py", "分點排行.bat") -and (Test-Path $target)) { continue }
    New-Item -ItemType Directory -Force (Split-Path $target) | Out-Null
    Invoke-WebRequest $f.download_url -OutFile $target -UseBasicParsing
    $n++
  }
  Say "$name：$n 個檔 → $dest（$used）"
}

# ---- 3. 套件
Say "安裝 Python 套件（第一次約 1～2 分鐘）..."
& $py -m pip install -q --disable-pip-version-check pandas pyarrow requests "streamlit>=1.49" plotly
if ($LASTEXITCODE -ne 0) { Write-Host "套件安裝失敗" -ForegroundColor Red; exit 1 }

# ---- 4. 設定（只問一次 token）
$settings = Join-Path $Hub "settings.json"
if (-not (Test-Path $settings)) {
  $token = ""
  foreach ($c in @("$($Folders.broker)\config.json", "$($Folders.tick)\config.json")) {
    if (-not $token -and (Test-Path $c)) {
      try { $token = (Get-Content $c -Raw -Encoding UTF8 | ConvertFrom-Json).finmind_token } catch {}
    }
  }
  if ($token) { Say "沿用舊設定裡的 FinMind token" }
  else { $token = (Read-Host "貼上 FinMind token（FinMind 網站 → 會員中心 → API token）").Trim() }
  $obj = [ordered]@{
    finmind_token = $token
    start = "2023-01-01"
    tick_start = "2023-01-01"
    sponsor_recent_days = 14
    jobs = [ordered]@{ broker = $true; tick = $true; backtest_sync = $true; check = $true }
    folders = [ordered]@{ broker = $Folders.broker; tick = $Folders.tick; backtest = $Folders.backtest }
  }
  [IO.File]::WriteAllText($settings, ($obj | ConvertTo-Json -Depth 4), (New-Object Text.UTF8Encoding $false))
  Say "設定存在 $settings（之後要改起始日、關掉某一項都改這個檔）"
}

# CB 送件資料：證期局擋 GitHub 主機，改由這台電腦抓、傳到 repo，需要一把只能寫 TaiwanStkInf 的 GitHub token
# 「設定GitHub token.bat」隨時可以貼／換 token（已經有就不覆蓋）
$tokPs = Join-Path $Hub "set_github_token.ps1"
if (-not (Test-Path $tokPs)) {
  $ps = @'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$settings = Join-Path $PSScriptRoot "settings.json"
$cfg = Get-Content $settings -Raw -Encoding UTF8 | ConvertFrom-Json
$gt = (Read-Host "貼上 GitHub token（github_pat_ 開頭）").Trim()
if (-not $gt) { Write-Host "沒有貼東西，沒改。"; exit 0 }
$cfg | Add-Member -NotePropertyName github_token -NotePropertyValue $gt -Force
[IO.File]::WriteAllText($settings, ($cfg | ConvertTo-Json -Depth 4), (New-Object Text.UTF8Encoding $false))
Write-Host "已存進 $settings" -ForegroundColor Green
'@
  [IO.File]::WriteAllText($tokPs, $ps, (New-Object Text.UTF8Encoding $true))
}
$tokBat = Join-Path $Hub "設定GitHub token.bat"
if (-not (Test-Path $tokBat)) {
  $b = "@echo off`r`nchcp 65001 >nul`r`npowershell -ExecutionPolicy Bypass -File `"%~dp0set_github_token.ps1`"`r`npause`r`n"
  [IO.File]::WriteAllText($tokBat, $b, (New-Object Text.UTF8Encoding $false))
}
$cfg = Get-Content $settings -Raw -Encoding UTF8 | ConvertFrom-Json
if (-not $cfg.github_token) {
  Write-Host "CB 送件資料還沒有 GitHub token：照 README「CB 送件資料」建一把，雙擊 $tokBat 貼上。" -ForegroundColor Yellow
}

# 手動用的小按鈕
$bat = "@echo off`r`nchcp 65001 >nul`r`ncd /d `"%~dp0`"`r`n`"$py`" -u run_all.py`r`npause`r`n"
[IO.File]::WriteAllText((Join-Path $Hub "立即更新.bat"), $bat, (New-Object Text.UTF8Encoding $false))
$bat3 = "@echo off`r`nchcp 65001 >nul`r`ncd /d `"%~dp0`"`r`n`"$py`" -u check_data.py --all`r`nstart `"`" check`r`npause`r`n"
[IO.File]::WriteAllText((Join-Path $Hub "完整比對.bat"), $bat3, (New-Object Text.UTF8Encoding $false))
$bat2 = "@echo off`r`ncd /d `"%~dp0logs`"`r`nfor /f %%f in ('dir /b /o-n *.log') do (start notepad %%f & exit /b)`r`n"
[IO.File]::WriteAllText((Join-Path $Hub "看紀錄.bat"), $bat2, (New-Object Text.UTF8Encoding $false))

# 盤中偵測：桌面捷徑（App 視窗、沒有黑色命令列視窗；token 自動讀上面的 settings.json）
if (Test-Path (Join-Path $Folders.intraday "monitor.py")) {
  $lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $Desk "盤中偵測.lnk"))
  $lnk.TargetPath = $pyw
  $lnk.Arguments = "`"$($Folders.intraday)\monitor.py`""
  $lnk.WorkingDirectory = $Folders.intraday
  $lnk.Description = "Leo's Desk 盤中偵測"
  $lnk.Save()
  Say "桌面已建立「盤中偵測」捷徑：雙擊開 App 視窗，9:00 前開會自動等開盤，收盤自動停"
  # ETF 估申贖組數：每個交易日晚上抓證交所已發行單位數，跟盤中估計比對（logs\etf_flow_check.csv）
  $act2 = New-ScheduledTaskAction -Execute $pyw -Argument "`"$($Folders.intraday)\monitor.py`" --calibrate" -WorkingDirectory $Folders.intraday
  $trg2 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At "19:30"
  $set2 = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
  Register-ScheduledTask -TaskName "盤中偵測申贖校正" -Action $act2 -Trigger $trg2 -Settings $set2 -Force | Out-Null
  Say "已建立 Windows 排程「盤中偵測申贖校正」：平日 19:30 比對 ETF 估申贖組數和實際值"
}

# ---- 5. 每日排程
$taskName = "潮汐每日資料"
$action = New-ScheduledTaskAction -Execute $pyw -Argument "-u `"$Hub\run_all.py`"" -WorkingDirectory $Hub
$trigger = New-ScheduledTaskTrigger -Daily -At $Hour
$set = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $set -Force | Out-Null
Say "已建立 Windows 排程「$taskName」：每天 $Hour 自動跑（電腦當時關機的話，開機後補跑）"

if (-not $NoRun) {
  Start-ScheduledTask -TaskName $taskName
  Say "已在背景開始第一次下載（回補要一段時間，可以照常用電腦）。進度：雙擊 $Hub\看紀錄.bat"
}
Write-Host "完成。" -ForegroundColor Green
