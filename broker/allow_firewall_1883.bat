@echo off
chcp 65001 >nul
setlocal

net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [提示] 权限不足，无法修改 Windows 防火墙规则。
    echo 请右键点击本脚本（allow_firewall_1883.bat），选择【以管理员身份运行】。
    pause
    exit /b 1
)

set "RULE_NAME=IoT MQTT Broker TCP 1883"
netsh advfirewall firewall delete rule name="%RULE_NAME%" >nul 2>&1
netsh advfirewall firewall add rule name="%RULE_NAME%" dir=in action=allow protocol=TCP localport=1883
set "ADD_RC=%errorlevel%"

if %ADD_RC% equ 0 (
    echo [SUCCESS] 已成功添加防火墙入站放行规则: %RULE_NAME% ^(TCP 1883^)
) else (
    echo [ERROR] 添加防火墙规则失败，错误码: %ADD_RC%
)
pause
