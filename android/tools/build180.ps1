param(
    [string]$Toolchain = 'G:/jfa-tc',
    [string]$BuildDirectory = 'G:/jfa-build180'
)
$ErrorActionPreference = 'Stop'
$sourceRoot = Split-Path $PSScriptRoot -Parent
$env:JAVA_HOME = Join-Path $Toolchain 'jdk-17.0.2'
$env:ANDROID_HOME = Join-Path $Toolchain 'sdk'
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
$env:GRADLE_USER_HOME = Join-Path $Toolchain 'gradle-home'
$gradle = Join-Path $Toolchain 'gradle-8.9/bin/gradle.bat'
if (!(Test-Path -LiteralPath $gradle)) { throw "Gradle not found: $gradle" }
if ($BuildDirectory -match '[^\x00-\x7F]') { throw 'Use an ASCII build directory for Android Gradle.' }
New-Item -ItemType Directory -Path $BuildDirectory -Force | Out-Null
# No mirror/delete: the isolated build folder can contain earlier diagnostics.
& robocopy (Join-Path $sourceRoot 'app') (Join-Path $BuildDirectory 'app') /E /XD build /NFL /NDL /NJH /NJS /NP
if ($LASTEXITCODE -ge 8) { throw 'Source copy failed.' }
foreach ($name in @('build.gradle.kts', 'settings.gradle.kts', 'gradle.properties')) {
    Copy-Item -LiteralPath (Join-Path $sourceRoot $name) -Destination $BuildDirectory -Force
}
Set-Content -LiteralPath (Join-Path $BuildDirectory 'local.properties') -Encoding ascii -Value ('sdk.dir=' + $env:ANDROID_HOME.Replace([char]92,'/'))
& $gradle -p $BuildDirectory testDebugUnitTest assembleDebug lintDebug --no-daemon --max-workers=1 '-Dorg.gradle.jvmargs=-Xmx1024m -Dfile.encoding=UTF-8' '-Pkotlin.compiler.execution.strategy=in-process' --console=plain
if ($LASTEXITCODE -ne 0) { throw 'Build or checks failed; no APK copied to dist.' }
$buildText = Get-Content -LiteralPath (Join-Path $sourceRoot 'app/build.gradle.kts') -Raw
$versionMatch = [regex]::Match($buildText, 'versionName\s*=\s*"([^"]+)"')
if (!$versionMatch.Success) { throw 'versionName is missing.' }
$version = $versionMatch.Groups[1].Value
$dist = Join-Path $sourceRoot 'dist'
New-Item -ItemType Directory -Path $dist -Force | Out-Null
$apk = Join-Path $dist "JerryFreeAlbum-v$version-debug.apk"
Copy-Item -LiteralPath (Join-Path $BuildDirectory 'app/build/outputs/apk/debug/app-debug.apk') -Destination $apk -Force
Get-ChildItem -LiteralPath (Join-Path $BuildDirectory 'app/schemas/com.jerry.freealbum.data.db.AlbumDatabase') -Filter '*.json' | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $sourceRoot ('app/schemas/com.jerry.freealbum.data.db.AlbumDatabase/' + $_.Name)) -Force
}
Write-Output "APK: $apk"
