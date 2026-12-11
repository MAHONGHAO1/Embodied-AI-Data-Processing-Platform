@echo off
chcp 65001 >nul
title RoboData Studio 本地数据质检工作台
echo ====================================================================
echo   RoboData Studio 具身数据本地质检工作台（免敲命令一键启动器）
echo   提示：首次在全新电脑双击时会自动联网配置一次环境并在桌面放图标；
echo         配置好一次后，拔掉网线也能随时双击桌面图标离线打开！
echo ====================================================================

where robodata >nul 2>nul
if %errorlevel% equ 0 (
    robodata desktop-shortcut --quiet >nul 2>nul
    robodata open
    goto :end
)

if exist "%USERPROFILE%\.local\bin\robodata.exe" (
    "%USERPROFILE%\.local\bin\robodata.exe" desktop-shortcut --quiet >nul 2>nul
    "%USERPROFILE%\.local\bin\robodata.exe" open
    goto :end
)

echo [1/2] 未检测到已安装的 RoboData，正在自动准备独立运行工具链...
where uv >nul 2>nul
if %errorlevel% neq 0 (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

echo [2/2] 正在独立隔离安装 RoboData 工作台（绝不改动本机原有软件环境）...
uv tool install --upgrade "robodata-workbench[all]"
if %errorlevel% neq 0 (
    echo.
    echo 自动安装失败，请检查网络连接后重试，或截图发给技术负责人。
    pause
    exit /b 1
)

set "PATH=%USERPROFILE%\.local\bin;%PATH%"
robodata desktop-shortcut
echo.
echo 桌面快捷图标已生成！正在为你打开网页工作台...
robodata open

:end
if errorlevel 1 (
    echo.
    echo 工作台已退出或启动遇到异常，按任意键关闭窗口。
    pause
)
