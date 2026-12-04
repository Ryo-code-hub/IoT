@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

set "SCRIPT_DIR=%~dp0"
set "CONF_FILE=%SCRIPT_DIR%mosquitto.conf"
set "MOSQUITTO_EXE="

if exist "%SCRIPT_DIR%..\..\LoT_Env\mosquitto\mosquitto.exe" (
    set "MOSQUITTO_EXE=%SCRIPT_DIR%..\..\LoT_Env\mosquitto\mosquitto.exe"
) else if exist "C:\Program Files\mosquitto\mosquitto.exe" (
    set "MOSQUITTO_EXE=C:\Program Files\mosquitto\mosquitto.exe"
) else if exist "C:\Program Files (x86)\mosquitto\mosquitto.exe" (
    set "MOSQUITTO_EXE=C:\Program Files (x86)\mosquitto\mosquitto.exe"
) else (
    for /f "delims=" %%P in ('where mosquitto 2^>nul') do (
        if not defined MOSQUITTO_EXE set "MOSQUITTO_EXE=%%P"
    )
)

if not defined MOSQUITTO_EXE (
    echo [ERROR] 未找到 mosquitto.exe。
    echo 请从 https://mosquitto.org/ 下载安装，或将便携版解压至仓库同级目录 LoT_Env\mosquitto\ 下。
    pause
    exit /b 1
)

echo ==================================================
echo   IoT MQTT Broker (Mosquitto)
echo ==================================================
echo 可执行文件: "%MOSQUITTO_EXE%"
echo 配置文件:   "%CONF_FILE%"
echo 监听端口:   1883 (0.0.0.0)
echo.
echo 本机 IPv4 地址（供局域网内其他主机连接使用）:
ipconfig | findstr /i "IPv4"
echo.
echo 按 Ctrl+C 可停止 Broker 服务...
echo ==================================================

"%MOSQUITTO_EXE%" -c "%CONF_FILE%" -v
if errorlevel 1 (
    echo.
    echo [ERROR] Mosquitto 启动失败或异常退出，错误码: %errorlevel%
    pause
)
