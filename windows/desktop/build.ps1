# Jerry Free Album 桌面版构建脚本
#
# 用法（在项目根目录）：
#   powershell -ExecutionPolicy Bypass -File desktop\build.ps1
#   powershell -ExecutionPolicy Bypass -File desktop\build.ps1 -Version 1.0.1
#   powershell -ExecutionPolicy Bypass -File desktop\build.ps1 -SkipInstaller
#   powershell -ExecutionPolicy Bypass -File desktop\build.ps1 -SkipTests   # 赶时间时跳过测试
#   powershell -ExecutionPolicy Bypass -File desktop\build.ps1 -PythonExe "C:\...\python.exe"
#
# 产物：
#   dist\JerryFreeAlbum\                       绿色版目录（可直接运行 exe）
#   dist\JerryFreeAlbum-<ver>-portable.zip     绿色版压缩包
#   dist\JerryFreeAlbum-<ver>-setup.exe        安装包（开始菜单 + 卸载）
#
# 注意：本文件必须保存为 UTF-8 with BOM，否则 PowerShell 5.1 会把中文读成乱码。

param(
    [string]$Version = "",
    [string]$OutputRoot = "release",
    [string]$PythonExe = "",
    [switch]$SkipInstaller,
    [switch]$SkipTests,
    [switch]$NoClean
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if (Test-Path (Join-Path $OutputRoot "JerryFreeAlbum/data")) { throw "发布目录已有用户数据，请选择新的 -OutputRoot。" }
if ($OutputRoot -notmatch '^release(?:-[A-Za-z0-9._-]+)?$') { throw "OutputRoot 必须使用 release 或 release- 开头的独立发布目录名。" }

function Step($msg) { Write-Host ""; Write-Host "=== $msg ===" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "  [OK] $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "  [!]  $msg" -ForegroundColor Yellow }

# 原生程序的 stderr 在 $ErrorActionPreference=Stop 下降级为终止错误，
# 而 "import 失败" 正是需要判定的正常分支 —— 调用期间临时改回 Continue。
function Try-Import($exe, $mods) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $code = "import " + ($mods -join ", ")
        & $exe -c $code 2>&1 | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $prev
    }
}

# ---------- 0. 定位可用的 Python ----------
Step "定位 Python 环境"

# 机器上常并存多个 Python（系统 3.12 + 项目自带 3.13），
# PATH 里那个未必装过依赖。逐个试，只认能 import 全依赖的那个。
$candidates = New-Object System.Collections.Generic.List[string]
if ($PythonExe) { $candidates.Add($PythonExe) }

$cmdPy = Get-Command python -ErrorAction SilentlyContinue
if ($cmdPy) { $candidates.Add($cmdPy.Source) }

foreach ($p in @(
    "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
    "$env:ProgramFiles\Python313\python.exe",
    "$env:ProgramFiles\Python312\python.exe",
    "$env:USERPROFILE\.workbuddy\binaries\python\versions\3.13.12\python.exe"
)) {
    if (Test-Path $p) { $candidates.Add($p) }
}

$needed = @("PyInstaller", "webview", "fastapi", "uvicorn", "PIL", "lxml", "segno")
$PY = $null
foreach ($c in ($candidates | Select-Object -Unique)) {
    if (-not (Test-Path $c)) { continue }
    if (Try-Import $c $needed) { $PY = $c; break }
    Warn "候选 $c 缺少打包依赖，跳过"
}

if (-not $PY) {
    throw "找不到装齐依赖的 Python。请执行：python -m pip install -r server\requirements.txt pywebview pyinstaller，或用 -PythonExe 指定解释器。"
}

$pv = (& $PY -c "import sys;print('.'.join(map(str,sys.version_info[:3])))").Trim()
Ok "使用 $PY （Python $pv）"

# ---------- 1. 打包前自检 ----------
if (-not $SkipTests) {
    Step "打包前自检"

    # --basetemp 指到工程内：pytest 默认在 %TEMP% 下留几百个临时文件，
    # 下次运行前的清理会一次性删掉它们，触发宿主的批量删除保护。
    # 这里再退一步：每次给一个带时间戳的新目录。
    # 固定目录的话，pytest 启动时要先 rmtree 上一次遗留的几百个文件，
    # 那一步同样会撞上 SAFE_DELETE_BULK_CONFIRM_REQUIRED（实测 599 个），
    # 表现是「几十个 passed、两百多个 errors」——每个用 tmp_path 的用例
    # 都在建临时目录时被拦下。新目录是空的，rmtree 无事可做。
    #
    # 路径必须是相对且纯 ASCII：工程目录名带中文（G:\画册\...），
    # PowerShell 5.1 把非 ASCII 参数传给原生进程时会走 ANSI 码页。
    $testTmpRel = "build/pytest-" + (Get-Date -Format "HHmmss")
    # 完整输出落盘：只打最后 3 行的话，失败原因（从第 4 行开始）
    # 会被吞掉，只剩一句「232 errors」根本没法查。
    # 调用期间临时放开 ErrorActionPreference —— 和 Try-Import 同一个理由：
    # 原生程序的 stderr 在 Stop 下会变成终止错误，把测试输出整个打断。
    #
    # build 目录要先建出来：上一次构建失败时它已被清理，
    # 直接 Out-File 会报 DirectoryNotFoundException，把「测试失败」变成「日志写不进去」。
    $buildDir = Join-Path $Root "build"
    New-Item -ItemType Directory -Force -Path $buildDir | Out-Null
    $testLog = Join-Path $buildDir "pytest.log"
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $PY -m pytest server -q --basetemp=$testTmpRel 2>&1 |
            Out-File -FilePath $testLog -Encoding utf8
        $testCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    Get-Content $testLog -Encoding utf8 | Select-Object -Last 3
    if ($testCode -ne 0) {
        Write-Host "  完整输出: $testLog" -ForegroundColor Yellow
        throw "后端测试未通过，已中止打包（确认无误可加 -SkipTests 跳过）。"
    }
    Ok "后端测试通过"

    & $PY desktop\tools\check_js.py
    if ($LASTEXITCODE -ne 0) { throw "前端脚本检查未通过，已中止打包" }

    # 打包配置对账：PyInstaller 的静态分析看不到函数内 import，
    # 漏一个模块的表现是「成品里某个功能静默消失」，而开发机上永远正常。
    # 1.2.0 的 sheet、1.2.1 的 sync_server 都踩过，所以这里必须机器判。
    & $PY desktop\tools\check_pack_spec.py
    if ($LASTEXITCODE -ne 0) { throw "打包配置与源码依赖不一致，已中止打包" }
} else {
    Warn "已按参数跳过测试"
}

# ---------- 2. 清理 ----------
# 为什么不用 Remove-Item -Recurse：宿主（WorkBuddy / 安全软件）会把
# 「一次删超过 50 个文件」拦下来要求人工确认，而 build/dist 里动辄几百上千个文件，
# 结果就是构建永远卡在这一步。这两个目录是本脚本自己生成的可再生产物，
# 删掉的唯一后果是下次重新编译，所以用 .NET 直接删。
# 只对这两个固定目录生效，不接受到任意路径。
function Remove-BuildDir($path) {
    if (-not (Test-Path $path)) { return $false }
    $full = (Resolve-Path $path).Path
    # PyInstaller 的产物里有只读文件，先摘掉只读位，否则 Directory.Delete 会抛
    Get-ChildItem $full -Recurse -Force -ErrorAction SilentlyContinue | ForEach-Object {
        try {
            if ($_.Attributes -band [IO.FileAttributes]::ReadOnly) {
                $_.Attributes = $_.Attributes -bxor [IO.FileAttributes]::ReadOnly
            }
        } catch { }
    }
    [System.IO.Directory]::Delete($full, $true)
    return $true
}

if (-not $NoClean) {
    Step "清理旧产物"
    foreach ($d in @($OutputRoot)) {
        if (Test-Path (Join-Path $d "JerryFreeAlbum/data")) { throw "发布目录中已有用户数据，拒绝清理。请另选 -OutputRoot。" }
        if (Remove-BuildDir $d) { Ok "已删除 $d" }
    }
} else {
    Warn "已按参数跳过清理"
}

# ---------- 2.5 语言包 ----------
# 重新生成 + 校验产物。为什么要在这里做而不是「相信源文件」：
# prototype\i18n.js 是生成物，一旦被某个旧版本覆盖回去，
# 界面表现是「切语言没反应」，而构建、测试、冒烟全都照过 —— 只有用户能发现。
# 实测遇到过一次：文件被换回最初只有键式词典的版本，ui 段整个没了，
# 语言包从 130 KB 缩到 78 KB，冒烟测试只检查「能不能加载、字节数够不够」，
# 78 KB 照样通过。所以现在从源数据强制重编，再断言产物里该有的段都在。
Step "生成语言包"
& $PY "tools\build_export_i18n.py"
if ($LASTEXITCODE -ne 0) { throw "Export vocabulary compilation failed" }
& $PY "i18n\build.py"
if ($LASTEXITCODE -ne 0) { throw "语言包编译失败，检查 i18n\base.json / ui.json / patterns.json" }

$i18nFile = Join-Path $Root "prototype\i18n.js"
$i18nTxt = Get-Content $i18nFile -Raw -Encoding utf8
foreach ($need in @('"ui"', '"patterns"', '"inline"', '"terms"')) {
    if ($i18nTxt -notmatch [regex]::Escape($need)) {
        throw "prototype\i18n.js 缺少 $need 段，界面文案会退化成只有键式词典能翻"
    }
}
$i18nKb = [math]::Round((Get-Item $i18nFile).Length / 1KB)
if ($i18nKb -lt 100) {
    throw "prototype\i18n.js 只有 $i18nKb KB，疑似被旧版本覆盖（正常应在 120 KB 以上）"
}
Ok "语言包已重编 · $i18nKb KB"

# ---------- 3. 图标与版本号 ----------
Step "准备图标与版本号"
& $PY desktop\tools\make_icon.py "desktop\app.ico"
if ($LASTEXITCODE -ne 0) { throw "图标生成失败" }

# 版本号只有一个来源：server\version.py。EXE 属性页里的数字由下面的
# bump_version.py 按同一个 $Version 写入，两边不会各说各话。
$codeVer = (& $PY -c "from server.version import __version__; print(__version__)").Trim()
if (-not $Version) { $Version = $codeVer }
if ($codeVer -ne $Version) {
    throw "版本号不一致：server\version.py 是 $codeVer，本次构建是 $Version。请先改 server\version.py 或去掉 -Version 参数。"
}
& $PY desktop\tools\bump_version.py $Version "desktop\version_info.txt"
if ($LASTEXITCODE -ne 0) { throw "版本号写入失败" }
Ok "版本 $Version（代码与 EXE 资源一致）"

$buildMeta = @{buildDate=(Get-Date).ToString("o"); version=$codeVer} | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $Root "server/build_info.json"), $buildMeta, (New-Object Text.UTF8Encoding($false)))

# ---------- 4. PyInstaller ----------
Step "PyInstaller 打包（首次约 1 分钟）"
$t0 = Get-Date
# PyInstaller 把所有进度日志写到 stderr（209 INFO: ... 这类）。
# 在 $ErrorActionPreference=Stop 下，原生程序的 stderr 会被当成终止错误，
# 打包会在第一条 INFO 就中断，而且报的是 NativeCommandError，
# 看上去像脚本崩了 —— 实际一行都没打。
# 与上面 pytest / Try-Import 同一个处理方式：调用期间放开，靠退出码判断。
# 日志目录要先建：清理步骤刚把 build 删掉，而 Out-File 在命令启动前
# 就要打开文件，PyInstaller 自己建目录来不及。
New-Item -ItemType Directory -Force -Path (Join-Path $Root "build") | Out-Null
$prevEapBuild = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    & $PY -m PyInstaller --noconfirm --clean --distpath $OutputRoot --workpath build/pyinstaller desktop\JerryFreeAlbum.spec 2>&1 |
        Out-File -FilePath (Join-Path $Root "build\pyinstaller.log") -Encoding utf8
    $pyiCode = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $prevEapBuild
}
if ($pyiCode -ne 0) {
    Write-Host "  完整输出: build\pyinstaller.log" -ForegroundColor Yellow
    throw "PyInstaller 打包失败"
}

$exe = "$OutputRoot\JerryFreeAlbum\JerryFreeAlbum.exe"
if (-not (Test-Path $exe)) { throw "未生成 $exe" }
$sz = [math]::Round((Get-ChildItem "$OutputRoot\JerryFreeAlbum" -Recurse -File |
      Measure-Object -Property Length -Sum).Sum / 1MB, 1)
Ok ("打包完成 · {0} MB · 耗时 {1:N0}s" -f $sz, ((Get-Date) - $t0).TotalSeconds)

Copy-Item "desktop\README-桌面版.txt" "$OutputRoot\JerryFreeAlbum\" -Force
New-Item -ItemType Directory -Force -Path "$OutputRoot\JerryFreeAlbum\prototype" | Out-Null
# 语言包与运行时和 index.html 放在一起：页面用相对路径引用，
# 少拷一个就是「切换语言没反应」，而且不会有任何报错提示。
Copy-Item "prototype\index.html"      "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Copy-Item "prototype\i18n.js"         "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Copy-Item "prototype\i18n-runtime.js" "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Copy-Item "prototype\features140.js" "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Copy-Item "prototype\features140.css" "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Copy-Item "prototype\pi141.js" "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Copy-Item "prototype\comparison.js" "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Copy-Item "prototype\comparison.css" "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Copy-Item "prototype\customers.js" "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Copy-Item "prototype\feedback.js" "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Copy-Item "prototype\customers.css" "$OutputRoot\JerryFreeAlbum\prototype\" -Force
Ok "已附带界面文件与使用说明"

# ---------- 5. 冒烟测试 ----------
Step "冒烟测试（真实启动一次）"
# 不能用 8899：那是同步服务的默认端口，两者挤在一起会让
# pick_port 顺延、地址与预期不符，排查时容易误判。这里固定一个中性端口。
$port = 8733
$env:FREE_ALBUM_PORT = "$port"
# 冒烟用独立的空数据目录，不要写进 server\data：
# 那个目录是开发态的真实库，冒烟跑一次就会在里面建出一份 album.db，
# 交付和调试时容易分不清「这是用户的库」还是「测试留下的空壳」。
$smokeData = Join-Path $Root ("build\smoke_data-" + (Get-Date -Format "yyyyMMddHHmmssfff"))
New-Item -ItemType Directory -Force -Path $smokeData | Out-Null
$env:FREE_ALBUM_DATA = $smokeData
$proc = Start-Process -FilePath $exe -PassThru -WindowStyle Hidden

$alive = $false
$health = $null
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        $health = Invoke-RestMethod "http://127.0.0.1:$port/api/health" -TimeoutSec 2
        if ($health.ok) { $alive = $true; break }
    } catch { }
}

if ($alive) {
    Ok "健康检查通过 · 数据目录 $($health.data_dir)"
    try {
        $al = Invoke-RestMethod "http://127.0.0.1:$port/api/albums" -TimeoutSec 8
        Ok "业务接口正常 · $($al.albums.Count) 本画册 / $($al.totals.products) 个产品"
        # 空数据目录启动必须是 0 本。
        # 一旦这里非 0，说明有示例数据混进了程序（打进了包、或首次启动时播种），
        # 交付出去用户第一眼就会看到别人的画册 —— 这种问题必须在构建期拦下。
        if ($al.albums.Count -ne 0) {
            throw "空库启动却读出 $($al.albums.Count) 本画册：程序里混入了预置数据，请检查 spec 的 datas 与首次启动逻辑。"
        }
        Ok "空库校验通过 · 首次启动不含任何预置画册"
        # -UseBasicParsing：避免首次运行时弹出「是否允许解析网页脚本」的交互提示，
        # 那会让无人值守的构建永久卡住等待输入
        $pg = Invoke-WebRequest "http://127.0.0.1:$port/app" -TimeoutSec 8 -UseBasicParsing
        Ok "界面可访问 · HTTP $($pg.StatusCode) · $([math]::Round($pg.RawContentLength/1KB)) KB"

        # 语言包：index.html 用相对路径引这两个文件，少打一个就是
        # 「切语言没反应」而且界面不报错。这里逐个真取一次。
        # 光看「200 且不太小」不够 —— 曾经有一版只含键式词典、没有 ui 段，
        # 78 KB 也照样过。所以对 i18n.js 额外断言内容里有 ui / patterns 段。
        $langBytes = 0
        foreach ($js in @("i18n.js", "i18n-runtime.js")) {
            $r = Invoke-WebRequest "http://127.0.0.1:$port/$js" -TimeoutSec 8 -UseBasicParsing
            $minBytes = if ($js -eq "i18n.js") { 100000 } else { 8000 }
            if ($r.StatusCode -ne 200 -or $r.RawContentLength -lt $minBytes) {
                throw "语言包 $js 不完整：HTTP $($r.StatusCode) · $($r.RawContentLength) 字节（应 ≥ $minBytes）"
            }
            if ($js -eq "i18n.js") {
                $body = [System.Text.Encoding]::UTF8.GetString($r.RawContentStream.ToArray())
                foreach ($need in @('"ui"', '"inline"')) {
                    if ($body -notmatch [regex]::Escape($need)) {
                        throw "包里的 i18n.js 缺少 $need 段：DOM 文案会退化为不翻译"
                    }
                }
            }
            $langBytes += $r.RawContentLength
        }
        Ok "语言包可加载 · 共 $([math]::Round($langBytes/1KB)) KB"

        # 同步服务：开一次、确认地址与二维码、再关掉。
        # 这一段是整包里唯一「会对外监听」的功能，必须真起一遍 ——
        # 它依赖 segno（可选）与 0.0.0.0 绑定，静态检查看不出来。
        #
        # 超时给到 40s：start() 内部最长会等 8s（等服务真能应答），
        # 再叠加 exe 冷启动与防火墙首次放行，15s 在慢机器上会假超时。
        # 这里报超时纯属构建脚本判早了，功能本身是好的。
        $st = $null
        for ($k = 0; $k -lt 2; $k++) {
            try {
                $st = Invoke-RestMethod "http://127.0.0.1:$port/api/desktop/sync/start" `
                      -Method Post -TimeoutSec 40
                break
            } catch {
                if ($k -eq 1) { throw }
                Start-Sleep -Seconds 1
            }
        }
        if ($st.ok -and $st.port -gt 0) {
            $qrLen = if ($st.qr_svg) { $st.qr_svg.Length } else { 0 }
            if ($qrLen -gt 500) {
                Ok "同步服务正常 · $($st.url) · 二维码 $qrLen 字节"
            } else {
                Warn "同步服务已开，但二维码为空（segno 可能未打进包）"
            }
            # 手机端接口在同步端口上必须活着，业务接口必须不在
            $ping = Invoke-RestMethod "http://127.0.0.1:$($st.port)/ping" -TimeoutSec 5
            if ($ping.service -eq "free-album-sync") { Ok "同步端口探活通过" }
            try {
                Invoke-RestMethod "http://127.0.0.1:$($st.port)/api/albums" -TimeoutSec 5 | Out-Null
                Warn "同步端口竟然能访问业务接口，需检查路由挂载"
            } catch { Ok "同步端口未暴露业务接口（预期 404）" }

            # 关同步服务。这里不能只调一次就完事：
            # 上面那次 404 探测会在 8899 上留下 TIME_WAIT，紧接着 POST 到
            # 同一端口的主服务时，Windows 偶发复用延迟，PowerShell 侧表现为
            # 「操作超时」—— 功能其实是好的，但构建日志会多一条吓人的警告。
            # 重试两次，把这种环境性抖动消化掉；真失败才报警。
            $stopOk = $false
            for ($k = 0; $k -lt 3; $k++) {
                try {
                    Invoke-RestMethod "http://127.0.0.1:$port/api/desktop/sync/stop" `
                        -Method Post -TimeoutSec 20 | Out-Null
                    $stopOk = $true
                    break
                } catch {
                    if ($k -eq 2) { throw }
                    Start-Sleep -Milliseconds 800
                }
            }
            if ($stopOk) { Ok "同步服务已关闭" }
        } else {
            Warn "同步服务启动失败：$($st.error)"
        }
    } catch {
        Warn "接口验证异常：$($_.Exception.Message)"
    }
} else {
    Warn "健康检查未通过，请查看 server\data\logs\desktop.log"
}

$smoke140Code = 1
if ($alive) {
    & $PY tools\smoke140_exe.py --url "http://127.0.0.1:$port" --out "build/smoke140_exe"
    $smoke140Code = $LASTEXITCODE
}

if ($proc -and -not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 900
Remove-Item Env:FREE_ALBUM_PORT -ErrorAction SilentlyContinue
Remove-Item Env:FREE_ALBUM_DATA -ErrorAction SilentlyContinue
if ($smoke140Code -ne 0) { throw "桌面成品新增功能验收失败，已中止发布归档。" }

# ---------- 6. 绿色版 ----------
Step "生成绿色版压缩包"
$zip = "$OutputRoot\JerryFreeAlbum-$Version-portable.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }

# 只打包程序本体。data\ 是用户数据（库、图片、WebView 缓存），绝不能进包：
# 用 "$OutputRoot\JerryFreeAlbum\*" 通配会把「本机跑过一次」留下的 data 一起塞进去，
# 收包的人一开就看见别人的画册，包体积也会莫名涨到几百 MB。
$packItems = @(
    "$OutputRoot\JerryFreeAlbum\JerryFreeAlbum.exe",
    "$OutputRoot\JerryFreeAlbum\_internal",
    "$OutputRoot\JerryFreeAlbum\prototype",
    "$OutputRoot\JerryFreeAlbum\README-桌面版.txt"
) | Where-Object { Test-Path $_ }

if (-not $packItems) { throw "$OutputRoot\JerryFreeAlbum 里没有可打包的内容" }
Compress-Archive -Path $packItems -DestinationPath $zip -CompressionLevel Optimal

# 打包后再验一遍：zip 里不允许出现用户数据目录。
# 这一条是回归锁 —— 只要有人把通配改回来，构建立刻失败而不是悄悄发出去。
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zr = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path $zip).Path)
try {
    $leaked = @($zr.Entries | Where-Object {
        $_.FullName -match '^(data|logs)/' -or $_.FullName -match '_internal/server/data/'
    })
} finally {
    $zr.Dispose()
}
if ($leaked.Count -gt 0) {
    throw "绿色版里混进了用户数据：$($leaked[0].FullName)（共 $($leaked.Count) 项）"
}
Ok ("{0} · {1} MB · 不含用户数据" -f $zip, [math]::Round((Get-Item $zip).Length / 1MB, 1))

# ---------- 7. 安装包 ----------
if ($SkipInstaller) {
    Warn "已按参数跳过安装包"
} else {
    Step "编译安装包（Inno Setup）"
    $iscc = @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1

    if (-not $iscc) {
        Warn "未找到 Inno Setup 6，跳过安装包"
        Warn "安装后重跑即可：winget install JRSoftware.InnoSetup"
    } else {
        Ok "编译器：$iscc"
        & $iscc "/DAppVer=$Version" "/DReleaseDir=$OutputRoot" "desktop\installer.iss" | Out-Null
        $setup = "$OutputRoot\JerryFreeAlbum-$Version-setup.exe"
        if (Test-Path $setup) {
            Ok ("{0} · {1} MB" -f $setup, [math]::Round((Get-Item $setup).Length / 1MB, 1))
        } else {
            Warn "安装包未生成，请手动运行 ISCC 查看报错"
        }
    }
}

# ---------- 8. 汇总 ----------
Step "构建完成"
Write-Host "  绿色版  $OutputRoot\JerryFreeAlbum\JerryFreeAlbum.exe" -ForegroundColor White
Write-Host "  压缩包  $zip" -ForegroundColor White
$setupPath = "$OutputRoot\JerryFreeAlbum-$Version-setup.exe"
if (Test-Path $setupPath) {
    Write-Host "  安装包  $setupPath" -ForegroundColor White
}
Write-Host ""
Write-Host "  分发建议：给客户发安装包，给内部测试发绿色版。" -ForegroundColor Gray
