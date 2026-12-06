@echo off
cd /d "%~dp0.."
python scripts\werkzeug.py beobachten %*
if errorlevel 1 pause
