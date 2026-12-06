@echo off
rem Runs the bot and restarts it if it stops. Output goes to logs\bot.log.
rem On every (re)start yt-dlp is updated, because platforms change often.
title kochirish_bot
cd /d "%~dp0\..\.."
if not exist logs mkdir logs
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

:loop
echo [%date% %time%] updating yt-dlp >> logs\bot.log
python -m pip install -q -U "yt-dlp[default,curl-cffi,deno]" >> logs\bot.log 2>&1
echo [%date% %time%] starting bot >> logs\bot.log
python -m bot.main >> logs\bot.log 2>&1
if %errorlevel%==3 (
    echo [%date% %time%] already running elsewhere on this PC, this window stops >> logs\bot.log
    exit /b 0
)
echo [%date% %time%] bot stopped with code %errorlevel%, restarting in 15 seconds >> logs\bot.log
timeout /t 15 /nobreak > nul
goto loop
