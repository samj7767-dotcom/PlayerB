@echo off
title Player G — Audiophile Edition
cd /d "%~dp0"
set PYTHON=C:\Users\samjo\AppData\Local\Programs\Python\Python312\python.exe
echo Installing dependencies...
"%PYTHON%" -m pip install -r requirements.txt -q
echo Launching Player G...
"%PYTHON%" main.py
pause
