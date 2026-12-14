<#
.SYNOPSIS
    Aegis installer / uninstaller for Windows.

.DESCRIPTION
    Sets up the Aegis local system-administration & diagnostic engine on a
    Windows host and (optionally) registers it as a Windows Service named
    "Aegis" that runs the offline daemon loop:

        <aegis>\.venv\Scripts\python.exe  <aegis>\main.py  daemon

    The script is intentionally NON-DESTRUCTIVE: it only creates Aegis's own
    virtual environment, installs Aegis's Python dependencies, optionally pulls
    the local Ollama model, and installs/removes Aegis's own service. It never
    deletes user data or touches unrelated system state.

    Installation phases (each is a clearly-commented region below):
        1. Elevation self-check (Administrator required for the service step).
        2. Locate a Python 3.10+ interpreter and create a venv at aegis\.venv.
        3. Upgrade pip and install requirements.txt.
        4. Optionally check for Ollama and pull qwen2.5-coder:7b.
        5. Register the "Aegis" Windows Service (NSSM preferred, sc.exe/
           New-Service fallback with a small launcher).
        6. Print start/stop/query guidance.

.PARAMETER Uninstall
    Stop and remove the "Aegis" Windows Service (and the generated launcher).
    Leaves the venv, config, logs and memory index untouched.

.PARAMETER SkipService
    Perform environment setup only; do not register the Windows Service.

.PARAMETER SkipOllama
    Do not check for Ollama or attempt to pull the model.

.PARAMETER PythonExe
    Explicit path to a Python 3.10+ executable to use instead of auto-detection.

.PARAMETER ServiceName
    Name of the Windows Service to create/remove. Defaults to "Aegis".

.EXAMPLE
    # Full install from an elevated PowerShell prompt
    powershell -ExecutionPolicy Bypass -File .\installer.ps1

.EXAMPLE
    # Set up the environment but skip the service and the model pull
    .\installer.ps1 -SkipService -SkipOllama

.EXAMPLE
    # Remove the Aegis service
    .\installer.ps1 -Uninstall

.NOTES
    Run from an elevated ("Run as administrator") PowerShell session so the
    service step can succeed. Environment setup (venv + pip) works unelevated.
#>

[CmdletBinding()]
param(
    [switch]$Uninstall,
    [switch]$SkipService,
    [switch]$SkipOllama,
    [string]$PythonExe,
    [string]$ServiceName = "Aegis"
)

# Fail fast on cmdlet errors. Native (exe) commands do NOT honor this, so their
# exit codes are checked explicitly via $LASTEXITCODE where it matters.
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# The Ollama model Aegis targets (must match config.yaml -> ollama.model).
$OllamaModel   = "qwen2.5-coder:7b"
$OllamaWebSite = "https://ollama.com/download"

# =============================================================================
# Console output helpers -- consistent, colorized status lines.
# =============================================================================

function Write-Section {
    param([Parameter(Mandatory)][string]$Text)
    Write-Host ""
    Write-Host "=== $Text ===" -ForegroundColor Cyan
}

function Write-Info {
    param([Parameter(Mandatory)][string]$Text)
    Write-Host "[*] $Text" -ForegroundColor Gray
}

function Write-Ok {
    param([Parameter(Mandatory)][string]$Text)
    Write-Host "[OK] $Text" -ForegroundColor Green
}

function Write-Warn {
    param([Parameter(Mandatory)][string]$Text)
    Write-Host "[!] $Text" -ForegroundColor Yellow
}

function Write-Err {
    param([Parameter(Mandatory)][string]$Text)
    Write-Host "[X] $Text" -ForegroundColor Red
}

# =============================================================================
# Path resolution -- everything is derived from the script's own location so
# the installer is location-independent (no hard-coded absolute paths).
#
#   <script>  = <aegis>\platforms\windows\installer.ps1
#   <aegis>   = two directories up from the script.
# =============================================================================

$ScriptDir = $PSScriptRoot
if (-not $ScriptDir) {
    # Fallback for older hosts where $PSScriptRoot may be empty.
    $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
}

# Resolve the aegis project root (…\platforms\windows -> …\aegis).
$AegisRoot = (Resolve-Path (Join-Path $ScriptDir "..\..")).Path

# Key paths inside the project. Join-Path keeps this separator-correct.
$RequirementsPath = Join-Path $AegisRoot "requirements.txt"
$MainPy           = Join-Path $AegisRoot "main.py"
$VenvDir          = Join-Path $AegisRoot ".venv"
$VenvPython       = Join-Path $VenvDir  "Scripts\python.exe"
$LogDir           = Join-Path $AegisRoot "logs"
$LauncherPath     = Join-Path $ScriptDir "aegis-daemon-launcher.cmd"

# =============================================================================
# Elevation check -- returns $true when running as Administrator.
# =============================================================================

function Test-Administrator {
    <#
        .SYNOPSIS
            Return $true if the current session is elevated (Administrator).
    #>
    try {
        $identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}

# =============================================================================
# Python discovery -- find a 3.10+ interpreter.
#
# We probe (in order): an explicit -PythonExe, the Windows "py" launcher with
# specific versions, then bare "python"/"python3". For each candidate we run a
# tiny script to print its version tuple and keep the first that satisfies
# >= 3.10.
# =============================================================================

function Get-PythonVersion {
    <#
        .SYNOPSIS
            Return the [version] reported by a candidate interpreter, or $null.
        .PARAMETER Exe
            The executable to invoke (e.g. "py" or "python").
        .PARAMETER BaseArgs
            Leading arguments (e.g. @("-3.12")) passed before "-c".
    #>
    param(
        [Parameter(Mandatory)][string]$Exe,
        [string[]]$BaseArgs = @()
    )
    try {
        $probe = 'import sys; print("%d.%d.%d" % sys.version_info[:3])'
        $allArgs = @()
        $allArgs += $BaseArgs
        $allArgs += @("-c", $probe)
        $out = & $Exe @allArgs 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        return [version]([string]$out).Trim()
    } catch {
        return $null
    }
}

function Find-Python {
    <#
        .SYNOPSIS
            Locate a Python 3.10+ interpreter.
        .OUTPUTS
            A PSCustomObject with Exe (string), Args (string[]), Version and a
            Display string; or $null if none is found.
    #>
    param([string]$Preferred)

    # Each candidate is @(exe, arg0, arg1, ...). The py launcher lets us request
    # specific minor versions; we try the newest first.
    $candidates = @()
    if ($Preferred) { $candidates += ,@($Preferred) }
    foreach ($v in @("3.13", "3.12", "3.11", "3.10")) {
        $candidates += ,@("py", "-$v")
    }
    $candidates += ,@("py", "-3")
    $candidates += ,@("python")
    $candidates += ,@("python3")

    foreach ($cand in $candidates) {
        $exe = $cand[0]
        $baseArgs = @()
        if ($cand.Count -gt 1) { $baseArgs = $cand[1..($cand.Count - 1)] }

        # Skip candidates whose base command isn't resolvable at all.
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }

        $ver = Get-PythonVersion -Exe $exe -BaseArgs $baseArgs
        if ($null -eq $ver) { continue }
        if ($ver.Major -gt 3 -or ($ver.Major -eq 3 -and $ver.Minor -ge 10)) {
            $display = (@($exe) + $baseArgs) -join " "
            return [PSCustomObject]@{
                Exe     = $exe
                Args    = $baseArgs
                Version = $ver
                Display = $display
            }
        }
    }
    return $null
}

# =============================================================================
# Service helpers.
# =============================================================================

function Get-AegisService {
    <#
        .SYNOPSIS
            Return the Aegis service object if it exists, otherwise $null.
    #>
    return Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
}

function Find-Nssm {
    <#
        .SYNOPSIS
            Return the path to nssm.exe if it is on PATH, otherwise $null.
        .DESCRIPTION
            NSSM (the Non-Sucking Service Manager) is the preferred supervisor:
            it wraps an arbitrary console process (our Python daemon) into a
            well-behaved Windows Service that restarts on failure and forwards
            stdout/stderr to log files. https://nssm.cc/
    #>
    $cmd = Get-Command "nssm" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Write-DaemonLauncher {
    <#
        .SYNOPSIS
            (Re)write the small .cmd launcher used by the fallback service path.
        .DESCRIPTION
            A batch launcher gives us one stable, quotable binary path to
            register and makes the exact command obvious for manual runs and
            Task Scheduler alternatives.
    #>
    $content = @"
@echo off
REM ---------------------------------------------------------------------------
REM Auto-generated by Aegis installer.ps1 -- do not edit by hand.
REM Launches the Aegis offline daemon using the project virtual environment.
REM ---------------------------------------------------------------------------
cd /d "$AegisRoot"
"$VenvPython" "$MainPy" daemon
"@
    Set-Content -Path $LauncherPath -Value $content -Encoding ASCII
    Write-Info "Wrote daemon launcher: $LauncherPath"
}

# =============================================================================
# UNINSTALL PATH -- stop and remove the service, then exit.
# =============================================================================

function Invoke-Uninstall {
    Write-Section "Uninstalling Aegis service '$ServiceName'"

    if (-not (Test-Administrator)) {
        Write-Warn "Not running as Administrator. Removing a Windows Service requires elevation."
        Write-Warn "Re-run this script from an elevated PowerShell session with -Uninstall."
    }

    $svc = Get-AegisService
    if (-not $svc) {
        Write-Info "Service '$ServiceName' is not installed. Nothing to remove."
    } else {
        # Stop the service if it is running (ignore 'already stopped').
        if ($svc.Status -ne "Stopped") {
            Write-Info "Stopping service '$ServiceName'..."
            try {
                Stop-Service -Name $ServiceName -Force -ErrorAction Stop
                Write-Ok "Service stopped."
            } catch {
                Write-Warn "Could not stop service cleanly: $($_.Exception.Message)"
            }
        }

        # Prefer NSSM's own removal when NSSM is available; otherwise use sc.exe
        # (works on both Windows PowerShell 5.1 and PowerShell 7+).
        $nssm = Find-Nssm
        $removed = $false
        if ($nssm) {
            Write-Info "Removing service via NSSM..."
            & $nssm remove $ServiceName confirm | Out-Null
            if ($LASTEXITCODE -eq 0) { $removed = $true }
        }
        if (-not $removed) {
            Write-Info "Removing service via sc.exe..."
            & sc.exe delete $ServiceName | Out-Null
            if ($LASTEXITCODE -eq 0) { $removed = $true }
        }

        if ($removed) {
            Write-Ok "Service '$ServiceName' removed."
        } else {
            Write-Err "Failed to remove service '$ServiceName'. Remove it manually with: sc.exe delete $ServiceName"
        }
    }

    # Clean up only the launcher we generated (never user data / venv).
    if (Test-Path $LauncherPath) {
        try {
            Remove-Item -Path $LauncherPath -Force -ErrorAction Stop
            Write-Info "Removed generated launcher: $LauncherPath"
        } catch {
            Write-Warn "Could not remove launcher '$LauncherPath': $($_.Exception.Message)"
        }
    }

    Write-Host ""
    Write-Info "The virtual environment, config, logs and memory index were left intact."
    Write-Ok "Uninstall complete."
}

# =============================================================================
# INSTALL PATH.
# =============================================================================

function Invoke-Install {
    Write-Host ""
    Write-Host "Aegis -- Windows setup" -ForegroundColor White
    Write-Host "Project root: $AegisRoot" -ForegroundColor DarkGray

    # -------------------------------------------------------------------------
    # Phase 1: Elevation self-check.
    #
    # Environment setup (venv + pip) works fine unelevated, but registering a
    # Windows Service does not. Warn early so the user can decide.
    # -------------------------------------------------------------------------
    Write-Section "Phase 1: Privilege check"
    $isAdmin = Test-Administrator
    if ($isAdmin) {
        Write-Ok "Running with Administrator privileges."
    } else {
        Write-Warn "Not running as Administrator."
        if (-not $SkipService) {
            Write-Warn "The Windows Service step (Phase 5) needs elevation and will be skipped."
            Write-Warn "Re-run from an elevated PowerShell session to install the service."
        }
    }

    # -------------------------------------------------------------------------
    # Phase 2: Locate Python 3.10+ and create the virtual environment.
    # -------------------------------------------------------------------------
    Write-Section "Phase 2: Python virtual environment"

    if (-not (Test-Path $RequirementsPath)) {
        Write-Err "requirements.txt not found at: $RequirementsPath"
        throw "Cannot continue without requirements.txt."
    }

    $py = Find-Python -Preferred $PythonExe
    if ($null -eq $py) {
        Write-Err "No suitable Python interpreter found (need 3.10 or newer)."
        Write-Err "Install Python from https://www.python.org/downloads/ and re-run,"
        Write-Err "or pass an explicit interpreter with -PythonExe <path-to-python.exe>."
        throw "Python 3.10+ is required."
    }
    Write-Ok "Using Python $($py.Version) via '$($py.Display)'."

    if (Test-Path $VenvPython) {
        Write-Info "Virtual environment already exists at $VenvDir (reusing it)."
    } else {
        Write-Info "Creating virtual environment at $VenvDir ..."
        & $py.Exe @($py.Args) -m venv $VenvDir
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPython)) {
            Write-Err "Failed to create the virtual environment."
            throw "venv creation failed."
        }
        Write-Ok "Virtual environment created."
    }

    # Upgrade pip inside the venv (best-effort: a failure here is non-fatal).
    Write-Info "Upgrading pip ..."
    & $VenvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "pip upgrade returned a non-zero exit code; continuing anyway."
    } else {
        Write-Ok "pip is up to date."
    }

    # -------------------------------------------------------------------------
    # Phase 3: Install Aegis's Python dependencies.
    # -------------------------------------------------------------------------
    Write-Section "Phase 3: Install dependencies"
    Write-Info "Installing from $RequirementsPath ..."
    & $VenvPython -m pip install -r $RequirementsPath
    if ($LASTEXITCODE -ne 0) {
        Write-Err "pip failed to install requirements."
        throw "Dependency installation failed."
    }
    Write-Ok "Dependencies installed."

    # -------------------------------------------------------------------------
    # Phase 4: Ollama (optional, offline model backend).
    #
    # Aegis is offline-first and talks to a LOCAL Ollama server. If Ollama is
    # present we pull the target model; if not, we print the download URL and
    # continue -- Aegis installs fine without it and can be pointed at the model
    # later.
    # -------------------------------------------------------------------------
    Write-Section "Phase 4: Ollama model backend"
    if ($SkipOllama) {
        Write-Info "Skipping Ollama checks (-SkipOllama)."
    } else {
        $ollama = Get-Command "ollama" -ErrorAction SilentlyContinue
        if (-not $ollama) {
            Write-Warn "Ollama was not found on PATH."
            Write-Warn "Aegis needs a local Ollama server to reason. Download it from:"
            Write-Warn "    $OllamaWebSite"
            Write-Warn "After installing, run:  ollama pull $OllamaModel"
        } else {
            # Report the version (informational).
            & ollama --version 2>$null | ForEach-Object { Write-Info "Detected $_" }
            Write-Info "Pulling model '$OllamaModel' (this can be several GB)..."
            & ollama pull $OllamaModel
            if ($LASTEXITCODE -ne 0) {
                Write-Warn "Model pull did not complete. Run it manually later:"
                Write-Warn "    ollama pull $OllamaModel"
            } else {
                Write-Ok "Model '$OllamaModel' is available."
            }
        }
    }

    # -------------------------------------------------------------------------
    # Phase 5: Register the "Aegis" Windows Service.
    #
    # The service command is:
    #     <venv>\Scripts\python.exe  <aegis>\main.py  daemon
    #
    # NSSM is strongly preferred because it turns an ordinary console process
    # into a proper, restart-on-failure Windows Service and captures logs. The
    # sc.exe/New-Service fallback registers the daemon directly, but note the
    # tradeoff below.
    # -------------------------------------------------------------------------
    Write-Section "Phase 5: Windows Service"
    if ($SkipService) {
        Write-Info "Skipping service registration (-SkipService)."
    } elseif (-not $isAdmin) {
        Write-Warn "Skipping service registration: Administrator privileges are required."
    } else {
        $existing = Get-AegisService
        if ($existing) {
            Write-Warn "A service named '$ServiceName' already exists."
            Write-Warn "Run '.\installer.ps1 -Uninstall' first if you want to reinstall it."
        } else {
            # The launcher gives us one stable, quotable binary path.
            Write-DaemonLauncher

            $nssm = Find-Nssm
            if ($nssm) {
                # ---- Preferred path: NSSM -------------------------------------
                Write-Info "Registering service via NSSM (recommended)..."
                & $nssm install $ServiceName $VenvPython | Out-Null
                if ($LASTEXITCODE -ne 0) {
                    Write-Err "nssm install failed."
                    throw "Service registration via NSSM failed."
                }
                # Program parameters + working directory + metadata + logs.
                & $nssm set $ServiceName AppParameters "`"$MainPy`" daemon" | Out-Null
                & $nssm set $ServiceName AppDirectory   $AegisRoot           | Out-Null
                & $nssm set $ServiceName DisplayName    "Aegis Diagnostic Engine" | Out-Null
                & $nssm set $ServiceName Description    "Local offline-first system-administration & diagnostic engine (Aegis daemon)." | Out-Null
                & $nssm set $ServiceName Start          "SERVICE_AUTO_START"  | Out-Null
                # Forward daemon stdout/stderr to the Aegis logs directory.
                if (-not (Test-Path $LogDir)) {
                    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
                }
                & $nssm set $ServiceName AppStdout (Join-Path $LogDir "service.out.log") | Out-Null
                & $nssm set $ServiceName AppStderr (Join-Path $LogDir "service.err.log") | Out-Null
                Write-Ok "Service '$ServiceName' registered via NSSM."
            } else {
                # ---- Fallback path: sc.exe / New-Service ----------------------
                # TRADEOFF: The Windows Service Control Manager expects the
                # registered binary to implement the SCM control protocol
                # (report SERVICE_RUNNING, respond to stop, etc.). Our daemon is
                # a plain console loop, so SCM may report it as failing to start
                # in a timely fashion (error 1053). This registration therefore
                # creates the service entry as a best effort; for a robust,
                # auto-restarting service install NSSM (https://nssm.cc/) or
                # WinSW and re-run, or drive main.py daemon from Task Scheduler.
                Write-Warn "NSSM not found -- using the sc.exe fallback."
                Write-Warn "See the comments in this script: a plain console daemon may be"
                Write-Warn "reported as non-responsive by the Service Control Manager (error 1053)."
                Write-Warn "For a production service, install NSSM and re-run the installer."

                # Quote each component; SCM requires binPath to be a single
                # string with embedded quotes around paths that contain spaces.
                $binPath = "`"$VenvPython`" `"$MainPy`" daemon"
                Write-Info "Registering service via New-Service..."
                try {
                    New-Service -Name $ServiceName `
                                -BinaryPathName $binPath `
                                -DisplayName "Aegis Diagnostic Engine" `
                                -Description "Local offline-first system-administration & diagnostic engine (Aegis daemon)." `
                                -StartupType Automatic `
                                -ErrorAction Stop | Out-Null
                    Write-Ok "Service '$ServiceName' registered (best-effort)."
                } catch {
                    Write-Err "New-Service failed: $($_.Exception.Message)"
                    Write-Warn "You can register it manually with:"
                    Write-Warn "    sc.exe create $ServiceName binPath= `"$binPath`" start= auto"
                }
            }
        }
    }

    # -------------------------------------------------------------------------
    # Phase 6: Post-install guidance.
    # -------------------------------------------------------------------------
    Write-Section "Done"
    Write-Ok "Aegis environment is ready."
    Write-Host ""
    Write-Host "Run Aegis directly:" -ForegroundColor White
    Write-Host "    `"$VenvPython`" `"$MainPy`" health"          -ForegroundColor Gray
    Write-Host "    `"$VenvPython`" `"$MainPy`" run `"list running processes using more than 500MB`"" -ForegroundColor Gray
    Write-Host ""
    if (-not $SkipService -and $isAdmin -and (Get-AegisService)) {
        Write-Host "Manage the '$ServiceName' service:" -ForegroundColor White
        Write-Host "    Start-Service $ServiceName"   -ForegroundColor Gray
        Write-Host "    Stop-Service  $ServiceName"   -ForegroundColor Gray
        Write-Host "    Get-Service   $ServiceName"   -ForegroundColor Gray
        Write-Host "    Restart-Service $ServiceName" -ForegroundColor Gray
        Write-Host ""
        Write-Host "Remove the service later with:" -ForegroundColor White
        Write-Host "    .\installer.ps1 -Uninstall"  -ForegroundColor Gray
    }
    Write-Host ""
}

# =============================================================================
# Entry point.
# =============================================================================

try {
    if ($Uninstall) {
        Invoke-Uninstall
    } else {
        Invoke-Install
    }
    exit 0
} catch {
    Write-Err $_.Exception.Message
    exit 1
}
