param(
    [string]$Toolchain = 'G:/jfa-tc',
    [string]$BuildDirectory = 'G:/jfa-build192'
)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'build180.ps1') -Toolchain $Toolchain -BuildDirectory $BuildDirectory
