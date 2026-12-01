<#
.SYNOPSIS
    Join this Windows 10/11 machine to the Ghost Bus as a worker host.

.DESCRIPTION
    Run from the unpacked join bundle (the folder that contains join.json):

        powershell -ExecutionPolicy Bypass -File .\windows\Join-GhostBus.ps1 [-InstallMissing] [-NoRunner] [-NoLlm] [-NoAutostart]

    1. Checks prerequisites: Python 3.8+, OpenSSH client, Git (optional: Ollama for the free local-LLM worker).
       With -InstallMissing, missing Python/Git/Ollama are installed per-user via winget.
    2. Hands over to ghost-setup.py (shared with Linux): installs the `ghost` client in %USERPROFILE%\.ghost,
       pins the bus host key, creates an SSH key for approval on the bus host, verifies the connection,
       writes runner.json and registers the runners as logon tasks.

    Compatible with Windows PowerShell 5.1 and PowerShell 7. Runs as a normal user (no admin needed),
    except installing the OpenSSH client if it is missing.
#>
[CmdletBinding()]
param(
    [switch]$InstallMissing,
    [switch]$NoRunner,
    [switch]$NoLlm,
    [switch]$NoAutostart,
    [switch]$NoWait
)
$ErrorActionPreference = 'Stop'
$Bundle = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path (Join-Path $Bundle 'join.json'))) {
    throw "join.json not found in $Bundle. Run this script from the unpacked join bundle."
}
Get-ChildItem -Path $Bundle -Recurse -File | Unblock-File -ErrorAction SilentlyContinue

function Update-SessionPath {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

function Install-WithWinget([string]$Id, [string]$What) {
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw "$What is missing and winget is not available. Please install $What manually."
    }
    Write-Host "Installing $What via winget ($Id) ..."
    & winget.exe install -e --id $Id --scope user --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        & winget.exe install -e --id $Id --accept-package-agreements --accept-source-agreements
    }
    Update-SessionPath
}

function Invoke-PyProbe([string]$Exe, [string[]]$Pre) {
    # Windows PowerShell 5.1 turns native stderr into terminating errors under 'Stop': probe defensively.
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $p = & $Exe @Pre -c "import sys; print(sys.executable) if sys.version_info >= (3, 8) else sys.exit(1)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $p) { return ($p | Select-Object -First 1).ToString().Trim() }
    } catch { }
    finally { $ErrorActionPreference = $old }
    return $null
}

function Find-Python {
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        $p = Invoke-PyProbe 'py.exe' @('-3')
        if ($p) { return $p }
    }
    foreach ($name in @('python.exe', 'python3.exe')) {
        $c = Get-Command $name -ErrorAction SilentlyContinue
        if ($c -and ($c.Source -notlike '*\WindowsApps\*')) {      # skip the Microsoft Store alias stub
            $p = Invoke-PyProbe $c.Source @()
            if ($p) { return $p }
        }
    }
    $local = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($local) { return $local.FullName }
    return $null
}

Write-Host "== Ghost Bus join: checking prerequisites"

# Python
$python = Find-Python
if (-not $python -and $InstallMissing) {
    Install-WithWinget 'Python.Python.3.12' 'Python 3'
    $python = Find-Python
}
if (-not $python) {
    Write-Host "Python 3.8+ not found. Install it (winget install -e --id Python.Python.3.12) or re-run with -InstallMissing."
    exit 1
}
Write-Host "  OK   Python: $python"

# OpenSSH client (built into Windows 10/11 as an optional feature)
if (-not (Get-Command ssh.exe -ErrorAction SilentlyContinue)) {
    Write-Host "  FAIL OpenSSH client missing. Enable it: Settings > System > Optional features > OpenSSH Client"
    Write-Host "       or in an admin PowerShell: Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0"
    exit 1
}
Write-Host "  OK   OpenSSH client: $((Get-Command ssh.exe).Source)"

# Git (needed for tasks that build/test a commit)
if (-not (Get-Command git.exe -ErrorAction SilentlyContinue) -and $InstallMissing) {
    Install-WithWinget 'Git.Git' 'Git'
}
if (Get-Command git.exe -ErrorAction SilentlyContinue) {
    Write-Host "  OK   Git: $((Get-Command git.exe).Source)"
} else {
    Write-Host "  WARN Git not found: tasks with --sha will fail. Install: winget install -e --id Git.Git"
}

# Ollama (optional, free local LLM)
if (-not $NoLlm) {
    if (-not (Get-Command ollama.exe -ErrorAction SilentlyContinue) -and $InstallMissing) {
        Install-WithWinget 'Ollama.Ollama' 'Ollama'
    }
    $ollamaUp = $false
    try {
        $tags = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3
        $ollamaUp = $true
        $models = @($tags.models | ForEach-Object { $_.name })
        if ($models.Count -gt 0) {
            Write-Host "  OK   Ollama models: $($models -join ', ')"
        } else {
            Write-Host "  WARN Ollama runs but has no model. Example: ollama pull qwen2.5:7b-instruct  (then re-run)"
        }
    } catch { }
    if (-not $ollamaUp) {
        Write-Host "  INFO No local LLM on 127.0.0.1:11434 (optional). For the free -llm worker:"
        Write-Host "       winget install -e --id Ollama.Ollama ; ollama pull qwen2.5:7b-instruct ; then re-run this script."
    }
}

$setupArgs = @()
if ($NoRunner) { $setupArgs += '--no-runner' }
if ($NoLlm) { $setupArgs += '--no-llm' }
if ($NoAutostart) { $setupArgs += '--no-autostart' }
if ($NoWait) { $setupArgs += '--no-wait' }

& $python (Join-Path $Bundle 'ghost-setup.py') @setupArgs
exit $LASTEXITCODE
