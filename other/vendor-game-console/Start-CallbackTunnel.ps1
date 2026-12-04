[CmdletBinding()]
param(
    [string]$ChatId = $env:CODEX_THREAD_ID,
    [string]$Cloudflared = "$env:LOCALAPPDATA\CodexTools\Cloudflare\cloudflared-2026.11.2.exe",
    [uri]$Proxy,
    [switch]$Stop
)

$ErrorActionPreference = 'Stop'
$origin = 'http://127.0.0.1:18119'
$directory = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$instance = Join-Path $directory 'instance'
$statePath = Join-Path $instance 'callback-tunnel.json'
$callbacks = @('verifySession', 'cashGet', 'cashTransferInOut', 'preBetDecision')
$clientArgs = @('tunnel', '--no-autoupdate', '--protocol', 'http2', '--edge-ip-version', '4',
                '--metrics', '127.0.0.1:0', '--url', $origin)
if (-not $ChatId) { throw '请传入当前聊天的 -ChatId。' }
if ($Proxy -and ($Proxy.Scheme -notin @('http','https') -or $Proxy.UserInfo)) {
    throw '仅支持不含凭据的进程级 HTTP(S) 代理地址。'
}
if (-not (Test-Path -LiteralPath $instance -PathType Container)) { throw '请先启动本聊天的游戏工作台。' }

function Read-Record([string]$path) {
    Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Test-Started($process, $time) {
    if ($time -is [DateTime]) { $savedTime = $time.ToUniversalTime() }
    else { $savedTime = ([DateTimeOffset]::Parse([string]$time)).UtcDateTime }
    return ($process -and [Math]::Abs(($process.StartTime.ToUniversalTime() - $savedTime).TotalMilliseconds) -lt 1)
}

function Assert-Origin {
    $service = Read-Record (Join-Path $instance 'console-run.json')
    $process = Get-Process -Id $service.pid -ErrorAction SilentlyContinue
    $listeners = @(Get-NetTCPConnection -LocalPort 18119 -State Listen -ErrorAction SilentlyContinue)
    $actual = Get-CimInstance Win32_Process -Filter ("ProcessId=" + [int]$service.pid)
    if ($service.chat -ne $ChatId -or $service.workingDirectory -ne $directory -or
        $service.command -ne 'node server.mjs' -or $service.ports -notcontains 18119 -or
        -not (Test-Started $process $service.created) -or $actual.CommandLine -notmatch '\bserver\.mjs"?\s*$' -or
        $listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1' -or
        $listeners[0].OwningProcess -ne $service.pid) { throw '[FP_TUNNEL_OWNER] 回调监听进程与本聊天启动记录不符。' }
    return $service
}

function Get-TunnelProcess($state) {
    if ($state.chat -ne $ChatId -or $state.workingDirectory -ne $directory -or $state.origin -ne $origin) {
        throw '[FP_TUNNEL_OWNER] 隧道记录归属不同。'
    }
    $process = Get-Process -Id $state.pid -ErrorAction SilentlyContinue
    if (-not (Test-Started $process $state.created)) { return $null }
    $actual = Get-CimInstance Win32_Process -Filter ("ProcessId=" + [int]$state.pid)
    $argsText = $clientArgs -join ' '
    $commands = @(($state.executable + ' ' + $argsText), ('"' + $state.executable + '" ' + $argsText))
    if ($actual.ExecutablePath -ne $state.executable -or ([string]$actual.CommandLine).Trim() -notin $commands) {
        throw '[FP_TUNNEL_OWNER] 已登记的隧道 PID 与实际启动命令不符。'
    }
    return $process
}

function Test-Callbacks([string]$base, [switch]$Local) {
    $networkArgs = @()
    if ($Local) { $networkArgs = @('--noproxy', '*') }
    elseif ($Proxy) { $networkArgs = @('--proxy', $Proxy.AbsoluteUri) }
    foreach ($callback in $callbacks) {
        $url = "$base/api/v1/callbacks/fp/$callback"
        $result = & curl.exe @networkArgs --silent --connect-timeout 3 --max-time 6 --fail --json '{}' $url
        if ($LASTEXITCODE -ne 0) { return $false }
        try { $body = $result | ConvertFrom-Json } catch { return $false }
        if ($body.code -ne 1204 -or $body.msg -ne 'Invalid FP credentials') { return $false }
    }
    return $true
}

function Write-State($record) {
    $temporary = Join-Path $instance ([IO.Path]::GetRandomFileName())
    try {
        [IO.File]::WriteAllText($temporary, ($record | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
        if ([IO.File]::Exists($statePath)) {
            [IO.File]::Replace($temporary, $statePath, [System.Management.Automation.Language.NullString]::Value)
        } else { [IO.File]::Move($temporary, $statePath) }
    } finally { if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) } }
}

$lock = [IO.File]::Open((Join-Path $instance 'callback-tunnel.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
try {
    $previous = if (Test-Path -LiteralPath $statePath) { Read-Record $statePath }
    $existing = if ($previous) { Get-TunnelProcess $previous }
    if ($Stop) {
        if ($existing) { $existing.Kill(); $existing.WaitForExit(5000) | Out-Null }
        if ($previous) { $previous.status = 'stopped'; Write-State $previous }
        return
    }
    $service = Assert-Origin
    if ($previous -and !$existing -and $previous.status -ne 'stopped') {
        $previous.status = 'stopped'
        Write-State $previous
    }
    if (-not (Test-Callbacks $origin -Local)) { throw '[FP_TUNNEL_LOCAL] 本机四个回调未通过无凭据核验。' }
    if ($existing) {
        # 上一次启动可能停在写入域名之前，优先取回同一进程已分配的地址。
        if (!$previous.url -and $previous.log -and (Split-Path -Parent $previous.log) -eq $instance -and
            (Split-Path -Leaf $previous.log) -match '^cloudflared-\d+-\d+\.log$') {
            $head = (Get-Content -LiteralPath $previous.log -TotalCount 32 -ErrorAction SilentlyContinue) -join ' '
            if ($head -match 'https://[a-z0-9-]+\.trycloudflare\.com\b') { $previous.url = $Matches[0] }
        }
        if ($previous.url -match '^https://[a-z0-9-]+\.trycloudflare\.com/?$' -and (Test-Callbacks $previous.url)) {
            $previous.status = 'ready'
            $previous.originPid = $service.pid
            $previous.originCreated = $service.created
            $previous | Add-Member -NotePropertyName checkedAt -NotePropertyValue ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) -Force
            Write-State $previous
            $previous.url
            return
        }
        $previous.status = 'unreachable'
        Write-State $previous
        throw '[FP_TUNNEL_EXISTING] 当前隧道进程仍在运行，其公网回调未通过检查。'
    }
    if (-not (Test-Path -LiteralPath $Cloudflared -PathType Leaf)) { throw '[FP_TUNNEL_BINARY] 找不到工作台配置的 cloudflared 程序。' }
    $executable = (Resolve-Path -LiteralPath $Cloudflared).Path
    # Node 启动的 Windows PowerShell 可能继承 PowerShell 7 的模块路径。用当前引擎自带的签名模块。
    try {
        Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1') -ErrorAction Stop
        $signature = Get-AuthenticodeSignature -LiteralPath $executable
    } catch { throw '[FP_TUNNEL_BINARY] 无法加载当前 PowerShell 的签名检查模块。' }
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Cloudflare') {
        throw '[FP_TUNNEL_BINARY] cloudflared 未通过 Cloudflare 签名检查。'
    }
    $log = Join-Path $instance ('cloudflared-' + [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmssfff') + '.log')
    $outLog = $log + '.out'
    $oldHttp = $env:HTTP_PROXY
    $oldHttps = $env:HTTPS_PROXY
    $oldNoProxy = $env:NO_PROXY
    try {
        if ($Proxy) { $env:HTTP_PROXY = $Proxy.AbsoluteUri; $env:HTTPS_PROXY = $Proxy.AbsoluteUri }
        $env:NO_PROXY = 'localhost,127.0.0.1,::1'
        $tunnel = Start-Process -FilePath $executable -ArgumentList $clientArgs -WorkingDirectory $directory -WindowStyle Hidden -PassThru -RedirectStandardError $log -RedirectStandardOutput $outLog
    } finally {
        $env:HTTP_PROXY = $oldHttp
        $env:HTTPS_PROXY = $oldHttps
        $env:NO_PROXY = $oldNoProxy
    }
    $record = [ordered]@{
        chat = $ChatId; workingDirectory = $directory; executable = $executable; command = "$executable " + ($clientArgs -join ' ')
        pid = $tunnel.Id; created = $tunnel.StartTime.ToUniversalTime().ToString('o')
        origin = $origin; originPid = $service.pid; originCreated = $service.created; url = $null
        status = 'starting'; log = $log; ports = @()
    }
    Write-State $record
    try {
        $deadline = [DateTime]::UtcNow.AddSeconds(90)
        do {
            if ($tunnel.HasExited) {
                $tail = (Get-Content -LiteralPath $log -Tail 24 -ErrorAction SilentlyContinue) -join ' '
                if ($tail -match "(?i)couldn't (?:find|resolve) SRV record|lookup [^ ]*argotunnel\.com[^ ]*: (?:no such host|dnsquery:)") {
                    throw "[FP_TUNNEL_DNS] 无法解析 Cloudflare 隧道服务，请检查 $log"
                }
                throw "[FP_TUNNEL_EXIT] cloudflared 已退出，请检查 $log"
            }
            $output = (Get-Content -LiteralPath $log -Raw -ErrorAction SilentlyContinue)
            if ($output -match 'https://[a-z0-9-]+\.trycloudflare\.com\b') { $record.url = $Matches[0] }
            if ($record.url -and $output -match 'Registered tunnel connection' -and (Test-Callbacks $record.url)) {
                [void](Assert-Origin)
                $record.status = 'ready'
                $record.checkedAt = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
                $record.ports = @(Get-NetTCPConnection -OwningProcess $tunnel.Id -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort -Unique)
                Write-State $record
                $record.url
                return
            }
            Start-Sleep -Milliseconds 800
        } while ([DateTime]::UtcNow -lt $deadline)
        throw "[FP_TUNNEL_TIMEOUT] 公网四个回调未在等待时间内全部通过核验，请检查 $log"
    } catch {
        if (-not $tunnel.HasExited) { $tunnel.Kill(); $tunnel.WaitForExit(5000) | Out-Null }
        $record.status = 'failed'; Write-State $record
        throw
    }
} finally {
    $lock.Dispose()
}
