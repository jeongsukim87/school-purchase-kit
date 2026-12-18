@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  start "" ".venv\Scripts\pythonw.exe" -X utf8 order_widget.py
) else (
  echo .venv 폴더가 없습니다. 안내\02_설치와_연결_순서.md 의 1단계를 먼저 하세요. 잘못하신 게 아닙니다.
  pause
)
