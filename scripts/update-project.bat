@echo off
cd /d "%~dp0.."
python scripts\werkzeug.py update %*
if errorlevel 1 pause
