@echo off
cd /d "%~dp0.."
python scripts\werkzeug.py start %*
if errorlevel 1 pause
