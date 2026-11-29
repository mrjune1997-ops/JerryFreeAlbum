@echo off
chcp 65001 >nul
setlocal

REM ===================================================================
REM  一键打 debug 包
REM
REM  为什么要有这个脚本：
REM  AGP 8.x 拒绝非 ASCII 工程路径（本工程在 G:\画册\andriod），
REM  直接在本目录跑 gradlew 会在配置阶段就失败。所以这里做三件事：
REM    1. 把源码同步到英文路径 G:\jfa-build
REM    2. 用临时工具链（JDK17 + Gradle 8.9 + SDK）编译
REM    3. 把产物拷回 dist\
REM
REM  工具链在 G:\jfa-tc，约 2.5GB，不需要时整个删掉即可，
REM  系统环境变量一个都没改。
REM ===================================================================

set "TC=G:\jfa-tc"
set "BUILD=G:\jfa-build"
set "SRC=%~dp0"
if "%SRC:~-1%"=="\" set "SRC=%SRC:~0,-1%"

if not exist "%TC%\jdk-17.0.2\bin\java.exe" (
    echo [错误] 找不到工具链 %TC%
    echo        需要 JDK17 + Gradle 8.9 + Android SDK。
    echo        参见 .workbuddy\memory\2026-11-19.md 的「工具链」一节。
    pause
    exit /b 1
)

set "JAVA_HOME=%TC%\jdk-17.0.2"
set "ANDROID_HOME=%TC%\sdk"
set "ANDROID_SDK_ROOT=%TC%\sdk"
set "GRADLE_USER_HOME=%TC%\gradle-home"
set "PATH=%JAVA_HOME%\bin;%PATH%"

echo [1/4] 同步源码到 %BUILD%
if not exist "%BUILD%" mkdir "%BUILD%"
robocopy "%SRC%\app\src" "%BUILD%\app\src" /MIR /NFL /NDL /NJH /NJS /NP >nul
copy /Y "%SRC%\app\build.gradle.kts" "%BUILD%\app\build.gradle.kts" >nul
if exist "%SRC%\app\proguard-rules.pro" copy /Y "%SRC%\app\proguard-rules.pro" "%BUILD%\app\proguard-rules.pro" >nul
copy /Y "%SRC%\build.gradle.kts" "%BUILD%\build.gradle.kts" >nul
copy /Y "%SRC%\settings.gradle.kts" "%BUILD%\settings.gradle.kts" >nul
copy /Y "%SRC%\gradle.properties" "%BUILD%\gradle.properties" >nul
REM SDK 路径写死成英文路径，不能用中文路径下的 local.properties。
REM 用正斜杠：properties 文件里反斜杠是转义符，写 G:\jfa-tc\sdk 会被
REM 当成 \j \s 之类的转义序列；正斜杠在 Windows 上 Gradle 照样认。
echo sdk.dir=G:/jfa-tc/sdk> "%BUILD%\local.properties"

echo [2/4] 编译
pushd "%BUILD%"
call "%TC%\gradle-8.9\bin\gradle.bat" assembleDebug --console=plain
set "RC=%ERRORLEVEL%"
popd

if not "%RC%"=="0" (
    echo.
    echo [失败] 编译未通过，请查看上面的报错。
    pause
    exit /b %RC%
)

echo [3/4] 拷贝产物
if not exist "%SRC%\dist" mkdir "%SRC%\dist"
copy /Y "%BUILD%\app\build\outputs\apk\debug\app-debug.apk" "%SRC%\dist\JerryFreeAlbum-debug.apk" >nul

echo [4/4] 完成
echo.
echo    APK: %SRC%\dist\JerryFreeAlbum-debug.apk
echo.
echo 装到手机：
echo   方式一：USB 连电脑，打开「开发者选项 - USB 调试」，然后
echo           %TC%\sdk\platform-tools\adb.exe install -r "%SRC%\dist\JerryFreeAlbum-debug.apk"
echo   方式二：把这个 apk 文件发到手机（微信/QQ/数据线都行），在手机上点开安装。
echo           手机会提示「未知来源应用」，允许一次即可。
echo.
pause
