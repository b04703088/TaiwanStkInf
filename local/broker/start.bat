@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python -m pip install -q --disable-pip-version-check pandas pyarrow requests
python fetch_broker.py %*
pause
