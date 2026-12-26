# 图纸上传/识别两个入口的 Windows 构建脚本（在工作设备上运行）
#
# 用法示例（在工作设备、已安装 CAXA 2011 客户端与 Python 依赖后）：
#   pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -All
#   pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -Uploader -Recognizer
#   pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -Helper -Force
#   pwsh -NoProfile -ExecutionPolicy Bypass -File .\build_all.ps1 -All -PlanOnly
#
# 说明：
# - Helper（caxa_helper.exe）必须引用现场 CAXA 2011 的 DLL，只有工作设备能编译；
#   本脚本检测不到 DLL 时会明确失败，不会拿旧 exe 冒充新版本。
# - 上传端（qt_main.py）与识别端（recognize_main.py）分别用 PyInstaller 打包，
#   默认输出目录为 dist\，产物名为 图纸上传助手.exe 与 图纸识别助手.exe。
# - 本脚本不访问网络、不启动 CAXA、不探测服务器。

[CmdletBinding()]
param(
    [switch]$All,
    [switch]$Helper,
    [switch]$Uploader,
    [switch]$Recognizer,
    [switch]$QtPreview,
    [switch]$Force,
    [switch]$PlanOnly,
    [string]$OutRoot = ""
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
if (-not $OutRoot) { $OutRoot = Join-Path $Root "dist" }
$AppDir = Join-Path $Root "app"
$HelperDir = Join-Path $AppDir "caxa\caxa_helper"
$Version = (Get-Content (Join-Path $Root "VERSION") -Raw).Trim()
if (-not $Version) { throw "VERSION 文件为空" }
$pwsh = Get-Command pwsh -ErrorAction SilentlyContinue
if (-not $pwsh) {
    throw "找不到 PowerShell 7（pwsh）。helper 构建脚本含 UTF-8 中文，不能用 Windows PowerShell 5 解析。"
}

if ($All) { $Helper = $true; $Uploader = $true; $Recognizer = $true }
if (-not ($Helper -or $Uploader -or $Recognizer -or $QtPreview)) {
    Write-Host "未指定构建目标。使用 -All 或 -Helper/-Uploader/-Recognizer/-QtPreview。" -ForegroundColor Yellow
    exit 2
}

function Get-Sha256([string]$Path) {
    if (-not (Test-Path $Path)) { return "(missing)" }
    return (Get-FileHash -Algorithm SHA256 -Path $Path).Hash.ToLowerInvariant()
}

function Get-HelperSourceHash([string]$Directory) {
    $sourceNames = @(
        "caxa_helper.cs",
        "DialogGuard.cs",
        "LinkAndProgramCommands.cs",
        "PlmProductPartCommands.cs",
        "SqlReadCommands.cs",
        "WriteDocumentWorkflowCommands.cs"
    )
    $files = @(
        $sourceNames | ForEach-Object { Join-Path $Directory $_ }
    )
    if (@($files | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) }).Count -gt 0) {
        return "(missing)"
    }
    $stream = New-Object System.IO.MemoryStream
    try {
        foreach ($file in $files) {
            $nameBytes = [System.Text.Encoding]::UTF8.GetBytes(
                (Split-Path $file -Leaf) + "`0"
            )
            [void]$stream.Write($nameBytes, 0, $nameBytes.Length)
            $bytes = [System.IO.File]::ReadAllBytes($file)
            [void]$stream.Write($bytes, 0, $bytes.Length)
            $stream.WriteByte(0)
        }
        $sha = [System.Security.Cryptography.SHA256]::Create()
        $digest = $sha.ComputeHash($stream.ToArray())
        return ([BitConverter]::ToString($digest) -replace '-', '').ToLowerInvariant()
    }
    finally {
        $stream.Dispose()
    }
}

function Assert-File([string]$Path, [string]$What) {
    if (-not (Test-Path $Path)) { throw "缺少$What：$Path" }
}

$VersionPyPath = Join-Path $AppDir "version.py"
Assert-File $VersionPyPath "应用版本文件"
$VersionPyRaw = Get-Content $VersionPyPath -Raw
if ($VersionPyRaw -notmatch '__version__\s*=\s*["'']([^"'']+)["'']') {
    throw "无法从 $VersionPyPath 解析 __version__"
}
$AppVersion = $Matches[1].Trim()
if ($AppVersion -ne $Version) {
    throw "VERSION ($Version) 与 app/version.py ($AppVersion) 不一致"
}

Write-Host "== 构建环境 =="
Write-Host "工作区：$Root"
$python = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $python) { throw "找不到 python，请先安装 Python 3.11+ 并加入 PATH。" }
Write-Host ("Python：{0} ({1})" -f (& python --version 2>&1), $python.Source)

if ($Uploader -or $Recognizer -or $QtPreview) {
    $pyinstaller = ""
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $pyinstaller = (& python -c "import PyInstaller, sys; print(PyInstaller.__version__)" 2>$null)
    } catch {
        $pyinstaller = ""
    }
    $ErrorActionPreference = $previousPreference
    if (-not $pyinstaller -or $LASTEXITCODE -ne 0) {
        if ($PlanOnly) {
            Write-Host "PyInstaller 未安装（PlanOnly：仅提示，实际构建前需 pip install pyinstaller）。" -ForegroundColor Yellow
        } else {
            throw "未安装 PyInstaller。请先运行：python -m pip install pyinstaller"
        }
    } else {
        Write-Host "PyInstaller：$pyinstaller"
    }
}

if ($Helper) {
    Write-Host "`n== C# helper =="
    $helperScript = Join-Path $HelperDir "build_helper.ps1"
    Assert-File $helperScript "helper 构建脚本"
    if ($PlanOnly) {
        & $pwsh.Source -NoProfile -ExecutionPolicy Bypass -File $helperScript -PlanOnly
        if ($LASTEXITCODE -ne 0) {
            throw "helper 依赖检查失败（退出码 $LASTEXITCODE）"
        }
    } else {
        $helperArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $helperScript)
        if ($Force) { $helperArgs += "-Force" }
        & $pwsh.Source @helperArgs
        if ($LASTEXITCODE -ne 0) { throw "helper 编译失败（退出码 $LASTEXITCODE）" }
    }
}

function Invoke-PyInstaller(
    [string]$Entry,
    [string]$Name,
    [string]$DistName,
    [string[]]$ExtraArguments = @()
) {
    $target = Join-Path $OutRoot ("{0}.exe" -f $Name)
    $arguments = @(
        "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed", "--onefile",
        "--name", $Name,
        "--paths", $AppDir,
        "--distpath", $OutRoot,
        "--workpath", (Join-Path $Root "build\$DistName"),
        "--specpath", (Join-Path $Root "build\spec")
    )
    $arguments += $ExtraArguments
    $arguments += $Entry
    Write-Host ("PyInstaller：{0} -> {1}" -f $Entry, $target)
    if ($PlanOnly) { return }
    if ((Test-Path $target) -and -not $Force) {
        throw "输出文件已存在：$target（加 -Force 覆盖，避免误覆盖已验收产物）"
    }
    & python @arguments
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败（退出码 $LASTEXITCODE）：$Entry" }
    if (-not (Test-Path $target)) { throw "未生成输出：$target" }
    Write-Host ("产物：{0}  SHA256={1}" -f $target, (Get-Sha256 $target))
}

function Resolve-VerifiedHelperExe {
    $helperExe = Join-Path $HelperDir "caxa_helper.exe"
    if (-not $PlanOnly) {
        Assert-File $helperExe "已按当前源码编译的 CAXA helper"
        $helperBuildRecord = Join-Path $Root "build\caxa_helper.json"
        $record = $null
        if (Test-Path -LiteralPath $helperBuildRecord -PathType Leaf) {
            try {
                $record = Get-Content -LiteralPath $helperBuildRecord -Raw | ConvertFrom-Json
            } catch {
                $record = $null
            }
        }
        if (-not $record -or
            $record.source_sha256 -ne (Get-HelperSourceHash $HelperDir) -or
            $record.exe_sha256 -ne (Get-Sha256 $helperExe)) {
            throw "helper 与当前源码的编译记录不匹配，请先运行 .\build_all.ps1 -Helper -Force。"
        }
    }
    return $helperExe
}

function Get-QtExtraArguments([string]$HelperExe) {
    $iconIco = Join-Path $AppDir "assets\app-icon.ico"
    $iconPng = Join-Path $AppDir "assets\app-icon.png"
    Assert-File $iconIco "Qt6 上传端 ICO 图标"
    Assert-File $iconPng "Qt6 上传端 PNG 图标"
    $extra = @(
        "--icon", $iconIco,
        "--add-data", "$iconIco;assets",
        "--add-data", "$iconPng;assets",
        "--collect-all", "pypdfium2",
        "--exclude-module", "tkinter",
        "--exclude-module", "_tkinter",
        "--exclude-module", "tkinterdnd2"
    )
    $qtMetaDists = & python -c "import importlib.metadata as m; names = {dist.metadata['Name'].lower().replace('_', '-') for dist in m.distributions() if dist.metadata.get('Name')}; print('\n'.join(d for d in ('PySide6', 'PySide6-Essentials') if d.lower() in names))" 2>$null
    foreach ($distName in ($qtMetaDists -split "`r?`n")) {
        $trimmed = $distName.Trim()
        if ($trimmed) {
            $extra += "--copy-metadata"
            $extra += $trimmed
        }
    }
    if (Test-Path $HelperExe) {
        $extra += "--add-binary"
        $extra += "$HelperExe;caxa/caxa_helper"
    }
    $privateExtensions = Join-Path $Root "private_extensions"
    if (Test-Path $privateExtensions) {
        # The private K3 extension is intentionally excluded from the public
        # source tree.  When present in a controlled checkout, PyInstaller
        # discovers it without embedding source or credentials in this script.
        $extra += "--paths"
        $extra += $Root
        $extra += "--collect-submodules"
        $extra += "private_extensions.design_change"
        $extra += "--collect-submodules"
        $extra += "pytds"
        $extra += "--collect-all"
        $extra += "cramjam"
    }
    return $extra
}

if ($Uploader) {
    Write-Host "`n== 上传端（qt_main.py） =="
    Assert-File (Join-Path $AppDir "qt_main.py") "上传端入口"
    $helperExe = Resolve-VerifiedHelperExe
    $uploaderExtra = @(Get-QtExtraArguments $helperExe)
    Invoke-PyInstaller `
        (Join-Path $AppDir "qt_main.py") `
        "图纸上传助手" `
        "uploader" `
        $uploaderExtra
}

if ($QtPreview) {
    Write-Host "`n== Qt6 开发者预览包（qt_main.py） =="
    Assert-File (Join-Path $AppDir "qt_main.py") "Qt6 开发者预览入口"
    $helperExe = Resolve-VerifiedHelperExe
    $qtExtra = @(Get-QtExtraArguments $helperExe)
    Invoke-PyInstaller `
        (Join-Path $AppDir "qt_main.py") `
        "CAXA-Drawing-Uploader-Qt6-Preview" `
        "qt_preview" `
        $qtExtra
}

if ($Recognizer) {
    Write-Host "`n== 识别端（recognize_main.py） =="
    Assert-File (Join-Path $AppDir "recognize_main.py") "识别端入口"
    Invoke-PyInstaller `
        (Join-Path $AppDir "recognize_main.py") `
        "图纸识别助手" `
        "recognizer" `
        @("--collect-all", "tkinterdnd2")
}

Write-Host "`n完成。产物在 $OutRoot；发布源码请用 pack_source.ps1（默认排除旧 exe）。"
