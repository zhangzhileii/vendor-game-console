[CmdletBinding()]
param([string]$ChatId = $env:CODEX_THREAD_ID, [switch]$Restart, [switch]$Open,
      [int]$ExpectedPid, [string]$ExpectedCreated)
$ErrorActionPreference = 'Stop'
$pinnedRestart = $PSBoundParameters.ContainsKey('ExpectedPid') -or $PSBoundParameters.ContainsKey('ExpectedCreated')
if ($pinnedRestart -and (!$Restart -or $ExpectedPid -le 0 -or !$ExpectedCreated)) {
    throw '按登记实例重启须同时提供原 PID 和创建时间。'
}
if (-not $ChatId) { $ChatId = 'local-fp-workspace' }
$dir = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$state = Join-Path $dir 'instance'
[IO.Directory]::CreateDirectory($state) | Out-Null
$recordFile = Join-Path $state 'console-run.json'
$portJson = & node.exe --input-type=module -e "import {existsSync,readFileSync} from 'node:fs';import {parseEnv} from 'node:util';const f=process.env.FP_TEST_ENV||process.argv[1];const e=existsSync(f)?parseEnv(readFileSync(f,'utf8')):{};console.log(JSON.stringify([Number(e.FP_CONSOLE_PORT||18118),Number(e.FP_CALLBACK_PORT||18119)]));" (Join-Path $state 'fp-test.env')
if ($LASTEXITCODE) { throw '读取端口配置失败。' }
$ports = ConvertFrom-Json -InputObject $portJson
if ($ports.Count -ne 2 -or $ports[0] -eq $ports[1] -or @($ports | Where-Object { $_ -notin 1..65535 }).Count) { throw '工作台和回调需要两个不同的有效端口。' }
$origin = "http://127.0.0.1:$($ports[0])"
function Initialize-Recorder {
    $tooling = Join-Path (Split-Path $dir) 'tooling'
    if (!(Test-Path (Join-Path $tooling 'node_modules/typescript/lib/typescript.js'))) {
        & npm.cmd ci --prefix $tooling --ignore-scripts --no-audit --no-fund
        if ($LASTEXITCODE) { throw '安装工作台 TypeScript 依赖失败。' }
    }
    $python = Join-Path $dir '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        & python -m venv (Join-Path $dir '.venv')
        if ($LASTEXITCODE) { throw '创建工作台录制环境失败。' }
    }
    $requirement = Join-Path $dir 'recorder/requirements.txt'
    $probe = @'
import sys
from importlib import metadata
from pathlib import Path
for line in Path(sys.argv[1]).read_text(encoding='utf-8').splitlines():
    line = line.strip()
    if not line or line.startswith('#'):
        continue
    package, version = line.split('==', 1)
    try:
        if metadata.version(package) != version:
            sys.exit(1)
    except metadata.PackageNotFoundError:
        sys.exit(1)
'@
    & $python -c $probe $requirement
    if ($LASTEXITCODE -ne 0) {
        & $python -m pip install --disable-pip-version-check -r $requirement
        if ($LASTEXITCODE) { throw '安装本项目抓取与转换依赖失败。' }
    }
    $edge = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft/Edge/Application/msedge.exe'
    $chrome = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Google/Chrome/Application/chrome.exe'
    if (!(Test-Path -LiteralPath $edge) -and !(Test-Path -LiteralPath $chrome)) {
        $bundle = & $python -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print(p.chromium.executable_path); p.stop()"
        if ($LASTEXITCODE) { throw '读取 Chromium 安装位置失败。' }
        if (!(Test-Path -LiteralPath $bundle)) {
            & $python -m playwright install chromium
            if ($LASTEXITCODE) { throw '安装录制浏览器失败。' }
        }
    }
}
function Open-Workspace {
    $null = Invoke-RestMethod "$origin/api/catalog" -SessionVariable workspace -TimeoutSec 8
    $result = Invoke-RestMethod "$origin/api/capture/workspace" -Method Post -Body '{}' -ContentType 'application/json' -Headers @{Origin=$origin} -WebSession $workspace -TimeoutSec 65
    if (!$result.ok) { throw '录制工作台未确认打开。' }
}
function Get-Listeners {
    @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object LocalPort -in $ports)
}
$listeners = @(Get-Listeners)
if ($pinnedRestart -and !$listeners.Count) { throw '原登记实例已不再监听，停止本次定向重启。' }
if ($listeners.Count) {
    if (-not (Test-Path -LiteralPath $recordFile)) { throw '端口已有未登记服务。' }
    $record = Get-Content -Encoding UTF8 -Raw -LiteralPath $recordFile | ConvertFrom-Json
    if ($pinnedRestart -and ($record.pid -ne $ExpectedPid -or
        ([DateTimeOffset]$record.created).UtcTicks -ne ([DateTimeOffset]$ExpectedCreated).UtcTicks)) {
        throw '监听实例已与本次发布指定的原 PID 或创建时间不同。'
    }
    $existing = Get-Process -Id $record.pid -ErrorAction Stop
    $cmdline = (Get-CimInstance Win32_Process -Filter ('ProcessId=' + [int]$existing.Id)).CommandLine
    $created = ([DateTimeOffset]$record.created).UtcDateTime
    if ((($Restart -or $env:CODEX_THREAD_ID) -and $record.chat -ne $ChatId) -or $record.workingDirectory -ne $dir -or $record.command -ne 'node server.mjs' -or
        [Math]::Abs(($existing.StartTime.ToUniversalTime() - $created).TotalMilliseconds) -ge 1 -or
        $cmdline -notmatch '\bserver\.mjs"?\s*$' -or $listeners.Count -ne 2 -or
        @($listeners | Where-Object { $_.OwningProcess -ne $existing.Id -or $_.LocalAddress -ne '127.0.0.1' }).Count) {
        throw '端口或进程与本聊天启动记录不一致。'
    }
    if (-not $Restart) {
        if ($Open) { Open-Workspace }
        Write-Output "工作台已启动：$origin"; return
    }
    Initialize-Recorder
    $null = Invoke-RestMethod "$origin/api/catalog" -SessionVariable session -TimeoutSec 8
    try {
        $prepared = Invoke-RestMethod "$origin/api/capture/prepare-restart" -Method Post -Body '{}' -ContentType 'application/json' -Headers @{Origin=$origin} -WebSession $session -TimeoutSec 125
        if (!$prepared.ok) { throw '仍有录制或保存中的窗口，请待其保存后重启。' }
    } catch {
        if ($pinnedRestart -or $null -eq $_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 404) { throw }
        # 首次从旧版升级时，旧服务可能只提供抓取状态接口。
        try {
            $status = Invoke-RestMethod "$origin/api/capture/status" -WebSession $session -TimeoutSec 15
            if ($null -eq $status.activeWindows -or $status.activeWindows -ne 0) { throw '旧工作台还有正在抓取或保存的窗口。' }
        } catch {
            if ($null -eq $_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 404) { throw }
        }
    }
    if ($pinnedRestart) {
        # 保留原进程句柄，核对后只操作该进程对象；避免筹备期间另一聊天接替端口。
        $recordNow = Get-Content -Encoding UTF8 -Raw -LiteralPath $recordFile | ConvertFrom-Json
        $listenersNow = @(Get-Listeners)
        if ($existing.HasExited -or $recordNow.pid -ne $ExpectedPid -or
            ([DateTimeOffset]$recordNow.created).UtcTicks -ne ([DateTimeOffset]$ExpectedCreated).UtcTicks -or
            $recordNow.chat -ne $ChatId -or $recordNow.command -ne 'node server.mjs' -or $recordNow.workingDirectory -ne $dir -or
            $listenersNow.Count -ne 2 -or @($listenersNow | Where-Object { $_.OwningProcess -ne $ExpectedPid -or $_.LocalAddress -ne '127.0.0.1' }).Count) {
            throw '原工作台归属或监听已变化，停止本次定向重启。'
        }
    }
    $existing.Kill()
    if (-not $existing.WaitForExit(6000)) { throw '工作台未按时停止。' }
} else { Initialize-Recorder }
$node = (Get-Command node.exe).Source
$proc = Start-Process -FilePath $node -ArgumentList 'server.mjs' -WorkingDirectory $dir -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $state 'console.out.log') -RedirectStandardError (Join-Path $state 'console.err.log')
$run = [ordered]@{ chat=$ChatId; workingDirectory=$dir; command='node server.mjs'; pid=$proc.Id; created=$proc.StartTime.ToUniversalTime().ToString('o'); ports=$ports }
$run | ConvertTo-Json | Set-Content -LiteralPath $recordFile -Encoding UTF8
for ($i=0; $i -lt 30; $i++) {
    if ($proc.HasExited) { throw '服务启动失败，请查看 instance/console.err.log。' }
    if (@(Get-Listeners | Where-Object OwningProcess -eq $proc.Id).Count -eq 2) {
        if ($Open) { Open-Workspace }
        Write-Output ("工作台 $origin，独立回调 127.0.0.1:$($ports[1])，PID " + $proc.Id)
        return
    }
    Start-Sleep -Milliseconds 200
}
throw '尚未确认两个端口就绪。'
