@echo off
title BTC & XAUUSD Buy Entry Signal Dashboard
cd /d "%~dp0"
echo Starting BTC & XAUUSD Buy Entry Signal Dashboard on http://127.0.0.1:8765 ...
start "" http://127.0.0.1:8765
python server.py
pause
