@echo off
cd /d "%~dp0.."
python scripts\werkzeug.py sync %*
if errorlevel 1 pause
