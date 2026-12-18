@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ==== IoT 数据分析端（4 号：可视化 GUI） ====
if exist "sensor.sqlite3" (
    python -m analysis_gui --db sensor.sqlite3
) else (
    python -m analysis_gui
)
if errorlevel 1 pause
