@echo off
cd /d "%~dp0"
python dm32_cps.py
if errorlevel 1 pause
