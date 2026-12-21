@echo off
chcp 65001 >nul
setlocal

set "SCRIPT_DIR=%~dp0"
set "REPO_DIR=%SCRIPT_DIR%.."
set "PY_EXE="

if exist "%REPO_DIR%\..\LoT_Env\venv\Scripts\python.exe" (
    set "PY_EXE=%REPO_DIR%\..\LoT_Env\venv\Scripts\python.exe"
) else (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        if not defined PY_EXE set "PY_EXE=%%P"
    )
)

if not defined PY_EXE (
    echo [ERROR] 未找到 Python 解释器。请先安装 Python 3 并运行 pip install -r requirements.txt。
    pause
    exit /b 1
)

pushd "%REPO_DIR%"
"%PY_EXE%" -m subscriber.app
set "APP_RC=%errorlevel%"
popd

if %APP_RC% neq 0 (
    echo [ERROR] 订阅端退出，错误码: %APP_RC%
    pause
)
exit /b %APP_RC%
