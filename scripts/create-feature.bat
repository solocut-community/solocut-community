@echo off
cd /d "%~dp0.."
python scripts\werkzeug.py feature %*
if errorlevel 1 pause
