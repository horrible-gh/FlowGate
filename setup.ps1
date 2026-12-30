<#
.SYNOPSIS
    FlowGate setup for Windows — the PowerShell counterpart of setup.sh.

.DESCRIPTION
    Asks nothing by default, like setup.sh:
      venv + dependencies -> client and help site build -> run.bat -> start server\stg.py in a
      new window -> print the install URL. Settings are then made in the browser.
      run.bat starts server\stg.py, so the port saved in the browser applies.

    -Cli keeps the old terminal flow (prompts for DB, CORS origin, admin, AI, voice).

    An unattended run (-DbType / -AdminUsername / -AdminPassword, or the matching
    $env:DB_TYPE / FLOWGATE_ADMIN_*) writes server\.env with INSTALL_LOCK=true,
    creates the admin and skips the install screen:

      .\setup.ps1 -DbType postgres -DbHost db -DbUser flowgate -DbPassword secret `
                  -DbDatabase flowgate -AllowedOrigin https://flowgate.example.com `
                  -AdminUsername admin -AdminPassword secret

    The server prepares the database on first boot. Re-runs are
    safe: keys are only generated when empty, and an existing admin is skipped.

.EXAMPLE
    .\setup.ps1
    Install, then finish setup in the browser.

.EXAMPLE
    .\setup.ps1 -Cli
    Terminal flow with prompts.
#>
# Windows PowerShell 5.1 (the Windows default shell) and PowerShell 7.x both work.
#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('sqlite3', 'sqlite', 'local', 'mysql', 'postgres')]
    [string]$DbType = 'sqlite3',
    [string]$DbHost,
    [int]$DbPort,
    [string]$DbUser,
    [string]$DbPassword,
    [string]$DbDatabase,
    [string]$DbSchema,
    [int]$Port = 8089,
    [string]$BindHost = '0.0.0.0',
    # CORS origin. Left empty, -Cli asks; blank blocks cross-origin (0273 NR0003 P2-1).
    [string]$AllowedOrigin,
    # First admin. Supplying both makes the bootstrap unattended; mirrors the
    # FLOWGATE_ADMIN_* variables docker-compose.yml already uses.
    [string]$AdminUsername,
    [string]$AdminPassword,
    [string]$AdminEmail,
    [switch]$Start,  # start the server in this window after setup
    [switch]$Cli     # old terminal flow with prompts
)

$ErrorActionPreference = 'Stop'

# Read-Host only with -Cli in an interactive session.
$Interactive = $Cli -and [Environment]::UserInteractive

# $Configure: write server\.env here (-Cli or preset values); otherwise the
# browser install screen does it.
$Configure = $Cli -or $PSBoundParameters.ContainsKey('DbType') -or $AdminUsername -or $AdminPassword -or
    $env:DB_TYPE -or $env:FLOWGATE_ADMIN_USERNAME -or $env:FLOWGATE_ADMIN_PASSWORD

# Parameters fall back to the environment so an unattended run can supply
# everything the same way setup.sh does.
if (-not $AdminUsername) { $AdminUsername = $env:FLOWGATE_ADMIN_USERNAME }
if (-not $AdminPassword) { $AdminPassword = $env:FLOWGATE_ADMIN_PASSWORD }
if (-not $AdminEmail)    { $AdminEmail    = $env:FLOWGATE_ADMIN_EMAIL }
if (-not $AllowedOrigin) { $AllowedOrigin = $env:ALLOWED_ORIGIN }

# 0273 NR0003 §5-1: -DbType has a default, so "not supplied" is only detectable
# via PSBoundParameters. Without this the engine was chosen silently and the
# operator was never offered the DB selection R0001 asked for.
if (-not $PSBoundParameters.ContainsKey('DbType')) {
    if ($env:DB_TYPE) {
        $DbType = $env:DB_TYPE
    } elseif ($Interactive) {
        Write-Host 'Which database should FlowGate use?'
        Write-Host '  sqlite3   file-backed, no external server (default)'
        Write-Host '  mysql     MySQL / MariaDB'
        Write-Host '  postgres  PostgreSQL'
        $answer = Read-Host 'DB type (default sqlite3)'
        if ($answer) { $DbType = $answer }
    }
    if ($DbType -notin @('sqlite3', 'sqlite', 'local', 'mysql', 'postgres')) {
        throw "Unsupported DB_TYPE='$DbType' (use sqlite3, mysql, or postgres)."
    }
}

$Root        = Split-Path -Parent $MyInvocation.MyCommand.Path
$StorageDir  = Join-Path $Root 'storage'
$EnvFile     = Join-Path $Root 'server\.env'
$EnvSample   = Join-Path $Root 'server\.env.sample'
$StartupEnv  = Join-Path $Root 'server\.env.startup'
$Venv        = Join-Path $Root '.venv'
$VenvPython  = Join-Path $Venv 'Scripts\python.exe'

# ── helpers ──────────────────────────────────────────────────────────────────

# Resolve a python launcher: prefer the Windows 'py' launcher, then 'python'.
function Get-BasePython {
    foreach ($cmd in @('py', 'python')) {
        $c = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($c) { return $c.Source }
    }
    throw "Python not found on PATH. Install Python 3 (python.org) and re-run."
}

# Read .env as a list of lines, preserving order; written back without a BOM so
# pydantic / dotenv parse it cleanly (Windows PowerShell utf8 would add a BOM).
function Set-EnvVar([string]$Key, [string]$Value) {
    $lines = @()
    if (Test-Path $EnvFile) { $lines = [System.IO.File]::ReadAllLines($EnvFile) }
    $out = New-Object System.Collections.Generic.List[string]
    $found = $false
    foreach ($line in $lines) {
        if ($line -match "^$([regex]::Escape($Key))=") {
            $out.Add("$Key=$Value"); $found = $true
        } else {
            $out.Add($line)
        }
    }
    if (-not $found) { $out.Add("$Key=$Value") }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($EnvFile, $out, $utf8NoBom)
}

function Remove-EnvVar([string]$Key) {
    if (-not (Test-Path $EnvFile)) { return }
    $lines = [System.IO.File]::ReadAllLines($EnvFile) |
        Where-Object { $_ -notmatch "^$([regex]::Escape($Key))=" }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($EnvFile, $lines, $utf8NoBom)
}

function Test-EnvSet([string]$Key) {
    if (-not (Test-Path $EnvFile)) { return $false }
    return [bool](Select-String -Path $EnvFile -Pattern "^$([regex]::Escape($Key))=.+" -Quiet)
}

# Generate a hex secret using the venv python (always present by this point).
function New-Secret { & $VenvPython -c 'import secrets; print(secrets.token_hex(32))' }

# base64-encoded 32-byte key — the form the AES-GCM helpers (TOTP, git creds) expect.
function New-B64Key { & $VenvPython -c 'import os,base64; print(base64.b64encode(os.urandom(32)).decode())' }

# A key as server\stg.py ends up with it: the first of $Files that has the key wins
# (server\.env.startup from startup_env, then server\.env); an empty value means
# stg.py's own default ($StgDefault); $Default when no file has the key.
function Get-ServerSetting([string]$Key, [string]$Default, [string]$StgDefault, [string[]]$Files) {
    foreach ($file in $Files) {
        if (-not (Test-Path $file)) { continue }
        $line = [System.IO.File]::ReadAllLines($file) | Where-Object { $_ -match "^$([regex]::Escape($Key))=" } | Select-Object -Last 1
        if ($null -ne $line) {
            $value = $line.Substring($Key.Length + 1).Trim().Trim('"').Trim("'")
            if ($value) { return $value } else { return $StgDefault }
        }
    }
    return $Default
}

function Get-UrlHost([string]$BindAddress) {
    if ($BindAddress -in '0.0.0.0', '::', '') { return 'localhost' }
    return $BindAddress
}

# No service registration on Windows: print how to run run.bat in the background.
# FLOWGATE_SERVICE_MANAGED=1 tells the server NSSM restarts it (restart button).
function Write-ServiceHint {
    Write-Host "  - Background service (NSSM):  nssm install FlowGate `"$Root\run.bat`""
    Write-Host "                                nssm set FlowGate AppEnvironmentExtra FLOWGATE_SERVICE_MANAGED=1"
    Write-Host '    or a Task Scheduler "At startup" task (no auto-restart).'
}

# ── server: venv + dependencies ──────────────────────────────────────────────
Write-Host '==> Server: venv + dependencies'
# Remove any stale inner venv (parity with setup.sh: keeps uvicorn's reload
# watcher from crawling the venv tree).
if (Test-Path (Join-Path $Root 'server\.venv')) { Remove-Item -Recurse -Force (Join-Path $Root 'server\.venv') }
if (-not (Test-Path $VenvPython)) {
    $basePython = Get-BasePython
    & $basePython -m venv $Venv
}
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -r (Join-Path $Root 'server\requirements.txt')

# ── client: build -> client_gui\dist ─────────────────────────────────────────
# flowgate.v02gui.0024: client_gui is the only client, so a preset install stops on a failed
# build. The install screen is a standalone page (D3), so the default run goes on.
Write-Host '==> Client: build -> client_gui\dist'
$clientGuiDir = Join-Path $Root 'client_gui'
# Highest-precedence Vite env file — overrides the dev client_gui\.env at build time
# so the build uses a same-origin /flowgate base (mirrors client_gui\build.sh).
$apiBase = '/flowgate'
$prodEnv = "# Generated by setup.ps1 - do not edit. Sets the API base for the built client.`nVITE_API_BASE_URL=$apiBase`n"
[System.IO.File]::WriteAllText((Join-Path $clientGuiDir '.env.production.local'), $prodEnv, (New-Object System.Text.UTF8Encoding($false)))
Push-Location $clientGuiDir
try {
    & npm install
    if ($LASTEXITCODE -ne 0) { throw "npm install failed ($LASTEXITCODE)" }
    & npm run build
    if ($LASTEXITCODE -ne 0) { throw "npm run build failed ($LASTEXITCODE)" }
} catch {
    if ($Configure) { throw }
    Write-Host "[!] Client build failed ($_). The install screen still starts;"
    Write-Host '    fix the build before finishing setup (run.bat rebuilds the client at every start).'
} finally {
    Pop-Location
}

# ── help site: build -> manual\dist ──────────────────────────────────────────
# A failed build never stops the setup: only the help pages are missing.
Write-Host '==> Help site: build -> manual\dist'
Push-Location (Join-Path $Root 'manual')
try {
    & npm ci --include=dev
    if ($LASTEXITCODE -ne 0) { throw "npm ci failed ($LASTEXITCODE)" }
    & npm run build
    if ($LASTEXITCODE -ne 0) { throw "npm run build failed ($LASTEXITCODE)" }
} catch {
    Write-Host "[!] Help site build failed ($_). Setup goes on without it."
} finally {
    Pop-Location
}

# ── run.bat launcher ───────────────────────────────────────────────────────
Write-Host '==> Launcher: run.bat'
# Sets the storage dir env var and starts server\stg.py, like the Linux unit: stg.py
# reads the port and bind address from server\.env (so a port changed in the install
# screen applies) and shows the install screen until setup is finished. The
# FLOWGATE_PORT / FLOWGATE_BIND_HOST of the calling shell are cleared for the same
# reason. stg.py passes timeout_graceful_shutdown=3 to uvicorn: uvicorn's default
# is an UNBOUNDED wait, so Ctrl+C / a Windows shutdown hangs on any in-flight
# request - in practice an open SSE stream (group 0102 R0001). The REM line keeps
# that visible in the emitted launcher.
$runBat = @"
@echo off
REM Generated by setup.ps1 - starts the FlowGate server (server\stg.py).
REM stg.py runs uvicorn with --timeout-graceful-shutdown 3 (timeout_graceful_shutdown=3).
setlocal
set "FLOWGATE_STORAGE_DIR=$StorageDir"
set "FLOWGATE_PORT="
set "FLOWGATE_BIND_HOST="

REM Build the client so server serves the latest client_gui/dist. A failed build
REM starts on the previous dist (the install screen does not need it).
cd /d "%~dp0client_gui"
call npm run build || echo [!] Client build failed - starting on the previous client_gui\dist.

REM Build the help site; a failed build keeps the previous one.
cd /d "%~dp0manual"
call npm run build || echo [!] Help site build failed - starting on the previous manual\dist.

cd /d "%~dp0server"
"$VenvPython" stg.py
"@
# .bat files MUST use CRLF: cmd.exe seeks by byte offset assuming 2-byte line
# endings, so LF-only files drift and execute mid-line fragments (e.g. a stray
# 'M' from "REM"/"-m"). Normalize regardless of how this .ps1 is saved.
$runBat = $runBat -replace "`r?`n", "`r`n"
[System.IO.File]::WriteAllText((Join-Path $Root 'run.bat'), $runBat, (New-Object System.Text.UTF8Encoding($false)))

# ── default: no questions; settings are made in the browser ──────────────────
if (-not $Configure) {
    New-Item -ItemType Directory -Force -Path $StorageDir | Out-Null
    if ((Test-Path $EnvFile) -and (Select-String -Path $EnvFile -Pattern '^INSTALL_LOCK=true$' -Quiet)) {
        $urlHost = Get-UrlHost (Get-ServerSetting 'FLOWGATE_BIND_HOST' '0.0.0.0' '0.0.0.0' @($StartupEnv, $EnvFile))
        $urlPort = Get-ServerSetting 'FLOWGATE_PORT' '8089' '8089' @($StartupEnv, $EnvFile)
        Write-Host "[i] Already installed. Start run.bat, then open http://${urlHost}:$urlPort/flowgate"
        exit 0
    }
    Write-Host '==> Starting the install screen (new window)'
    # server\stg.py starts the install app while .env is missing (F143-2), which
    # writes a fresh token at every start: wait for one newer than $since.
    $since = Get-Date
    # -Port / -BindHost apply to this install screen only; server\.env.startup still
    # wins inside stg.py, so the printed URL follows the same order.
    $env:FLOWGATE_STORAGE_DIR = $StorageDir
    $env:FLOWGATE_PORT = "$Port"
    $env:FLOWGATE_BIND_HOST = $BindHost
    Start-Process -FilePath $VenvPython -ArgumentList 'stg.py' -WorkingDirectory (Join-Path $Root 'server') | Out-Null
    # Do not leave them in this session: run.bat started from here must read server\.env.
    Remove-Item Env:FLOWGATE_PORT, Env:FLOWGATE_BIND_HOST -ErrorAction SilentlyContinue
    $urlHost = Get-UrlHost (Get-ServerSetting 'FLOWGATE_BIND_HOST' $BindHost '0.0.0.0' @($StartupEnv))
    $urlPort = Get-ServerSetting 'FLOWGATE_PORT' "$Port" '8089' @($StartupEnv)
    $token = $null
    foreach ($n in 1..120) {
        foreach ($f in @((Join-Path $StorageDir '.install_token'), (Join-Path $Root 'server\.install_token'))) {
            if ((Test-Path $f) -and (Get-Item $f).LastWriteTime -ge $since) {
                $token = ([System.IO.File]::ReadAllLines($f) | Select-Object -First 1)
                if ($token) { break }
            }
        }
        if ($token) { break }
        Start-Sleep -Seconds 1
    }
    if (-not $token) {
        Write-Host '[!] The install screen did not start. Check the server window.'
        exit 1
    }
    Write-Host "[i] Install: http://${urlHost}:$urlPort/flowgate/install?token=$token"
    Write-Host '    When the install screen asks for a restart, close the server window and start'
    Write-Host '    run.bat (it uses the port saved in the install screen).'
    Write-ServiceHint
    exit 0
}

# ── server: .env ─────────────────────────────────────────────────────────────
Write-Host "==> Server: .env (DB_TYPE=$DbType)"
if (-not (Test-Path $EnvFile)) { Copy-Item $EnvSample $EnvFile }
New-Item -ItemType Directory -Force -Path $StorageDir | Out-Null
Set-EnvVar 'CONTEXT' '/flowgate'
Set-EnvVar 'DB_TYPE' $DbType

switch ($DbType) {
    { $_ -in 'sqlite3', 'sqlite', 'local' } {
        # File-backed DB — no external server needed.
        Set-EnvVar 'DB_PATH' (Join-Path $StorageDir 'flowgate.db')
    }
    { $_ -in 'mysql', 'postgres' } {
        # Networked DB — fill from parameters; with -Cli, prompt for anything left
        # unset, otherwise use the default.
        if (-not $DbHost -and $Interactive)     { $DbHost = Read-Host 'DB host (default 127.0.0.1)' }
        if (-not $DbHost)                       { $DbHost = '127.0.0.1' }
        $def = if ($DbType -eq 'postgres') { 5432 } else { 3306 }
        if (-not $DbPort -and $Interactive)     { $i = Read-Host "DB port (default $def)"; if ($i) { $DbPort = [int]$i } }
        if (-not $DbPort)                       { $DbPort = $def }
        if (-not $DbUser -and $Interactive)     { $DbUser = Read-Host 'DB user (default flowgate)' }
        if (-not $DbUser)                       { $DbUser = 'flowgate' }
        if (-not $DbDatabase -and $Interactive) { $DbDatabase = Read-Host 'DB name (default flowgate)' }
        if (-not $DbDatabase)                   { $DbDatabase = 'flowgate' }
        if (-not $DbSchema)   { $DbSchema = if ($DbType -eq 'postgres') { 'public' } else { '' } }
        if (-not $DbPassword -and $Interactive) {
            $sec = Read-Host 'DB password' -AsSecureString
            $DbPassword = [System.Net.NetworkCredential]::new('', $sec).Password
        }
        Set-EnvVar 'DB_HOST'     $DbHost
        Set-EnvVar 'DB_PORT'     "$DbPort"
        Set-EnvVar 'DB_USER'     $DbUser
        Set-EnvVar 'DB_PASSWORD' $DbPassword
        Set-EnvVar 'DB_DATABASE' $DbDatabase
        Set-EnvVar 'DB_SCHEMA'   $DbSchema
    }
}

# FLOWGATE_STORAGE_DIR is NOT a Settings field (pydantic extra_forbidden). It is
# injected as an OS env var by run.bat instead of living in .env.
Remove-EnvVar 'FLOWGATE_STORAGE_DIR'

# Generate a SECRET_KEY / token pepper only when empty — don't rotate on re-runs.
if (-not (Test-EnvSet 'SECRET_KEY')) { Set-EnvVar 'SECRET_KEY' (New-Secret) }
if (-not (Test-EnvSet 'FLOWGATE_TOKEN_PEPPER_v1')) {
    Set-EnvVar 'FLOWGATE_TOKEN_PEPPER_v1' (New-Secret)
    Set-EnvVar 'FLOWGATE_TOKEN_PEPPER_ACTIVE_ID' 'v1'
}
# TOTP secret encryption key (0273 NR0003 P1-3) — absent from every install path
# until now. The server boots without it; the failure surfaces later as a
# RuntimeError on the first 2FA enrolment. Rotating orphans stored secrets, so
# generate once, exactly like the pepper above.
if (-not (Test-EnvSet 'FLOWGATE_TOTP_ENCRYPT_KEY')) {
    Set-EnvVar 'FLOWGATE_TOTP_ENCRYPT_KEY' (New-B64Key)
}
# Git credential encryption key (P2-2) — the container entrypoint generates this,
# host installs left it blank and fell back to a plaintext key file.
if (-not (Test-EnvSet 'FLOWGATE_GIT_ENCRYPT_KEY')) {
    Set-EnvVar 'FLOWGATE_GIT_ENCRYPT_KEY' (New-B64Key)
}
# AI provider API key encryption (0371 NR0007 3) -- ai_providers.api_key is now
# stored encrypted and this key reads it back. Generate once: rotating it orphans
# every stored provider key, so back it up together with the DB.
if (-not (Test-EnvSet 'FLOWGATE_AI_ENCRYPT_KEY')) {
    Set-EnvVar 'FLOWGATE_AI_ENCRYPT_KEY' (New-B64Key)
}
# Agent Registry pepper (0078 T0004) -- every Agent enrollment token and credential
# is stored as an HMAC keyed by it; no install path created it, so token issue
# answered 503 on every fresh install. Generate once, never rotate -- and only when
# no Agent is registered yet: a credential stored under a lost original pepper never
# matches a new one, so in that case the original has to be restored by hand.
if (-not (Test-EnvSet 'FLOWGATE_AGENT_PEPPER')) {
    # try/catch: with $ErrorActionPreference = 'Stop', PowerShell 7.4+ may turn the
    # helper's non-zero "do not generate" exit into a terminating error.
    $pepperCheck = 2
    try {
        & $VenvPython (Join-Path $Root 'server\check_agent_pepper.py') --quiet
        $pepperCheck = $LASTEXITCODE
    } catch {
        $pepperCheck = if ($LASTEXITCODE) { $LASTEXITCODE } else { 2 }
    }
    if ($pepperCheck -eq 0) {
        Set-EnvVar 'FLOWGATE_AGENT_PEPPER' (New-Secret)
        Write-Host "[i] Generated FLOWGATE_AGENT_PEPPER in $EnvFile (back it up; never change it)."
    } else {
        Write-Host '[!] FLOWGATE_AGENT_PEPPER was NOT generated (reason above). Agent token issue,'
        Write-Host "    enrollment and heartbeat answer 503 until it is set in $EnvFile and the server restarts."
    }
}

# Listen address — recorded in .env so server\stg.py and run.bat agree (P1-2).
Set-EnvVar 'FLOWGATE_PORT' "$Port"
Set-EnvVar 'FLOWGATE_BIND_HOST' $BindHost

# CORS (P2-1, hardened 0371 NR0007 §2). A blank ALLOWED_ORIGIN now fails closed --
# no cross-origin browser request is allowed until an operator opts in.
if (-not $AllowedOrigin -and $Interactive) {
    Write-Host ''
    Write-Host 'Service URL browsers will load FlowGate from (used as the CORS origin).'
    Write-Host 'Example: https://flowgate.example.com   - leave blank to block all cross-origin requests.'
    $AllowedOrigin = Read-Host 'Service URL'
}
if ($AllowedOrigin) {
    Set-EnvVar 'ALLOWED_ORIGIN' $AllowedOrigin
} else {
    Set-EnvVar 'ALLOWED_ORIGIN' ''
    Write-Host '[i] ALLOWED_ORIGIN is unset - cross-origin browser requests are blocked.'
    Write-Host "    The installed client is same-origin and unaffected. Set ALLOWED_ORIGIN in $EnvFile"
    Write-Host "    to your service URL to allow a separately-hosted client, or to '*' to allow any origin."
}

# Configured here, so server\stg.py starts the main app, not the install screen.
Set-EnvVar 'INSTALL_LOCK' 'true'

# ── admin account (every engine) ─────────────────────────────────────────────
Write-Host '==> Admin account'
# 0273 NR0003 P1-1: this used to run for sqlite only, because create_dev_user.py
# opened the DB with `import sqlite3`. A completed -DbType postgres install
# therefore had no account that could log in. Both that script and
# check_db_ready.py are engine-neutral now (server\db_bootstrap.py).
$isSqlite = $DbType -in 'sqlite3', 'sqlite', 'local'
# Storage dir goes in this scope rather than a Start-Process parameter: the
# -Environment parameter is PowerShell 7.4+ only and hard-fails on Windows
# PowerShell 5.1. Child processes inherit it, and create_dev_user.py below
# needs it too, whether or not we boot the server here.
$env:FLOWGATE_STORAGE_DIR = $StorageDir
$readyCheck = Join-Path $Root 'server\check_db_ready.py'
# Readiness is "the DB has the version of the code", NOT "the DB answers":
# flowgate.db exists the instant the server connects, and a networked engine
# accepts connections long before the DB holds the __SYSTEM__ project and the
# role rows — create_dev_user.py then died on a FOREIGN KEY violation.
# --db is SQLite-only; the networked engines are located via the DB_* keys the
# script reads from server\.env.
$readyArgs = @()
if ($isSqlite) { $readyArgs += @('--db', (Join-Path $StorageDir 'flowgate.db')) }

& $VenvPython $readyCheck @readyArgs --quiet
$dbReady = ($LASTEXITCODE -eq 0)
if (-not $dbReady) {
    # Covers a first install and a re-run after this step failed partway, which
    # leaves a DB that exists but is only half migrated.
    Write-Host '    Booting the server once to apply DB migrations...'
    $proc = Start-Process -FilePath $VenvPython `
        -ArgumentList @('-m', 'uvicorn', 'routers.main:app', '--host', '127.0.0.1', '--port', "$Port",
                        '--timeout-graceful-shutdown', '3') `
        -WorkingDirectory (Join-Path $Root 'server') `
        -PassThru -WindowStyle Hidden
    # Applying the full migration set takes appreciably longer than the 30s the
    # old file-existence probe needed; poll until it actually finishes.
    & $VenvPython $readyCheck @readyArgs --wait 300
    $dbReady = ($LASTEXITCODE -eq 0)
    # Windows has no clean SIGTERM for a hidden console process, but by here the
    # migrations have either committed or timed out, so nothing that the admin
    # bootstrap depends on is lost by force-stopping.
    if ($proc -and -not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
}
if ($dbReady) {
    $adminUser = $AdminUsername
    $adminPw   = $AdminPassword
    if (-not $adminUser -and $Interactive) { $adminUser = Read-Host 'Admin username (default admin)' }
    if (-not $adminUser) { $adminUser = 'admin' }
    if (-not $adminPw -and $Interactive) {
        while (-not $adminPw) {
            $sec = Read-Host 'Admin password' -AsSecureString
            $adminPw = [System.Net.NetworkCredential]::new('', $sec).Password
        }
    }
    # The email was hardcoded to <username>@flowgate.local; make it overridable.
    $adminMail = if ($AdminEmail) { $AdminEmail } else { "$adminUser@flowgate.local" }
    if (-not $adminPw) {
        Write-Host '[!] No admin password given (use -AdminPassword / $env:FLOWGATE_ADMIN_PASSWORD for unattended installs).'
        Write-Host "    `"$VenvPython`" server\create_dev_user.py --username admin --email admin@flowgate.local --password <pw> --admin"
    } else {
        # Skips automatically if the account already exists (re-run safe).
        & $VenvPython (Join-Path $Root 'server\create_dev_user.py') `
            --username $adminUser `
            --email $adminMail `
            --password $adminPw `
            --admin
    }

    # ── AI provider (0292 T0003) ─────────────────────────────────────────────
    # An install used to finish with an EMPTY ai_providers table, so nothing
    # AI-driven worked until someone found the settings screen — and the omission
    # only showed up later as a run dying with "all_providers_failed".
    #
    # Deliberately just y/n here. Which provider, which command and which key are
    # all asked by seed_ai_provider.py, so the prompts exist once instead of once
    # per shell, and adding a provider kind never touches this file (CH0002).
    Write-Host '==> AI provider'
    $seedAi = $false
    if ($env:FLOWGATE_AI_KIND -or $env:FLOWGATE_AI_EXEC_TYPE -or $env:FLOWGATE_AI_CLI_COMMAND) {
        # Preset for an unattended install — seed without asking, mirroring how
        # $env:FLOWGATE_ADMIN_* skips the admin prompts above.
        $seedAi = $true
    } elseif ($Interactive) {
        $seedAi = (Read-Host 'Register an AI provider now? (y/N)') -match '^[Yy]'
    }
    if ($seedAi) {
        # Skips a provider that is already registered (re-run safe), and a failed
        # probe must not fail the install — the provider is stored either way.
        # try/catch is setup.sh's `|| true`: with $ErrorActionPreference = 'Stop',
        # PowerShell 7.4+ turns a non-zero native exit into a terminating error.
        try { & $VenvPython (Join-Path $Root 'server\seed_ai_provider.py') }
        catch { Write-Host "[!] AI provider setup did not complete: $_" }
    } else {
        Write-Host '    Skipped. Register one whenever you like — this runs exactly the'
        Write-Host '    step that was just declined:'
        Write-Host "    $Root\setup-ai.ps1"
    }
} else {
    Write-Host '[!] DB migrations did not finish — create the admin account manually later'
    Write-Host '    (start the server, let it finish migrating, then run):'
    Write-Host "    `"$VenvPython`" server\create_dev_user.py --username admin --email admin@flowgate.local --password <pw> --admin"
    Write-Host '    ...and register an AI provider with:'
    Write-Host "    $Root\setup-ai.ps1"
}

if ($Interactive -and $dbReady) {
    if ((Read-Host '음성 입력도 설치할까요? (y/N)') -match '^[Yy]') {
        try { & $VenvPython (Join-Path $Root 'server\setup_voice.py') }
        catch { Write-Host "[!] Voice setup did not complete: $_" }
    }
}

# (web terminal: pywinpty comes from server\requirements.txt; no separate step)

# ── done ─────────────────────────────────────────────────────────────────────
Write-Host ''
Write-Host '──────────────────────────────────────────────────────────────'
Write-Host @"

Done. Start FlowGate with:

  run.bat                 (or: .\.venv\Scripts\python -m uvicorn routers.main:app --host 0.0.0.0 --port $Port --timeout-graceful-shutdown 3  from server\)

  Open:     http://localhost:$Port
  Listen:   ${BindHost}:$Port
  DB:       $DbType (the server prepares the schema on first boot)
  CORS:     $(if ($AllowedOrigin) { $AllowedOrigin } else { '(blocked; same-origin only)' })
  Storage:  $StorageDir

Notes:
  - Rebuild the client after FE changes:  cd client_gui; npm run build
  - For outbound/external token links, rebuild the client with an absolute base:
      cd client_gui; `$env:VITE_API_BASE_URL='https://<public-host>/flowgate'; npm run build
"@
Write-ServiceHint
Write-Host '──────────────────────────────────────────────────────────────'

if ($Start) {
    Write-Host ''
    Write-Host '==> Starting FlowGate (Ctrl+C to stop)'
    $env:FLOWGATE_STORAGE_DIR = $StorageDir
    Push-Location (Join-Path $Root 'server')
    try {
        & $VenvPython -m uvicorn routers.main:app --host $BindHost --port $Port --timeout-graceful-shutdown 3
    } finally {
        Pop-Location
    }
}
