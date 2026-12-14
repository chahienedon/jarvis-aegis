#!/usr/bin/env bash
# =============================================================================
# Aegis — Linux installer
# -----------------------------------------------------------------------------
# Offline-first system-administration & diagnostic engine.
#
# This POSIX/bash script prepares a Linux host to run Aegis:
#   1. Detects the distribution's package manager (apt / dnf / pacman / zypper)
#      and installs the OS prerequisites: python3, python3-venv, python3-pip,
#      curl.
#   2. Creates an isolated Python virtual environment at  aegis/.venv  and
#      installs the Python requirements from  requirements.txt.
#   3. (optional, --with-ollama) Installs the local Ollama runtime via the
#      official install script and pulls the target model.
#   4. (optional, --with-service) Registers a systemd unit  aegis.service  that
#      runs  main.py daemon  under the invoking user.
#
# Design principles:
#   * NEVER runs a destructive command. It only installs Aegis's own components.
#   * Large / privileged / network actions are OPT-IN via explicit flags.
#   * Fails fast and loud (set -euo pipefail) with clear, actionable messages.
#
# Usage:
#   ./install.sh [--with-ollama] [--with-service] [--model NAME] [--help]
# =============================================================================

set -euo pipefail

# -----------------------------------------------------------------------------
# Resolve important paths relative to THIS script (never hard-code them).
#   SCRIPT_DIR  -> .../aegis/platforms/linux
#   AEGIS_ROOT  -> .../aegis                (two levels up)
# -----------------------------------------------------------------------------
SCRIPT_DIR="$(cd -- "$(dirname -- "$(readlink -f -- "$0" 2>/dev/null || echo "$0")")" && pwd)"
AEGIS_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
VENV_DIR="${AEGIS_ROOT}/.venv"
REQUIREMENTS="${AEGIS_ROOT}/requirements.txt"
MAIN_PY="${AEGIS_ROOT}/main.py"

# -----------------------------------------------------------------------------
# Tunable defaults (overridable via flags / environment).
# -----------------------------------------------------------------------------
SERVICE_NAME="aegis"
MODEL="${AEGIS_MODEL:-qwen2.5-coder:7b}"
OLLAMA_INSTALL_URL="https://ollama.com/install.sh"

# Feature toggles (opt-in).
WITH_OLLAMA=false
WITH_SERVICE=false

# -----------------------------------------------------------------------------
# Pretty, dependency-free logging helpers. Colours degrade to plain text when
# stdout is not a TTY (e.g. piped into a log file).
# -----------------------------------------------------------------------------
if [ -t 1 ]; then
    C_RESET="\033[0m"; C_INFO="\033[0;34m"; C_OK="\033[0;32m"
    C_WARN="\033[0;33m"; C_ERR="\033[0;31m"; C_BOLD="\033[1m"
else
    C_RESET=""; C_INFO=""; C_OK=""; C_WARN=""; C_ERR=""; C_BOLD=""
fi

info()  { printf "%b[aegis]%b %s\n"        "${C_INFO}" "${C_RESET}" "$*"; }
ok()    { printf "%b[aegis]%b %s\n"        "${C_OK}"   "${C_RESET}" "$*"; }
warn()  { printf "%b[aegis]%b %s\n"        "${C_WARN}" "${C_RESET}" "$*" >&2; }
err()   { printf "%b[aegis]%b %s\n"        "${C_ERR}"  "${C_RESET}" "$*" >&2; }
die()   { err "$*"; exit 1; }

# Emit a friendly message with the failing line number if the script aborts.
on_error() {
    local exit_code=$?
    err "Installation aborted (exit ${exit_code}) at line ${BASH_LINENO[0]:-?}."
    err "Review the output above; nothing destructive was performed."
    exit "${exit_code}"
}
trap on_error ERR

# -----------------------------------------------------------------------------
# usage: print help and exit.
# -----------------------------------------------------------------------------
usage() {
    cat <<'USAGE'
Aegis — Linux installer

USAGE:
  ./install.sh [OPTIONS]

OPTIONS:
  --with-ollama      Install the local Ollama runtime (via the official
                     script) if it is missing, then pull the target model.
                     Without this flag the installer only prints guidance.
  --with-service     Register and enable a systemd service 'aegis.service'
                     that runs 'main.py daemon' under the invoking user.
  --model NAME       Ollama model to pull (default: qwen2.5-coder:7b).
  -h, --help         Show this help and exit.

WHAT IT DOES (always):
  * Detects the package manager (apt/dnf/pacman/zypper) and installs
    python3, python3-venv, python3-pip and curl.
  * Creates a virtual environment at  aegis/.venv  and installs the Python
    dependencies from requirements.txt.

SAFETY:
  This script never runs destructive commands. Package installation, Ollama
  installation and systemd registration require root; the script uses 'sudo'
  automatically when it is not already running as root.

EXAMPLES:
  ./install.sh
  ./install.sh --with-ollama
  ./install.sh --with-ollama --with-service
  ./install.sh --model llama3.1:8b --with-ollama
USAGE
}

# -----------------------------------------------------------------------------
# parse_args: read command-line flags.
# -----------------------------------------------------------------------------
parse_args() {
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --with-ollama)  WITH_OLLAMA=true ;;
            --with-service) WITH_SERVICE=true ;;
            --model)
                [ "$#" -ge 2 ] || die "--model requires an argument."
                MODEL="$2"; shift ;;
            --model=*)      MODEL="${1#*=}" ;;
            -h|--help)      usage; exit 0 ;;
            *)              usage; die "Unknown argument: $1" ;;
        esac
        shift
    done
}

# -----------------------------------------------------------------------------
# SUDO helper: expands to 'sudo' when we are not root, else nothing. Aborts if
# elevation is required but neither root nor sudo is available.
# -----------------------------------------------------------------------------
SUDO=""
init_sudo() {
    if [ "$(id -u)" -eq 0 ]; then
        SUDO=""
    elif command -v sudo >/dev/null 2>&1; then
        SUDO="sudo"
    else
        SUDO=""
        warn "Not running as root and 'sudo' is unavailable."
        warn "Privileged steps (package install, systemd) may fail."
    fi
}

# Run a command with elevation when needed.
run_priv() {
    if [ -n "${SUDO}" ]; then
        ${SUDO} "$@"
    else
        "$@"
    fi
}

# -----------------------------------------------------------------------------
# detect_pkg_manager: identify the distro's package manager.
# Sets globals: PKG_MGR, PKG_UPDATE (array-ish string), PKG_INSTALL, PKG_LIST.
# -----------------------------------------------------------------------------
PKG_MGR=""
detect_pkg_manager() {
    if command -v apt-get >/dev/null 2>&1; then
        PKG_MGR="apt"
    elif command -v dnf >/dev/null 2>&1; then
        PKG_MGR="dnf"
    elif command -v pacman >/dev/null 2>&1; then
        PKG_MGR="pacman"
    elif command -v zypper >/dev/null 2>&1; then
        PKG_MGR="zypper"
    else
        PKG_MGR=""
    fi

    # Best-effort distro name for the log (informational only).
    local distro="unknown"
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        distro="$(. /etc/os-release 2>/dev/null && printf '%s' "${PRETTY_NAME:-${NAME:-unknown}}")"
    fi

    if [ -n "${PKG_MGR}" ]; then
        info "Detected distro: ${distro} (package manager: ${PKG_MGR})"
    else
        warn "Detected distro: ${distro}, but no supported package manager found."
    fi
}

# -----------------------------------------------------------------------------
# install_system_packages: install python3, venv, pip and curl for the detected
# package manager. Package names differ per distro, so map them explicitly.
# -----------------------------------------------------------------------------
install_system_packages() {
    info "Installing system prerequisites (python3, venv, pip, curl)..."

    case "${PKG_MGR}" in
        apt)
            run_priv apt-get update -y
            run_priv apt-get install -y python3 python3-venv python3-pip curl
            ;;
        dnf)
            # On Fedora/RHEL the venv module ships with python3; pip is separate.
            run_priv dnf install -y python3 python3-pip curl
            ;;
        pacman)
            # Arch bundles venv + ensurepip inside the 'python' package.
            run_priv pacman -Sy --needed --noconfirm python python-pip curl
            ;;
        zypper)
            run_priv zypper --non-interactive install python3 python3-pip curl
            ;;
        "")
            warn "No supported package manager detected."
            warn "Please ensure python3 (>=3.10), the venv module, pip and curl"
            warn "are installed manually before continuing."
            ;;
        *)
            die "Unhandled package manager: ${PKG_MGR}"
            ;;
    esac
}

# -----------------------------------------------------------------------------
# resolve_python: locate a suitable python3 (>= 3.10) interpreter.
# Sets global PYTHON.
# -----------------------------------------------------------------------------
PYTHON=""
resolve_python() {
    local candidate
    for candidate in python3.13 python3.12 python3.11 python3.10 python3 python; do
        if command -v "${candidate}" >/dev/null 2>&1; then
            PYTHON="$(command -v "${candidate}")"
            break
        fi
    done

    [ -n "${PYTHON}" ] || die "No python3 interpreter found on PATH after install."

    # Verify version >= 3.10 without relying on external tools.
    if ! "${PYTHON}" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)'; then
        die "Aegis requires Python 3.10+. Found: $("${PYTHON}" --version 2>&1)"
    fi
    info "Using Python interpreter: ${PYTHON} ($("${PYTHON}" --version 2>&1))"
}

# -----------------------------------------------------------------------------
# create_venv: build (or reuse) the virtual environment and install deps.
# -----------------------------------------------------------------------------
create_venv() {
    if [ -d "${VENV_DIR}" ] && [ -x "${VENV_DIR}/bin/python" ]; then
        info "Reusing existing virtual environment at ${VENV_DIR}"
    else
        info "Creating virtual environment at ${VENV_DIR}"
        "${PYTHON}" -m venv "${VENV_DIR}" \
            || die "Failed to create venv. Is the python3-venv package installed?"
    fi

    local vpy="${VENV_DIR}/bin/python"
    [ -x "${vpy}" ] || die "Virtual environment python not found at ${vpy}"

    info "Upgrading pip / setuptools / wheel inside the venv..."
    "${vpy}" -m pip install --upgrade pip setuptools wheel

    if [ -f "${REQUIREMENTS}" ]; then
        info "Installing Python dependencies from ${REQUIREMENTS}"
        "${vpy}" -m pip install -r "${REQUIREMENTS}"
    else
        warn "requirements.txt not found at ${REQUIREMENTS}; skipping dependency install."
    fi
    ok "Python environment ready."
}

# -----------------------------------------------------------------------------
# pull_model: download the target Ollama model (large — only on explicit opt-in).
# -----------------------------------------------------------------------------
pull_model() {
    if command -v ollama >/dev/null 2>&1; then
        info "Pulling Ollama model '${MODEL}' (this can be several GB)..."
        # 'ollama pull' starts the runtime as needed; tolerate a transient
        # failure without aborting the whole install.
        if ollama pull "${MODEL}"; then
            ok "Model '${MODEL}' is available."
        else
            warn "Could not pull '${MODEL}'. Start the server ('ollama serve') and"
            warn "retry manually:  ollama pull ${MODEL}"
        fi
    fi
}

# -----------------------------------------------------------------------------
# maybe_install_ollama: install the local Ollama runtime.
#   * If already installed -> report; pull the model when --with-ollama is set.
#   * If missing and --with-ollama -> install via the official script + pull.
#   * If missing and NOT opted in  -> print guidance and continue (non-fatal).
# -----------------------------------------------------------------------------
maybe_install_ollama() {
    if command -v ollama >/dev/null 2>&1; then
        info "Ollama already installed: $(ollama --version 2>&1 | head -n 1)"
        if [ "${WITH_OLLAMA}" = true ]; then
            pull_model
        else
            info "To fetch the model later:  ollama pull ${MODEL}"
        fi
        return 0
    fi

    if [ "${WITH_OLLAMA}" = true ]; then
        info "Installing Ollama via the official script:"
        info "  curl -fsSL ${OLLAMA_INSTALL_URL} | sh"
        # The official installer handles distro specifics and systemd setup.
        curl -fsSL "${OLLAMA_INSTALL_URL}" | sh \
            || die "Ollama installation failed. Install it manually from https://ollama.com/download"
        ok "Ollama installed."
        pull_model
    else
        warn "Ollama is not installed. Aegis is offline-first and needs a local"
        warn "Ollama server to talk to."
        info "Install it with:   curl -fsSL ${OLLAMA_INSTALL_URL} | sh"
        info "Then run:          ollama pull ${MODEL}"
        info "Or re-run this installer with:  --with-ollama"
    fi
}

# -----------------------------------------------------------------------------
# maybe_install_service: register a systemd unit that runs 'main.py daemon'.
# Runs under the invoking (non-root) user for safety. Opt-in via --with-service.
# -----------------------------------------------------------------------------
maybe_install_service() {
    [ "${WITH_SERVICE}" = true ] || return 0

    if ! command -v systemctl >/dev/null 2>&1; then
        warn "systemd (systemctl) not found; skipping service registration."
        return 0
    fi

    [ -f "${MAIN_PY}" ] || warn "main.py not found at ${MAIN_PY}; the service will fail until it exists."

    local vpy="${VENV_DIR}/bin/python"
    local unit_path="/etc/systemd/system/${SERVICE_NAME}.service"
    # Prefer the real login user when invoked through sudo.
    local run_user="${SUDO_USER:-$(id -un)}"

    info "Registering systemd service '${SERVICE_NAME}' at ${unit_path}"

    # Build the unit into a temp file, then move it into place with privilege.
    local tmp_unit
    tmp_unit="$(mktemp)"
    cat >"${tmp_unit}" <<EOF
[Unit]
Description=Aegis — Local System-Administration & Diagnostic Engine
Documentation=https://ollama.com
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${run_user}
WorkingDirectory=${AEGIS_ROOT}
ExecStart=${vpy} ${MAIN_PY} daemon
Restart=on-failure
RestartSec=5
# Aegis executes locally generated scripts; keep the daemon self-contained.
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

    run_priv install -m 0644 "${tmp_unit}" "${unit_path}"
    rm -f "${tmp_unit}"

    run_priv systemctl daemon-reload
    run_priv systemctl enable "${SERVICE_NAME}.service"
    ok "Service '${SERVICE_NAME}' registered and enabled."
    info "Note: 'main.py daemon' reads tasks from stdin; under systemd it will"
    info "idle waiting for input. Adjust ExecStart for your workflow as needed."
}

# -----------------------------------------------------------------------------
# print_next_steps: final, actionable guidance.
# -----------------------------------------------------------------------------
print_next_steps() {
    local vpy="${VENV_DIR}/bin/python"
    printf "\n"
    printf "%b==============================================================%b\n" "${C_BOLD}" "${C_RESET}"
    ok    "Aegis installation complete."
    printf "%b==============================================================%b\n" "${C_BOLD}" "${C_RESET}"
    info  "Project root : ${AEGIS_ROOT}"
    info  "Virtualenv   : ${VENV_DIR}"
    info  "Model        : ${MODEL}"
    printf "\n"
    info  "Try it out:"
    printf "  %s %s health\n"                 "${vpy}" "${MAIN_PY}"
    printf "  %s %s run \"show me disk usage\"\n" "${vpy}" "${MAIN_PY}"
    printf "  %s %s list-tools\n"             "${vpy}" "${MAIN_PY}"
    printf "  %s %s sysinfo\n"                "${vpy}" "${MAIN_PY}"
    printf "  %s %s version\n"                "${vpy}" "${MAIN_PY}"
    printf "\n"

    if [ "${WITH_SERVICE}" = true ]; then
        info  "Manage the service:"
        printf "  %ssudo systemctl start %s%s\n"   "" "${SERVICE_NAME}" ""
        printf "  %ssudo systemctl status %s%s\n"  "" "${SERVICE_NAME}" ""
        printf "  %ssudo systemctl stop %s%s\n"    "" "${SERVICE_NAME}" ""
        printf "  %ssudo journalctl -u %s -f%s\n"  "" "${SERVICE_NAME}" ""
        printf "\n"
    fi

    if ! command -v ollama >/dev/null 2>&1; then
        warn "Reminder: install Ollama and pull the model before running tasks:"
        printf "  curl -fsSL %s | sh\n" "${OLLAMA_INSTALL_URL}"
        printf "  ollama pull %s\n"     "${MODEL}"
    fi
}

# -----------------------------------------------------------------------------
# main: orchestrate the installation.
# -----------------------------------------------------------------------------
main() {
    parse_args "$@"

    info "Aegis Linux installer starting."
    info "Script dir : ${SCRIPT_DIR}"
    info "Aegis root : ${AEGIS_ROOT}"

    init_sudo
    detect_pkg_manager
    install_system_packages
    resolve_python
    create_venv
    maybe_install_ollama
    maybe_install_service
    print_next_steps
}

main "$@"
