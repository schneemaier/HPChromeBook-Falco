#!/usr/bin/env bash
# Offline/Online launcher for MrChromebox's official Firmware Utility Script.
#
# Works identically from:
#   1) Vanilla stock ChromeOS (Developer Mode VT-2):
#        sudo bash /media/removable/FALCO_USB/falco-mrchromebox/run-mrchromebox.sh
#   2) Booted Falco Mini UEFI USB/SD Installer (Alpine Linux):
#        Called automatically from wizard.py -> MrChromebox Firmware Utility
#
# Attribution: Firmware Utility Script and UEFI Full ROM firmware are created by
# MrChromebox (https://mrchromebox.tech / https://github.com/MrChromebox/scripts).

set -uo pipefail

MRCBX_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USB_ROOT="$(cd "${MRCBX_DIR}/.." && pwd)"
BACKUP_DIR="${USB_ROOT}/falco-backups"
SCRIPTS_DIR="${MRCBX_DIR}/scripts"

MODE="auto" # auto | offline | online | update

usage() {
  cat <<'EOF'
Usage:
  sudo bash run-mrchromebox.sh [--offline | --online | --update]

Options:
  --offline   Run MrChromebox Firmware Utility 100% offline using the scripts,
              utilities, and Falco Full ROM cached on this USB/SD card.
  --online    Run MrChromebox Firmware Utility online (fetches latest scripts
              and firmware directly from mrchromebox.tech).
  --update    Update the cached MrChromebox scripts, utilities, and Falco Full ROM
              stored on this USB/SD card from mrchromebox.tech / GitHub.
  (default)   Auto-detects connectivity and lets you choose offline vs online.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --offline) MODE="offline"; shift ;;
    --online)  MODE="online"; shift ;;
    --update)  MODE="update"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 1 ;;
  esac
done

if [[ "${EUID}" -ne 0 ]]; then
  echo "ERROR: Must be run as root (use: sudo bash $0)" >&2
  exit 1
fi

CACHED_VER="unknown"
if [[ -f "${MRCBX_DIR}/VERSION" ]]; then
  CACHED_VER="$(cat "${MRCBX_DIR}/VERSION")"
fi

if [[ "${MODE}" == "update" ]]; then
  if [[ ! -f "${MRCBX_DIR}/sync-mrchromebox.sh" ]]; then
    echo "ERROR: Missing ${MRCBX_DIR}/sync-mrchromebox.sh" >&2
    exit 1
  fi
  bash "${MRCBX_DIR}/sync-mrchromebox.sh" --dest "${MRCBX_DIR}"
  exit $?
fi

echo "============================================================"
echo "  MrChromebox Firmware Utility Launcher (Falco All-in-One)"
echo "============================================================"
echo "  Cached on USB/SD : ${CACHED_VER}"
echo "  BIOS Backups Dir : ${BACKUP_DIR}"
echo "  Attribution      : https://mrchromebox.tech"
echo "  Disclaimer       : Flashing BIOS carries brick risk; provided"
echo "                     AS IS without warranty. Use at your own risk."
echo "============================================================"
echo ""

if [[ "${MODE}" == "auto" ]]; then
  ONLINE=0
  if curl -fsSL --connect-timeout 4 --max-time 6 https://mrchromebox.tech/index.html >/dev/null 2>&1; then
    ONLINE=1
  fi

  if [[ "${ONLINE}" -eq 1 ]]; then
    echo "Internet connection detected."
    echo "  1) Run OFFLINE using cached ${CACHED_VER} on this USB/SD"
    echo "  2) Update USB/SD cache from mrchromebox.tech, then run OFFLINE"
    echo "  3) Run ONLINE directly from mrchromebox.tech"
    echo "  Q) Cancel"
    read -rp "Select mode [1/2/3/Q]: " ans
    case "${ans}" in
      1) MODE="offline" ;;
      2)
        bash "${MRCBX_DIR}/sync-mrchromebox.sh" --dest "${MRCBX_DIR}" || {
          echo "Update failed; falling back to existing cache."
        }
        MODE="offline"
        ;;
      3) MODE="online" ;;
      *) echo "Cancelled."; exit 0 ;;
    esac
  else
    echo "No internet detected - launching in OFFLINE mode using cached ${CACHED_VER}."
    MODE="offline"
  fi
fi

mkdir -p "${BACKUP_DIR}" 2>/dev/null || true

if [[ "${MODE}" == "online" ]]; then
  echo "Launching MrChromebox Firmware Utility ONLINE..."
  echo "(Tip: When asked where to save your stock BIOS backup, you can save to:"
  echo "       ${BACKUP_DIR}  or select this USB/SD device.)"
  sleep 2
  # Run MrChromebox's official upstream bootstrapper
  cd /tmp
  curl -LO https://mrchromebox.tech/firmware-util.sh
  exec bash /tmp/firmware-util.sh
fi

# ---------------------------------------------------------------------------
# OFFLINE MODE: Source MrChromebox's cached official scripts verbatim,
# overriding only CDN URLs to file:// on this USB/SD stick and saving backups
# safely to ${BACKUP_DIR} without unmounting the running USB/SD device.
# ---------------------------------------------------------------------------
for req in device-db.sh device-db-functions.sh sources.sh firmware.sh functions.sh; do
  if [[ ! -f "${SCRIPTS_DIR}/${req}" ]]; then
    echo "ERROR: Missing cached MrChromebox script: ${SCRIPTS_DIR}/${req}" >&2
    exit 1
  fi
done

export LC_ALL=C
export MRCBX_VERBOSE=0
export MRCBX_LOG="${MRCBX_LOG:-/tmp/mrchromebox-$(date +%Y%m%d-%H%M%S).log}"
{
  echo "=== MrChromebox Firmware Utility session log (OFFLINE USB/SD cache) ==="
  date
  echo "cache_dir: ${MRCBX_DIR}"
  echo "cached_version: ${CACHED_VER}"
  echo
} > "${MRCBX_LOG}"
ln -sf "${MRCBX_LOG}" /tmp/mrchromebox_latest.log 2>/dev/null || true

export CURL="curl"

# Source MrChromebox's unmodified official scripts
# shellcheck source=/dev/null
source "${SCRIPTS_DIR}/device-db.sh"
# shellcheck source=/dev/null
source "${SCRIPTS_DIR}/device-db-functions.sh"
# shellcheck source=/dev/null
source "${SCRIPTS_DIR}/sources.sh"
# shellcheck source=/dev/null
source "${SCRIPTS_DIR}/firmware.sh"
# shellcheck source=/dev/null
source "${SCRIPTS_DIR}/functions.sh"

# Point MrChromebox download sources to our local USB/SD cache via file:// URLs
export util_source="file://${MRCBX_DIR}/util/"
export fullrom_source="file://${MRCBX_DIR}/firmware/full_rom/"
export fullrom_layout="versioned"

# Support file:// availability checks in MrChromebox's fullrom_firmware_available()
function fullrom_http_available() {
  local url="$1"
  if [[ "${url}" == file://* ]]; then
    [[ -f "${url#file://}" ]]
    return $?
  fi
  ${CURL:-curl} -sfI -L "${url}" 2>/dev/null | grep -qiE '^HTTP/[0-9.]+ 200'
}

# Save stock firmware backups directly into ${BACKUP_DIR} on this already-mounted USB/SD stick
# so we never unmount the running USB/SD device mid-flash!
function backup_firmware() {
  log_fn
  mkdir -p "${BACKUP_DIR}" || {
    echo_red "Failed to create backup directory ${BACKUP_DIR}"
    return 1
  }
  local backupname="stock-firmware-${boardName}-$(date +%Y%m%d-%H%M%S).rom"
  local dest="${BACKUP_DIR}/${backupname}"
  echo_yellow "\nSaving stock firmware backup directly to this USB/SD card:"
  echo_yellow "  ${dest}"
  if ! cp /tmp/bios.bin "${dest}"; then
    echo_red "Failure copying stock firmware to ${dest}; cannot proceed."
    return 1
  fi
  sync
  echo_green "Stock firmware backup saved successfully to ${dest}!"
  read -rep "Press [Enter] to continue."
  return 0
}

function backup_firmware_to_usb() {
  log_fn
  mkdir -p "${BACKUP_DIR}" || {
    echo_red "Failed to create backup directory ${BACKUP_DIR}"
    return 1
  }
  local backupname="BACKUP-${boardName}-${fwVer:-unknown}-$(date +%Y.%m.%d-%H%M%S).rom"
  local dest="${BACKUP_DIR}/${backupname}"
  echo_yellow "\nSaving firmware backup directly to this USB/SD card:"
  echo_yellow "  ${dest}"
  if ! cp /tmp/bios.bin "${dest}"; then
    echo_red "Failure copying firmware to ${dest}; cannot proceed."
    return 1
  fi
  sync
  echo_green "Firmware backup saved successfully to ${dest}!"
  read -rep "Press [Enter] to continue."
  return 0
}

session_log_init
if [[ -f /etc/lsb-release ]] && grep -q "Chrom" /etc/lsb-release 2>/dev/null; then
  mkdir -p /usr/local/bin
fi
cd /tmp || exit 1

prelim_setup
prelim_setup_result="$?"
diagnostic_report_save

if [[ "${prelim_setup_result}" -ne 0 ]]; then
  echo "MrChromebox Firmware Utility setup was unsuccessful." >&2
  echo " * diagnostics report: /tmp/mrchromebox_diag.txt" >&2
  echo " * session log: ${MRCBX_LOG}" >&2
  exit 1
fi

menu_fwupdate
