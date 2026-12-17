# 打包脚本：powershell -ExecutionPolicy Bypass -File build.ps1 [-Mode portable|single|installer]
#   portable（默认）→ dist\DewuCollector\ 目录版 + dist\DewuCollector-<ver>-portable.zip
#   single            → dist\DewuCollector.exe 单文件
#   installer         → dist\DewuCollector-Setup-<ver>.exe 安装版（需 Inno Setup 6 的 ISCC.exe）
# 注意：dist\DewuCollector\data 是运行时数据（模拟器镜像 4~5 GB、数据库、日志），本脚本绝不删它。
param([ValidateSet('portable', 'single', 'installer')][string]$Mode = 'portable')
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $here

$py = $env:DEWU_PYTHON
if (-not $py -or -not (Test-Path -LiteralPath $py)) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $py = $cmd.Source }
}
if (-not $py) {
    Write-Host '未找到 Python：请先安装并加入 PATH，或设置 DEWU_PYTHON 指向 python.exe' -ForegroundColor Red
    exit 1
}
$version = '1.2.10'
if (Test-Path 'app\config.py') {
    $m = Select-String -Path 'app\config.py' -Pattern '^\s*APP_VERSION\s*=\s*["'']([^"'']+)["'']' | Select-Object -First 1
    if ($m) { $version = $m.Matches[0].Groups[1].Value }
}

Write-Host '=== 得物采集器 打包 ===' -ForegroundColor Cyan
& $py -c 'import PyInstaller' 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host '安装 PyInstaller...' -ForegroundColor Yellow
    & $py -m pip install --upgrade pyinstaller
}

if (-not (Test-Path 'vendor\tcl\tcl_library\init.tcl')) {
    Write-Host '缺少 vendor\tcl 库，正在从 Python 的 Tcl zipfs 导出...' -ForegroundColor Yellow
    & $py tools\export_tcl.py
    if ($LASTEXITCODE -ne 0) { Write-Host '导出 Tcl 库失败' -ForegroundColor Red; exit 1 }
}

# 结束残留进程，否则占用中的文件删不掉
Get-Process DewuCollector, DewuDebug, adb -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 600

function Remove-Artifact([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return }
    try {
        Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop
    } catch {
        # 被占用：先用 robocopy 把内容镜像清空，再删空壳
        $empty = Join-Path $env:TEMP ("empty_" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $empty -Force | Out-Null
        robocopy $empty $path /MIR /NFL /NDL /NJH /NJS /NC /NS | Out-Null
        Remove-Item -LiteralPath $empty -Recurse -Force -ErrorAction SilentlyContinue
        try { Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop }
        catch { Write-Host ("警告：{0} 仍被占用，已跳过" -f $path) -ForegroundColor Yellow }
    }
}

# 只清 PyInstaller 产物；dist\DewuCollector\data 是用户数据，保留
Remove-Artifact 'build'
Remove-Artifact 'dist\DewuCollector\_internal'
Remove-Artifact 'dist\DewuCollector\DewuCollector.exe'
Remove-Artifact 'dist\DewuCollector.exe'
if ($Mode -eq 'portable') {
    Remove-Artifact ("dist\DewuCollector-{0}-portable.zip" -f $version)
}
if ($Mode -eq 'installer') {
    Remove-Artifact ("dist\DewuCollector-Setup-{0}.exe" -f $version)
}

if ($Mode -eq 'single') {
    & $py -m PyInstaller --noconfirm --clean DewuCollector.spec
    if ($LASTEXITCODE -ne 0) { Write-Host '打包失败' -ForegroundColor Red; exit 1 }
    $exe = Join-Path $here 'dist\DewuCollector.exe'
    $size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
    Write-Host ''
    Write-Host ("完成：{0}  ({1} MB)" -f $exe, $size) -ForegroundColor Green
} else {
    & $py -m PyInstaller --noconfirm --clean --distpath (Join-Path $here 'dist\_stage') DewuCollectorDir.spec
    if ($LASTEXITCODE -ne 0) { Write-Host '打包失败' -ForegroundColor Red; exit 1 }
    $dir = Join-Path $here 'dist\DewuCollector'
    $zip = Join-Path $here ("dist\DewuCollector-{0}-portable.zip" -f $version)
    $setup = Join-Path $here ("dist\DewuCollector-Setup-{0}.exe" -f $version)

    $stage = Join-Path $here 'dist\_stage\DewuCollector'
    $dir2 = Join-Path $here 'dist\DewuCollector'
    if (-not (Test-Path -LiteralPath $stage)) {
        Write-Host '打包产物目录不存在' -ForegroundColor Red; exit 1
    }
    if (-not (Test-Path -LiteralPath $dir2)) { New-Item -ItemType Directory -Path $dir2 -Force | Out-Null }
    # 只覆盖程序文件，保留 data（镜像/库/日志）和 apk（安装包）
    robocopy $stage $dir2 /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NC /NS | Out-Null
    if ($LASTEXITCODE -ge 8) { Write-Host '复制打包产物失败' -ForegroundColor Red; exit 1 }
    if ($Mode -eq 'installer') {
        $iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
        if (-not $iscc) {
            foreach ($c in @(
                (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
                'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
                'C:\Program Files\Inno Setup 6\ISCC.exe'
            )) { if (Test-Path -LiteralPath $c) { $iscc = $c; break } }
        }
        if (-not $iscc) {
            Write-Host '未找到 Inno Setup 6 的 ISCC.exe。' -ForegroundColor Red
            Write-Host '请安装 Inno Setup 6（https://jrsoftware.org/isdl.php），或用 -Mode portable 打便携包。' -ForegroundColor Yellow
            exit 1
        }
        Write-Host ('生成安装包（{0}）...' -f $version) -ForegroundColor Cyan
        & $iscc "/DMyAppVersion=$version" (Join-Path $here 'installer\DewuCollector.iss')
        if ($LASTEXITCODE -ne 0) { Write-Host '安装包编译失败' -ForegroundColor Red; exit 1 }
        if (-not (Test-Path -LiteralPath $setup)) { Write-Host ('安装包未生成：{0}' -f $setup) -ForegroundColor Red; exit 1 }
        Remove-Artifact 'dist\_stage'
        $size = [math]::Round((Get-Item $setup).Length / 1MB, 1)
        Write-Host ''
        Write-Host ("完成：{0}  ({1} MB)" -f $setup, $size) -ForegroundColor Green
        Write-Host ("安装版默认装到：{0}\DewuCollector" -f $env:LOCALAPPDATA) -ForegroundColor Green
    } else {
        Remove-Artifact 'dist\_stage'

        Write-Host '生成便携 zip（不含 data / apk）...' -ForegroundColor Cyan
        if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
        $items = Get-ChildItem -LiteralPath $dir2 | Where-Object { $_.Name -ne 'data' -and $_.Name -ne 'apk' } | ForEach-Object { $_.FullName }
        Compress-Archive -LiteralPath $items -DestinationPath $zip -CompressionLevel Optimal -Force
        $size = [math]::Round((Get-Item $zip).Length / 1MB, 1)
        Write-Host ''
        Write-Host ("完成：{0}  ({1} MB)" -f $zip, $size) -ForegroundColor Green
        Write-Host ("目录版可直接运行：{0}" -f (Join-Path $dir 'DewuCollector.exe')) -ForegroundColor Green
    }
}
