<#
.SYNOPSIS
    XPost PowerShell Launcher — Export X/Twitter posts & articles to local Markdown.
#>
$ErrorActionPreference = 'Stop'

$entry = Join-Path -Path $PSScriptRoot -ChildPath 'x_post_to_md.py'
if (-not (Test-Path -LiteralPath $entry -PathType Leaf)) {
    [Console]::Error.WriteLine('找不到 x_post_to_md.py，请确认 xpost_get_files 目录完整。')
    exit 1
}

$prevUtf8 = $env:PYTHONUTF8
$env:PYTHONUTF8 = '1'
try {
    $python = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($python) {
        & $python.Source $entry @args
        exit $LASTEXITCODE
    }

    $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($launcher) {
        & $launcher.Source -3 $entry @args
        exit $LASTEXITCODE
    }

    [Console]::Error.WriteLine('未找到 Python。请安装 Python 3.10 或更新版本，并加入 PATH。')
    exit 1
} finally {
    if ($null -eq $prevUtf8) {
        Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
    } else {
        $env:PYTHONUTF8 = $prevUtf8
    }
}
