@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>&1 && (
  py -3 "%~dp0歸檔報告.py"
) || (
  python "%~dp0歸檔報告.py"
)
echo.
pause
