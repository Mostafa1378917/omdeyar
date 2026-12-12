@echo off
setlocal
cd /d "%~dp0"
echo Starting Hesab.Dar read-only mobile service...
echo.
echo This service is intended for a trusted local Wi-Fi network only.
echo Do NOT expose port 8765 to the public internet.
echo.
python -m uvicorn mobile_api:app --host 0.0.0.0 --port 8765
pause
