@echo off
cd /d "%~dp0.."
python scripts\werkzeug.py tests %*
if errorlevel 1 pause
