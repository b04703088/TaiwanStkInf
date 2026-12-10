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
}
$Desk = [Environment]::GetFolderPath("Desktop")
$Hub = Join-Path $Desk "tide"
$Folders = @{ daily = $Hub; broker = (Join-Path $Desk "broker"); tick = (Join-Path $Desk "tick"); backtest = (Join-Path $Desk "backtest") }

function Say($m) { Write-Host $m -ForegroundColor Cyan }

# ---- 1. Python
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py -or $py -like "*WindowsApps*") {
  Write-Host "找不到 Python。請到 https://www.python.org/downloads/ 安裝（勾 Add python.exe to PATH），再重跑這個安裝。" -ForegroundColor Red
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
    New-Item -ItemType Directory -Force (Split-Path $target) | Out-Null
    Invoke-WebRequest $f.download_url -OutFile $target -UseBasicParsing
    $n++
  }
  Say "$name：$n 個檔 → $dest（$used）"
}

# ---- 3. 套件
Say "安裝 Python 套件（第一次約 1～2 分鐘）..."
& $py -m pip install -q --disable-pip-version-check pandas pyarrow requests streamlit plotly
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
    jobs = [ordered]@{ broker = $true; tick = $true; backtest_sync = $true }
    folders = [ordered]@{ broker = $Folders.broker; tick = $Folders.tick; backtest = $Folders.backtest }
  }
  [IO.File]::WriteAllText($settings, ($obj | ConvertTo-Json -Depth 4), (New-Object Text.UTF8Encoding $false))
  Say "設定存在 $settings（之後要改起始日、關掉某一項都改這個檔）"
}

# 手動用的小按鈕
$bat = "@echo off`r`nchcp 65001 >nul`r`ncd /d `"%~dp0`"`r`n`"$py`" -u run_all.py`r`npause`r`n"
[IO.File]::WriteAllText((Join-Path $Hub "立即更新.bat"), $bat, (New-Object Text.UTF8Encoding $false))
$bat2 = "@echo off`r`ncd /d `"%~dp0logs`"`r`nfor /f %%f in ('dir /b /o-n *.log') do (start notepad %%f & exit /b)`r`n"
[IO.File]::WriteAllText((Join-Path $Hub "看紀錄.bat"), $bat2, (New-Object Text.UTF8Encoding $false))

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
