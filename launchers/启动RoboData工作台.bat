@echo off
setlocal EnableExtensions
chcp 65001 >nul
set "ROBODATA_RUNNING_LAUNCHER=%~f0"
title RoboData Studio 本地数据质检工作台
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"

if /I "%~1"=="--upgrade" goto :ensure_uv

where robodata >nul 2>nul
if %errorlevel% neq 0 goto :ensure_uv
call robodata open --app --detach --notify-error %*
goto :end

:ensure_uv
echo ====================================================================
echo   RoboData Studio 具身数据本地质检工作台（免敲命令一键启动器）
echo   提示：首次在全新电脑双击时会自动配置一次环境并在桌面生成快捷图标；
echo         配置好一次后，断网也能随时双击无黑框秒开（传 --upgrade 可更新版本）。
echo ====================================================================
echo [1/2] 未检测到已安装的 RoboData，正在准备独立运行工具链...
where uv >nul 2>nul
if %errorlevel% equ 0 goto :install_or_upgrade

where python >nul 2>nul
if %errorlevel% neq 0 goto :try_ps_uv
python --version >nul 2>nul
if %errorlevel% neq 0 goto :try_ps_uv
python -m pip install --user -q -i https://pypi.tuna.tsinghua.edu.cn/simple uv >nul 2>nul
for /f "delims=" %%P in ('python -c "import sysconfig; print(sysconfig.get_path('scripts', 'nt_user'))" 2^>nul') do set "PATH=%%P;%PATH%"

:try_ps_uv
where uv >nul 2>nul
if %errorlevel% neq 0 (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; irm https://astral.sh/uv/install.ps1 | iex"
)

where uv >nul 2>nul
if %errorlevel% neq 0 (
    echo.
    echo [错误] 未能下载 uv 工具链（可能是当前网络无法访问海外源且本机未装 Python）。
    echo 建议先安装 Python 3.12 或连接可用网络后重试。
    pause
    exit /b 1
)

:install_or_upgrade
echo [2/2] 正在独立隔离安装/更新 RoboData 工作台（绝不改动本机原有软件环境）...
uv tool install --python 3.12 --upgrade "robodata-workbench[all]"
if %errorlevel% neq 0 (
    echo 直连官方源较慢或超时，正在自动切换国内清华镜像源重试...
    set "UV_PYTHON_INSTALL_MIRROR=https://ghfast.top/https://github.com/astral-sh/python-build-standalone/releases/download"
    uv tool install --python 3.12 --upgrade --default-index https://pypi.tuna.tsinghua.edu.cn/simple "robodata-workbench[all]"
)
if %errorlevel% neq 0 (
    echo.
    echo 自动安装失败，请检查网络连接后重试，或截图发给技术负责人。
    pause
    exit /b 1
)

call robodata desktop-shortcut --quiet >nul 2>nul
echo.
echo 安装完成！桌面无黑框快捷图标已就绪，正在为你打开独立软件窗口...
if /I not "%~1"=="--upgrade" goto :run_with_all_args
set "_UPG_ARGS="
:collect_upg_args
shift
if "%~1"=="" goto :run_upg_args
set "_UPG_ARGS=%_UPG_ARGS% "%~1""
goto :collect_upg_args
:run_upg_args
call robodata open --app --detach --notify-error %_UPG_ARGS%
goto :end
:run_with_all_args
call robodata open --app --detach --notify-error %*

:end
if errorlevel 1 (
    echo.
    echo 工作台已退出或启动遇到异常，按任意键关闭窗口。
    pause
)
