@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ================================================
echo   Jerry Free Album - FX Service
echo   汇率牌价抓取服务
echo ================================================
echo.
echo   监听地址: http://127.0.0.1:8710
echo   接口文档: http://127.0.0.1:8710/docs
echo   调试页面: http://127.0.0.1:8710/
echo.
echo   按 Ctrl+C 停止服务
echo ================================================
echo.
python -m uvicorn server.fx_api:app --host 127.0.0.1 --port 8710
pause
