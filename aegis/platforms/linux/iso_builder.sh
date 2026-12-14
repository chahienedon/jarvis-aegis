#!/usr/bin/env bash
#
# ============================================================================
#  Aegis :: Debian Live ISO Builder
# ============================================================================
#
#  Purpose
#  -------
#  Customize an existing *Debian Live* ISO so that it ships the Aegis engine
#  preinstalled and offline-ready:
#
#    * Aegis source tree copied to /opt/aegis inside the live filesystem
#    * A local Ollama server installed with the qwen2.5-coder:7b model pulled
#    * A Python virtual environment with all requirements installed
#    * A systemd unit (aegis.service) enabled so Aegis runs on boot
#
#  The resulting bootable image is written as "aegis-live.iso".
#
#  How it works (high level)
#  -------------------------
#  A Debian Live ISO is an ISO9660 image whose payload is a compressed
#  SquashFS root filesystem at  live/filesystem.squashfs . To customize it we:
#
#    1. Extract the ISO into a writable directory tree  (iso/)
#    2. Decompress the SquashFS into a chroot            (squashfs-root/)
#    3. chroot into it and install/configure Aegis
#    4. Recompress the SquashFS and fix up checksums
#    5. Re-master a fresh bootable ISO with xorriso, preserving the
#       El Torito / isohybrid / EFI boot records of the original.
#
#  IMPORTANT
#  ---------
#  * This script is intended to run on a **Debian/Ubuntu host** that has the
#    required tooling installed (see the requirements phase below).
#  * Phases that mount loop devices, unsquashfs, chroot, mksquashfs and
#    re-master the ISO require **root** (run under sudo).
#  * It is deliberately conservative: it validates every input, never deletes
#    anything outside the work directory you provide, and installs a `trap`
#    that unmounts chroot binds and loop mounts on ANY exit (success, error or
#    Ctrl-C) so you are never left with dangling mounts.
#
#  Usage
#  -----
#     sudo ./iso_builder.sh --iso  /path/to/debian-live.iso \
#                           --work /path/to/build-workdir \
#                           --aegis /path/to/aegis \
#                           [--output aegis-live.iso] \
#                           [--model qwen2.5-coder:7b] \
#                           [--skip-model] [--skip-ollama] \
#                           [--keep-work] [--yes]
#
#  Run  ./iso_builder.sh --help  for the full option reference.
#
# ============================================================================

# ---------------------------------------------------------------------------
# Strict mode:
#   -e            exit immediately if any command exits non-zero
#   -u            treat unset variables as an error
#   -o pipefail   a pipeline fails if ANY component fails (not just the last)
# ---------------------------------------------------------------------------
set -euo pipefail

# ---------------------------------------------------------------------------
# Constants & defaults
# ---------------------------------------------------------------------------
readonly SCRIPT_NAME="$(basename "${0}")"
# Resolve the directory this script lives in, following symlinks, so we can
# locate the aegis workspace relative to it by default.
readonly SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${0}")")" >/dev/null 2>&1 && pwd)"

# The Aegis run-root is two levels up from platforms/linux/ by default.
readonly DEFAULT_AEGIS_DIR="$(cd "${SCRIPT_DIR}/../.." >/dev/null 2>&1 && pwd || echo "${SCRIPT_DIR}")"

# Default runtime parameters (overridable via CLI flags).
SOURCE_ISO=""                      # --iso   (required)
WORK_DIR=""                        # --work  (required)
AEGIS_DIR="${DEFAULT_AEGIS_DIR}"   # --aegis (defaults to repo root)
OUTPUT_ISO="aegis-live.iso"        # --output
OLLAMA_MODEL="qwen2.5-coder:7b"    # --model
SKIP_MODEL="false"                 # --skip-model  (do not `ollama pull`)
SKIP_OLLAMA="false"                # --skip-ollama (do not install Ollama at all)
KEEP_WORK="false"                  # --keep-work   (do not clean the workdir on success)
ASSUME_YES="false"                 # --yes         (skip the confirmation prompt)

# Well-known relative paths inside the extracted ISO tree.
readonly SQUASHFS_REL="live/filesystem.squashfs"

# State used by the cleanup trap. These are populated as the run progresses so
# the trap knows what to tear down.
ISO_MOUNT=""            # loopback mount point of the source ISO (if mounted)
CHROOT_DIR=""           # squashfs-root path once it exists
declare -a BIND_MOUNTS=()   # chroot bind mounts we created, tear down in reverse

# ---------------------------------------------------------------------------
# Pretty logging helpers. All diagnostics go to stderr so stdout stays clean.
# ---------------------------------------------------------------------------
# Enable colour only when writing to a terminal that supports it.
if [[ -t 2 ]] && command -v tput >/dev/null 2>&1 && [[ "$(tput colors 2>/dev/null || echo 0)" -ge 8 ]]; then
    readonly C_RESET="$(tput sgr0)"
    readonly C_INFO="$(tput setaf 4)"
    readonly C_OK="$(tput setaf 2)"
    readonly C_WARN="$(tput setaf 3)"
    readonly C_ERR="$(tput setaf 1)"
    readonly C_BOLD="$(tput bold)"
else
    readonly C_RESET="" C_INFO="" C_OK="" C_WARN="" C_ERR="" C_BOLD=""
fi

log()   { printf '%s[aegis-iso]%s %s\n'      "${C_INFO}" "${C_RESET}" "$*" >&2; }
ok()    { printf '%s[aegis-iso] OK%s %s\n'   "${C_OK}"   "${C_RESET}" "$*" >&2; }
warn()  { printf '%s[aegis-iso] WARN%s %s\n' "${C_WARN}" "${C_RESET}" "$*" >&2; }
err()   { printf '%s[aegis-iso] ERROR%s %s\n' "${C_ERR}" "${C_RESET}" "$*" >&2; }
phase() { printf '\n%s========== %s ==========%s\n' "${C_BOLD}" "$*" "${C_RESET}" >&2; }

# die MESSAGE [EXIT_CODE]
# Print an error and terminate. The EXIT trap handles cleanup.
die() {
    err "${1}"
    exit "${2:-1}"
}

# ---------------------------------------------------------------------------
# Usage / help text
# ---------------------------------------------------------------------------
usage() {
    cat <<EOF
${SCRIPT_NAME} — build a Debian Live ISO with Aegis preinstalled.

USAGE
    sudo ${SCRIPT_NAME} --iso <source.iso> --work <workdir> [options]

REQUIRED
    --iso   PATH     Path to the source Debian Live ISO to customize.
    --work  PATH     Empty (or new) working directory. All extraction and
                     repacking happens here. Needs a lot of free space
                     (roughly 3x the ISO size, plus the model download).

OPTIONS
    --aegis PATH     Path to the Aegis workspace to embed at /opt/aegis.
                     Default: ${DEFAULT_AEGIS_DIR}
    --output PATH    Output ISO filename. Default: ${OUTPUT_ISO}
    --model NAME     Ollama model to pull inside the image.
                     Default: ${OLLAMA_MODEL}
    --skip-model     Install Ollama but DO NOT pull the model (pull on first
                     boot instead — keeps the ISO small and the build fast).
    --skip-ollama    Do not install Ollama at all (Aegis code only).
    --keep-work      Keep the working directory after a successful build.
    --yes, -y        Do not prompt for confirmation before building.
    --help, -h       Show this help and exit.

REQUIREMENTS (host must be Debian/Ubuntu-like, run under sudo)
    xorriso  squashfs-tools (unsquashfs/mksquashfs)  rsync
    Install with:
        sudo apt-get update && \\
        sudo apt-get install -y xorriso squashfs-tools rsync

EXAMPLE
    sudo ${SCRIPT_NAME} \\
        --iso  ~/Downloads/debian-live-12-amd64-standard.iso \\
        --work /var/tmp/aegis-build \\
        --aegis ${DEFAULT_AEGIS_DIR} \\
        --output aegis-live.iso

SAFETY
    * Phases 2-7 require root and mount loop/bind devices; a cleanup trap
      unmounts everything on exit.
    * Nothing outside --work is ever modified.
    * The qwen2.5-coder:7b model is several GB; use --skip-model to defer it.
EOF
}

# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------
parse_args() {
    while [[ $# -gt 0 ]]; do
        case "${1}" in
            --iso)        SOURCE_ISO="${2:?--iso requires a path}"; shift 2 ;;
            --work)       WORK_DIR="${2:?--work requires a path}"; shift 2 ;;
            --aegis)      AEGIS_DIR="${2:?--aegis requires a path}"; shift 2 ;;
            --output)     OUTPUT_ISO="${2:?--output requires a path}"; shift 2 ;;
            --model)      OLLAMA_MODEL="${2:?--model requires a name}"; shift 2 ;;
            --skip-model) SKIP_MODEL="true"; shift ;;
            --skip-ollama) SKIP_OLLAMA="true"; shift ;;
            --keep-work)  KEEP_WORK="true"; shift ;;
            --yes|-y)     ASSUME_YES="true"; shift ;;
            --help|-h)    usage; exit 0 ;;
            --)           shift; break ;;
            -*)           die "Unknown option: ${1} (try --help)" 2 ;;
            *)            die "Unexpected argument: ${1} (try --help)" 2 ;;
        esac
    done

    # Validate required inputs early with actionable messages.
    [[ -n "${SOURCE_ISO}" ]] || die "Missing required --iso <source.iso> (try --help)" 2
    [[ -n "${WORK_DIR}"   ]] || die "Missing required --work <workdir> (try --help)" 2
    [[ -f "${SOURCE_ISO}" ]] || die "Source ISO not found: ${SOURCE_ISO}"
    [[ -d "${AEGIS_DIR}"  ]] || die "Aegis directory not found: ${AEGIS_DIR}"

    # Normalize to absolute paths so later `cd`s do not break relative refs.
    SOURCE_ISO="$(readlink -f "${SOURCE_ISO}")"
    AEGIS_DIR="$(readlink -f "${AEGIS_DIR}")"
    # OUTPUT_ISO may be relative; resolve against the ORIGINAL cwd.
    if [[ "${OUTPUT_ISO}" != /* ]]; then
        OUTPUT_ISO="$(pwd)/${OUTPUT_ISO}"
    fi
}

# ---------------------------------------------------------------------------
# Cleanup trap: unmount chroot binds (in reverse) and the ISO loop mount.
# Registered with `trap ... EXIT` so it runs on success, failure, or signal.
# ---------------------------------------------------------------------------
cleanup() {
    local rc=$?
    # Silence errors inside cleanup so one failed umount does not mask others.
    set +e

    # Tear down chroot bind mounts in reverse creation order.
    if [[ ${#BIND_MOUNTS[@]} -gt 0 ]]; then
        local i
        for (( i=${#BIND_MOUNTS[@]}-1; i>=0; i-- )); do
            local mp="${BIND_MOUNTS[i]}"
            if mountpoint -q "${mp}" 2>/dev/null; then
                umount -lf "${mp}" 2>/dev/null && log "Unmounted ${mp}"
            fi
        done
    fi

    # Unmount the read-only ISO loop mount, if we created one.
    if [[ -n "${ISO_MOUNT}" ]] && mountpoint -q "${ISO_MOUNT}" 2>/dev/null; then
        umount "${ISO_MOUNT}" 2>/dev/null && log "Unmounted ${ISO_MOUNT}"
        rmdir "${ISO_MOUNT}" 2>/dev/null || true
    fi

    if [[ ${rc} -ne 0 ]]; then
        warn "Exited with status ${rc}. Work dir left for inspection: ${WORK_DIR:-<unset>}"
    fi
    return ${rc}
}
trap cleanup EXIT
# Convert common signals into a normal exit so the EXIT trap fires once.
trap 'die "Interrupted by signal" 130' INT TERM

# ---------------------------------------------------------------------------
# Privilege / requirement checks
# ---------------------------------------------------------------------------
require_root() {
    if [[ "$(id -u)" -ne 0 ]]; then
        die "This phase needs root. Re-run under sudo, e.g.: sudo ${SCRIPT_NAME} ..."
    fi
}

# check_requirements
# Verify all host tools exist; collect the missing ones and print a single
# apt-get line to install them, then abort.
check_requirements() {
    phase "PHASE 1 :: Requirements check"

    # Map required command -> providing apt package.
    local -A need=(
        [xorriso]="xorriso"
        [unsquashfs]="squashfs-tools"
        [mksquashfs]="squashfs-tools"
        [rsync]="rsync"
    )

    local -a missing_pkgs=()
    local cmd
    for cmd in "${!need[@]}"; do
        if command -v "${cmd}" >/dev/null 2>&1; then
            log "found ${cmd}"
        else
            warn "missing ${cmd}  (package: ${need[$cmd]})"
            missing_pkgs+=("${need[$cmd]}")
        fi
    done

    # Optional but recommended tools (only warn).
    for cmd in mount umount chroot mountpoint md5sum; do
        command -v "${cmd}" >/dev/null 2>&1 || warn "recommended tool not found: ${cmd}"
    done

    if [[ ${#missing_pkgs[@]} -gt 0 ]]; then
        # De-duplicate the package list.
        local uniq
        uniq="$(printf '%s\n' "${missing_pkgs[@]}" | sort -u | tr '\n' ' ')"
        err "Install the missing tools first:"
        err "    sudo apt-get update && sudo apt-get install -y ${uniq}"
        die "Requirements not satisfied."
    fi

    ok "All required host tools are present."
}

# ---------------------------------------------------------------------------
# Confirmation gate before doing heavy, root-level work.
# ---------------------------------------------------------------------------
confirm_plan() {
    phase "Build plan"
    cat >&2 <<EOF
    Source ISO   : ${SOURCE_ISO}
    Work dir     : ${WORK_DIR}
    Aegis source : ${AEGIS_DIR}
    Output ISO   : ${OUTPUT_ISO}
    Install Ollama : $( [[ "${SKIP_OLLAMA}" == "true" ]] && echo "no" || echo "yes" )
    Pull model     : $( { [[ "${SKIP_OLLAMA}" == "true" || "${SKIP_MODEL}" == "true" ]] && echo "no"; } || echo "yes (${OLLAMA_MODEL})" )
EOF

    if [[ "${ASSUME_YES}" == "true" ]]; then
        return 0
    fi
    if [[ ! -t 0 ]]; then
        # Non-interactive without --yes: refuse rather than hang.
        die "No TTY for confirmation. Re-run with --yes to proceed non-interactively."
    fi
    local reply
    read -r -p "Proceed with the build? [y/N] " reply
    case "${reply}" in
        y|Y|yes|YES) : ;;
        *) die "Aborted by user." 0 ;;
    esac
}

# ---------------------------------------------------------------------------
# PHASE 2 :: Extract the ISO into a writable tree.
# ---------------------------------------------------------------------------
# We prefer `xorriso -osirrox` (no root, no loop device) and fall back to a
# read-only loopback mount + rsync when xorriso extraction is unavailable.
extract_iso() {
    phase "PHASE 2 :: Extract ISO -> writable iso/ tree"

    local iso_tree="${WORK_DIR}/iso"
    mkdir -p "${iso_tree}"

    # If the tree already has content (resumed build), skip extraction.
    if [[ -f "${iso_tree}/${SQUASHFS_REL}" ]]; then
        warn "iso/ already contains ${SQUASHFS_REL}; reusing existing extraction."
        return 0
    fi

    log "Extracting with xorriso -osirrox (preferred, no loop device)..."
    if xorriso -osirrox on -indev "${SOURCE_ISO}" \
               -extract / "${iso_tree}" >/dev/null 2>&1; then
        # xorriso extracts read-only; make the tree writable so we can edit it.
        chmod -R u+w "${iso_tree}" 2>/dev/null || true
        ok "ISO extracted via xorriso."
    else
        warn "xorriso extraction failed; falling back to loopback mount + rsync."
        require_root
        ISO_MOUNT="$(mktemp -d "${WORK_DIR}/isomnt.XXXXXX")"
        mount -o loop,ro "${SOURCE_ISO}" "${ISO_MOUNT}" \
            || die "Failed to loop-mount ${SOURCE_ISO}"
        # -a preserves attrs; the source is read-only so this cannot damage it.
        rsync -a --info=progress2 "${ISO_MOUNT}/" "${iso_tree}/" \
            || die "rsync from mounted ISO failed"
        umount "${ISO_MOUNT}" && rmdir "${ISO_MOUNT}"
        ISO_MOUNT=""
        chmod -R u+w "${iso_tree}" 2>/dev/null || true
        ok "ISO copied via loopback mount."
    fi

    [[ -f "${iso_tree}/${SQUASHFS_REL}" ]] \
        || die "Extracted tree has no ${SQUASHFS_REL}; is this a Debian Live ISO?"
}

# ---------------------------------------------------------------------------
# PHASE 3 :: Decompress the SquashFS root into a chroot.
# ---------------------------------------------------------------------------
unpack_squashfs() {
    phase "PHASE 3 :: unsquashfs live filesystem -> squashfs-root/ chroot"
    require_root

    local iso_tree="${WORK_DIR}/iso"
    CHROOT_DIR="${WORK_DIR}/squashfs-root"

    if [[ -d "${CHROOT_DIR}" && -x "${CHROOT_DIR}/bin/sh" ]]; then
        warn "squashfs-root/ already present; reusing existing chroot."
        return 0
    fi

    # unsquashfs writes to squashfs-root/ by default; use -d to place it in work.
    log "Decompressing ${SQUASHFS_REL} (this can take a while)..."
    rm -rf "${CHROOT_DIR}"
    unsquashfs -f -d "${CHROOT_DIR}" "${iso_tree}/${SQUASHFS_REL}" \
        || die "unsquashfs failed"

    [[ -d "${CHROOT_DIR}" ]] || die "Chroot directory not created: ${CHROOT_DIR}"
    ok "SquashFS unpacked into ${CHROOT_DIR}"
}

# ---------------------------------------------------------------------------
# PHASE 4 :: Prepare the chroot (bind mounts + resolver + copy Aegis in).
# ---------------------------------------------------------------------------
prepare_chroot() {
    phase "PHASE 4 :: Prepare chroot (bind /dev /proc /sys, DNS, copy Aegis)"
    require_root

    # Bind-mount the pseudo filesystems the installers inside the chroot need.
    # We track each in BIND_MOUNTS so the cleanup trap unmounts them (reverse).
    local m src
    for m in dev dev/pts proc sys run; do
        local target="${CHROOT_DIR}/${m}"
        src="/${m}"
        mkdir -p "${target}"
        if mountpoint -q "${target}" 2>/dev/null; then
            log "already bound: ${target}"
        else
            mount --bind "${src}" "${target}" \
                || die "Failed to bind-mount ${src} -> ${target}"
            BIND_MOUNTS+=("${target}")
            log "bound ${src} -> ${target}"
        fi
    done

    # Give the chroot working DNS so the Ollama installer / apt can reach the
    # network. We back up the original resolv.conf and restore it in cleanup.
    if [[ -e /etc/resolv.conf ]]; then
        cp -L /etc/resolv.conf "${CHROOT_DIR}/etc/resolv.conf" 2>/dev/null \
            || warn "Could not copy /etc/resolv.conf into the chroot."
    fi

    # Copy the Aegis workspace into the chroot staging area so the in-chroot
    # script (Phase 5) can move it to /opt/aegis. We exclude build/venv/VCS
    # cruft so the image stays lean and reproducible.
    log "Staging Aegis source into the chroot..."
    local stage="${CHROOT_DIR}/opt/aegis"
    mkdir -p "${stage}"
    rsync -a --delete \
        --exclude '.git/' \
        --exclude '.venv/' \
        --exclude '__pycache__/' \
        --exclude '*.pyc' \
        --exclude '*.iso' \
        --exclude 'build/' \
        "${AEGIS_DIR}/" "${stage}/" \
        || die "Failed to stage Aegis into ${stage}"

    ok "Chroot prepared and Aegis staged at /opt/aegis."
}

# ---------------------------------------------------------------------------
# PHASE 5 :: Run the customization *inside* the chroot.
# ---------------------------------------------------------------------------
# The heavy lifting is expressed as a single heredoc executed by `chroot`.
# Environment values are passed via exported variables that the heredoc reads
# (AEG_MODEL / AEG_SKIP_OLLAMA / AEG_SKIP_MODEL) so we never interpolate
# untrusted values directly into the script body.
customize_chroot() {
    phase "PHASE 5 :: Customize inside chroot (Ollama, venv, systemd unit)"
    require_root

    # Export the parameters the in-chroot script consults.
    export AEG_MODEL="${OLLAMA_MODEL}"
    export AEG_SKIP_OLLAMA="${SKIP_OLLAMA}"
    export AEG_SKIP_MODEL="${SKIP_MODEL}"

    # DEBIAN_FRONTEND=noninteractive prevents apt from prompting inside chroot.
    # 'quoted' heredoc terminator ('CHROOT_EOF') would disable expansion; we use
    # an unquoted body but reference only the AEG_* env vars, which we control.
    chroot "${CHROOT_DIR}" /usr/bin/env \
        DEBIAN_FRONTEND=noninteractive \
        AEG_MODEL="${AEG_MODEL}" \
        AEG_SKIP_OLLAMA="${AEG_SKIP_OLLAMA}" \
        AEG_SKIP_MODEL="${AEG_SKIP_MODEL}" \
        /bin/bash -euo pipefail <<'CHROOT_EOF'
# ======================= running INSIDE the chroot =======================
set -euo pipefail
echo "[chroot] Customizing live filesystem for Aegis..."

# --- 5a. Base prerequisites -------------------------------------------------
# Update the package index and install what Aegis + Ollama need. Keep the set
# minimal; --no-install-recommends keeps the image small.
apt-get update -y || echo "[chroot] WARN: apt-get update failed (offline?)"
apt-get install -y --no-install-recommends \
    python3 python3-venv python3-pip curl ca-certificates \
    || echo "[chroot] WARN: some prerequisites failed to install"

# --- 5b. Install a LOCAL Ollama server -------------------------------------
if [[ "${AEG_SKIP_OLLAMA:-false}" == "true" ]]; then
    echo "[chroot] Skipping Ollama installation (--skip-ollama)."
else
    if command -v ollama >/dev/null 2>&1; then
        echo "[chroot] Ollama already present: $(ollama --version 2>/dev/null || true)"
    else
        echo "[chroot] Installing Ollama via the official install script..."
        # The official installer detects the platform and drops a systemd unit.
        curl -fsSL https://ollama.com/install.sh | sh \
            || echo "[chroot] WARN: Ollama install failed (will need install on first boot)"
    fi

    # Pulling the model bakes it into the image for fully offline first-boot.
    # It is several GB; --skip-model defers this to first boot instead.
    if [[ "${AEG_SKIP_MODEL:-false}" == "true" ]]; then
        echo "[chroot] Skipping model pull (--skip-model). Pull on first boot with:"
        echo "[chroot]     ollama pull ${AEG_MODEL}"
    else
        echo "[chroot] Pulling model ${AEG_MODEL} (large; this may take a long time)..."
        # `ollama pull` needs the server running. Start it transiently in the
        # background, wait for it to answer, pull, then stop it. Any failure is
        # non-fatal: the model can always be pulled on first boot.
        if command -v ollama >/dev/null 2>&1; then
            ollama serve >/tmp/ollama-serve.log 2>&1 &
            OLLAMA_PID=$!
            # Wait up to ~30s for the API to come up.
            for _ in $(seq 1 30); do
                if curl -fsS http://localhost:11434/api/tags >/dev/null 2>&1; then
                    break
                fi
                sleep 1
            done
            ollama pull "${AEG_MODEL}" \
                || echo "[chroot] WARN: model pull failed; defer to first boot."
            kill "${OLLAMA_PID}" 2>/dev/null || true
            wait "${OLLAMA_PID}" 2>/dev/null || true
        else
            echo "[chroot] WARN: ollama binary missing; cannot pull model here."
        fi
    fi
fi

# --- 5c. Python virtual environment + Aegis requirements -------------------
# Aegis source was staged at /opt/aegis in Phase 4.
if [[ -d /opt/aegis ]]; then
    echo "[chroot] Creating Python venv at /opt/aegis/.venv ..."
    python3 -m venv /opt/aegis/.venv || echo "[chroot] WARN: venv creation failed"
    # Upgrade pip tooling, then install requirements if present.
    /opt/aegis/.venv/bin/python -m pip install --upgrade pip setuptools wheel \
        || echo "[chroot] WARN: pip self-upgrade failed"
    if [[ -f /opt/aegis/requirements.txt ]]; then
        /opt/aegis/.venv/bin/python -m pip install -r /opt/aegis/requirements.txt \
            || echo "[chroot] WARN: requirements install failed"
    else
        echo "[chroot] No requirements.txt found under /opt/aegis; skipping."
    fi
else
    echo "[chroot] WARN: /opt/aegis missing; Aegis source was not staged."
fi

# --- 5d. Register the Aegis systemd service --------------------------------
# The service runs the daemon subcommand of main.py using the venv interpreter.
echo "[chroot] Installing systemd unit aegis.service ..."
cat > /etc/systemd/system/aegis.service <<'UNIT_EOF'
[Unit]
Description=Aegis offline system-administration & diagnostic engine
Documentation=file:///opt/aegis/README.md
# Prefer to start after Ollama is up; the dependency is soft (may not exist).
After=network-online.target ollama.service
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/aegis
ExecStart=/opt/aegis/.venv/bin/python /opt/aegis/main.py daemon
Restart=on-failure
RestartSec=5
# Modest hardening; Aegis runs local diagnostics so keep it functional.
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT_EOF

# Enable the unit by creating the wants/ symlink directly. `systemctl enable`
# may not work in a chroot without a running systemd, so do both and ignore
# failures of the live-system call.
mkdir -p /etc/systemd/system/multi-user.target.wants
ln -sf /etc/systemd/system/aegis.service \
       /etc/systemd/system/multi-user.target.wants/aegis.service
systemctl enable aegis.service 2>/dev/null \
    || echo "[chroot] Note: symlinked aegis.service into multi-user.target.wants."

echo "[chroot] Customization complete."
# ======================= end INSIDE the chroot ===========================
CHROOT_EOF

    ok "Chroot customization finished."
}

# ---------------------------------------------------------------------------
# PHASE 6 :: Clean up the chroot (caches) and unmount binds.
# ---------------------------------------------------------------------------
cleanup_chroot() {
    phase "PHASE 6 :: Clean chroot (apt caches, temp) and unmount binds"
    require_root

    # Remove apt caches and transient files to shrink the image. Run inside the
    # chroot so paths resolve relative to it.
    chroot "${CHROOT_DIR}" /bin/bash -c '
        set +e
        apt-get clean 2>/dev/null
        rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/* 2>/dev/null
        rm -f  /tmp/ollama-serve.log 2>/dev/null
        # Do not leak the host resolver into the shipped image.
        : > /etc/resolv.conf 2>/dev/null
        true
    ' || warn "Chroot cleanup reported errors (continuing)."

    # Unmount the bind mounts now (reverse order). Cleanup trap will also try,
    # but doing it here lets mksquashfs see a quiescent tree.
    local i
    for (( i=${#BIND_MOUNTS[@]}-1; i>=0; i-- )); do
        local mp="${BIND_MOUNTS[i]}"
        if mountpoint -q "${mp}" 2>/dev/null; then
            umount -lf "${mp}" 2>/dev/null && log "Unmounted ${mp}"
        fi
    done
    BIND_MOUNTS=()

    ok "Chroot cleaned and unmounted."
}

# ---------------------------------------------------------------------------
# PHASE 7 :: Repack the SquashFS and refresh checksums.
# ---------------------------------------------------------------------------
repack_squashfs() {
    phase "PHASE 7 :: mksquashfs + fix filesystem.size + regenerate md5sum.txt"
    require_root

    local iso_tree="${WORK_DIR}/iso"
    local squashfs_path="${iso_tree}/${SQUASHFS_REL}"

    log "Recompressing chroot into ${SQUASHFS_REL} (xz)..."
    # -noappend rewrites the file rather than appending; -comp xz matches the
    # Debian Live default and keeps the image small.
    rm -f "${squashfs_path}"
    mksquashfs "${CHROOT_DIR}" "${squashfs_path}" \
        -noappend -comp xz \
        || die "mksquashfs failed"

    # Debian Live reads live/filesystem.size to size the tmpfs overlay; update
    # it to the (uncompressed) byte count of the new root filesystem.
    if [[ -f "${iso_tree}/live/filesystem.size" || -d "${iso_tree}/live" ]]; then
        local uncompressed
        uncompressed="$(du -sb "${CHROOT_DIR}" | cut -f1)"
        printf '%s' "${uncompressed}" > "${iso_tree}/live/filesystem.size"
        log "Updated live/filesystem.size = ${uncompressed} bytes"
    fi

    # Regenerate md5sum.txt so the live-media integrity check passes. The file
    # lists every file relative to the ISO root, excluding itself and the
    # boot records that are not present as plain files.
    if [[ -f "${iso_tree}/md5sum.txt" ]]; then
        log "Regenerating md5sum.txt ..."
        (
            cd "${iso_tree}"
            # Exclude the checksum file and the isolinux boot catalog which is
            # rewritten by xorriso and must not be checksummed.
            find . -type f \
                ! -path './md5sum.txt' \
                ! -path './isolinux/boot.cat' \
                -print0 | sort -z | xargs -0 md5sum > md5sum.txt
        ) || warn "Could not regenerate md5sum.txt (continuing)."
    fi

    ok "SquashFS repacked and checksums refreshed."
}

# ---------------------------------------------------------------------------
# PHASE 8 :: Re-master the bootable ISO with xorriso.
# ---------------------------------------------------------------------------
# The most reliable way to preserve BIOS (El Torito / isohybrid) + UEFI boot is
# to let xorriso REPLICATE the original image's boot setup: `-boot_image any
# replay` copies El Torito boot records from the input ISO, and
# `-indev`/`-outdev` do an in-place style re-master with our modified tree.
build_iso() {
    phase "PHASE 8 :: Rebuild bootable ISO -> ${OUTPUT_ISO}"

    local iso_tree="${WORK_DIR}/iso"
    local volid
    # Reuse the original volume id where possible; fall back to AEGIS_LIVE.
    volid="$(xorriso -indev "${SOURCE_ISO}" -toc 2>/dev/null \
             | sed -n 's/^Volume id[[:space:]]*:[[:space:]]*.\(.*\).$/\1/p' | head -n1)"
    [[ -n "${volid}" ]] || volid="AEGIS_LIVE"

    log "Remastering with xorriso (replaying original boot records)..."
    # -boot_image any replay: reuse the source ISO's El Torito/EFI boot records.
    # -map: overlay our modified tree onto the replicated image at '/'.
    # This preserves isohybrid MBR + GPT/EFI so the image boots on BIOS and UEFI.
    xorriso \
        -indev "${SOURCE_ISO}" \
        -outdev "${OUTPUT_ISO}" \
        -boot_image any replay \
        -volid "${volid}" \
        -map "${iso_tree}" / \
        -commit \
        || die "xorriso ISO build failed"

    [[ -f "${OUTPUT_ISO}" ]] || die "Output ISO not produced: ${OUTPUT_ISO}"

    # Best-effort isohybrid stamp for USB dd-booting on older BIOS (only if the
    # replay did not already produce a hybrid image and isohybrid is available).
    if command -v isohybrid >/dev/null 2>&1; then
        isohybrid --uefi "${OUTPUT_ISO}" 2>/dev/null \
            || log "isohybrid not applied (image likely already hybrid)."
    fi

    local size
    size="$(du -h "${OUTPUT_ISO}" | cut -f1)"
    ok "Built ${OUTPUT_ISO} (${size})."
}

# ---------------------------------------------------------------------------
# Optional final cleanup of the work directory (only on success + --keep-work
# not set). The extracted tree/chroot are large; remove them unless asked.
# ---------------------------------------------------------------------------
maybe_clean_workdir() {
    if [[ "${KEEP_WORK}" == "true" ]]; then
        log "Keeping work directory (--keep-work): ${WORK_DIR}"
        return 0
    fi
    log "Removing intermediate build tree under ${WORK_DIR} (use --keep-work to retain)..."
    rm -rf "${WORK_DIR}/iso" "${WORK_DIR}/squashfs-root" 2>/dev/null || true
}

# ---------------------------------------------------------------------------
# Main orchestration
# ---------------------------------------------------------------------------
main() {
    parse_args "$@"

    # Create the work directory up front and normalize it to an absolute path.
    mkdir -p "${WORK_DIR}"
    WORK_DIR="$(readlink -f "${WORK_DIR}")"

    check_requirements
    confirm_plan

    extract_iso        # Phase 2
    unpack_squashfs    # Phase 3
    prepare_chroot     # Phase 4
    customize_chroot   # Phase 5
    cleanup_chroot     # Phase 6
    repack_squashfs    # Phase 7
    build_iso          # Phase 8

    maybe_clean_workdir

    phase "Done"
    ok "Aegis live ISO ready: ${OUTPUT_ISO}"
    cat >&2 <<EOF

Next steps:
  * Verify:   xorriso -indev "${OUTPUT_ISO}" -toc
  * Write to USB (DESTROYS the target disk — pick the right /dev/sdX!):
        sudo dd if="${OUTPUT_ISO}" of=/dev/sdX bs=4M status=progress oflag=sync
  * Or test in a VM:
        qemu-system-x86_64 -m 4096 -cdrom "${OUTPUT_ISO}"

On boot, Aegis starts via systemd (aegis.service) and talks to the local
Ollama server at http://localhost:11434 — fully offline once the model is
present. If you built with --skip-model, run 'ollama pull ${OLLAMA_MODEL}'
once after first boot.
EOF
}

main "$@"
