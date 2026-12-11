@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul || (echo 找不到 Python，請先安裝 https://www.python.org/downloads/ 並勾 Add python.exe to PATH & pause & exit /b)
python -c "import streamlit, plotly, pyarrow, pandas" 2>nul || (
  echo 第一次使用，安裝需要的套件（約 1～2 分鐘）...
  python -m pip install -r requirements.txt || (echo 套件安裝失敗 & pause & exit /b)
)
if not exist cache\prices.parquet (
  echo 第一次使用，下載歷史資料（約 1～5 分鐘）...
  python sync.py
)
echo 開啟回測介面 http://localhost:8501 （關掉這個視窗就會停止）
start "" http://localhost:8501
python -m streamlit run app.py
pause
