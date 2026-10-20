@echo off
chcp 65001 >nul
title WorkBuddy 每日签到 - 任务设置

echo.
echo ============================================
echo   WorkBuddy 每日自动签到 - 任务设置
echo ============================================
echo.

echo 正在创建每日 09:00 自动签到任务...
echo.

schtasks /Create /F /SC DAILY /ST 09:00 /TN "WorkBuddyDailyCheckin" /TR "\"C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe\" \"F:\herman\workbuddy\workbuddy-automation\scripts\checkin-and-travel.py\"" /RL LIMITED /LOGON INTERACTIVE

echo.
if %ERRORLEVEL%==0 (
    echo ============================================
    echo   OK - 任务创建成功！
    echo ============================================
    echo.
    echo  任务名称: WorkBuddyDailyCheckin
    echo  执行时间: 每天 09:00
    echo  脚本: checkin-and-travel.py
    echo.
    echo  注意: 9:00 时 WorkBuddy 桌面端必须正在运行
    echo.
) else (
    echo ============================================
    echo   FAILED - 任务创建失败
    echo ============================================
    echo.
    echo  请右键此文件 -> 以管理员身份运行
    echo.
)

echo 当前任务状态:
schtasks /Query /TN "WorkBuddyDailyCheckin" /V /FO LIST 2>nul | findstr /C:"TaskName" /C:"Schedule" /C:"Task To Run" /C:"Status" /C:"Next Run"

echo.
pause
