@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python -c "import streamlit, plotly" 2>nul || python -m pip install -q streamlit plotly pyarrow pandas
start "" http://localhost:8502
python -m streamlit run broker_app.py --server.port 8502 --server.headless true --browser.gatherUsageStats false
pause
