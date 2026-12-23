#!/usr/bin/env bash
# Install, re-key, or uninstall patched crdybootx64.efi for HP Chromebook 14 (Falco)
# running ChromeOS Flex on MrChromebox UEFI firmware.
#
# Safety guarantees:
# - Never modifies /efi/boot/* (stock ChromeOS Flex bootloader stays intact as fallback).
# - Extracts Google's real production .vbpubk key from stock /efi/boot/crdybootx64.efi
#   and injects it into our custom binary so vboot signature verification remains active.
# - Supports installing `standard` (touchpad fix only) and `devmode` (touchpad fix +
#   Developer Mode) independently or side-by-side in the UEFI boot menu.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INJECTOR="${SCRIPT_DIR}/inject_vbpubk.py"

VARIANT=""
EFI_INPUT=""
DISK=""
LABEL=""
DEST_DIR="efi/falco"
MODE="install" # install | rekey | uninstall
DRY_RUN=0
NO_BOOT_ENTRY=0

EFI_MNT=""
TMP_DIR=""

usage() {
  cat <<'EOF'
Usage:
  sudo ./install.sh --variant standard [options]
  sudo ./install.sh --variant devmode  [options]
  sudo ./install.sh --efi <path/to/crdybootx64.efi> --variant standard|devmode [options]
  sudo ./install.sh --rekey [options]
  sudo ./install.sh --uninstall [options]

Modes:
  --variant <standard|devmode>
        Install the selected variant:
          standard : Touchpad fix only (`initcall_blacklist=chromeos_laptop_init`)
          devmode  : Touchpad fix + Developer Mode (`cros_debug` + Landlock disabled)
  --efi <path>
        Explicit path to the downloaded `crdybootx64-standard.efi` or
        `crdybootx64-devmode.efi`. If omitted, looks for `crdybootx64-<variant>.efi`
        in the current directory or next to `install.sh`.
  --rekey
        Re-copy the production `.vbpubk` public key from stock `/efi/boot/crdybootx64.efi`
        into all already-installed `/efi/falco/crdybootx64-*.efi` binaries.
        Use this if a ChromeOS Flex update ever rotates Google's vboot key (e.g. mp-v11 -> mp-v12).
  --uninstall
        Remove `/efi/falco/` from EFI-SYSTEM and delete all `ChromeOS Flex (Falco...`
        UEFI NVRAM boot entries, restoring stock `ChromeOS Flex` as default.

Options:
  --disk <device>      Target disk (e.g. /dev/sda). Auto-detected if omitted.
  --label <name>       Custom UEFI boot entry label.
  --no-boot-entry      Install the EFI binary only; do not modify UEFI NVRAM via efibootmgr.
  --dry-run            Validate disk, ESP, stock .vbpubk, and target EFI without writing.
  -h, --help           Show this help message.
EOF
}

die() {
  echo "ERROR: $*" >&2
  exit 1
}

cleanup() {
  if [[ -n "${EFI_MNT}" ]] && mountpoint -q "${EFI_MNT}" 2>/dev/null; then
    umount "${EFI_MNT}" || true
  fi
  if [[ -n "${EFI_MNT}" && -d "${EFI_MNT}" ]]; then
    rmdir "${EFI_MNT}" || true
  fi
  if [[ -n "${TMP_DIR}" && -d "${TMP_DIR}" ]]; then
    rm -rf "${TMP_DIR}" || true
  fi
}
trap cleanup EXIT

part_path() {
  local disk="$1"
  local partnum="$2"
  if [[ "${disk}" =~ [0-9]$ ]]; then
    echo "${disk}p${partnum}"
  else
    echo "${disk}${partnum}"
  fi
}

auto_detect_disk() {
  local matches=()
  local dev
  while IFS= read -r dev; do
    [[ -n "${dev}" ]] || continue
    local p2 p12 lbl2 lbl12 fstype12
    p2="$(part_path "${dev}" 2)"
    p12="$(part_path "${dev}" 12)"
    [[ -b "${p2}" && -b "${p12}" ]] || continue
    lbl2="$(lsblk -dn -o PARTLABEL "${p2}" 2>/dev/null || true)"
    lbl12="$(lsblk -dn -o PARTLABEL "${p12}" 2>/dev/null || true)"
    fstype12="$(lsblk -dn -o FSTYPE "${p12}" 2>/dev/null || true)"
    if [[ "${lbl2}" == "KERN-A" && "${lbl12}" == "EFI-SYSTEM" && "${fstype12}" == "vfat" ]]; then
      matches+=("${dev}")
    fi
  done < <(lsblk -dpn -o NAME,TYPE | awk '$2 == "disk" { print $1 }')

  if [[ ${#matches[@]} -eq 1 ]]; then
    echo "${matches[0]}"
    return 0
  elif [[ ${#matches[@]} -eq 0 ]]; then
    die "Could not auto-detect ChromeOS Flex disk (expected KERN-A on p2 and vfat EFI-SYSTEM on p12). Pass --disk /dev/sdX explicitly."
  else
    die "Multiple ChromeOS Flex disks detected (${matches[*]}). Pass --disk /dev/sdX explicitly."
  fi
}

delete_efiboot_entries_by_prefix() {
  local prefix="$1"
  local bootnum
  while IFS= read -r bootnum; do
    [[ -n "${bootnum}" ]] || continue
    echo "Removing existing UEFI boot entry Boot${bootnum}..."
    efibootmgr --bootnum "${bootnum}" --delete-bootnum >/dev/null
  done < <(
    efibootmgr | awk -v pfx="${prefix}" '
      /^Boot[0-9A-Fa-f]{4}\*?[[:space:]]+/ {
        num = substr($1, 5, 4)
        sub(/^Boot[0-9A-Fa-f]{4}\*?[[:space:]]+/, "")
        sub(/\t.*$/, "")
        if (index($0, pfx) == 1) {
          print num
        }
      }
    '
  )
}

delete_efiboot_entries_exact() {
  local exact="$1"
  local bootnum
  while IFS= read -r bootnum; do
    [[ -n "${bootnum}" ]] || continue
    echo "Removing duplicate UEFI boot entry Boot${bootnum} (${exact})..."
    efibootmgr --bootnum "${bootnum}" --delete-bootnum >/dev/null
  done < <(
    efibootmgr | awk -v target="${exact}" '
      /^Boot[0-9A-Fa-f]{4}\*?[[:space:]]+/ {
        num = substr($1, 5, 4)
        sub(/^Boot[0-9A-Fa-f]{4}\*?[[:space:]]+/, "")
        sub(/\t.*$/, "")
        if ($0 == target) {
          print num
        }
      }
    '
  )
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --variant)
      [[ $# -ge 2 ]] || die "--variant requires an argument (standard or devmode)"
      VARIANT="$2"
      shift 2
      ;;
    --efi)
      [[ $# -ge 2 ]] || die "--efi requires a file path"
      EFI_INPUT="$2"
      shift 2
      ;;
    --disk)
      [[ $# -ge 2 ]] || die "--disk requires a block device (e.g. /dev/sda)"
      DISK="$2"
      shift 2
      ;;
    --label)
      [[ $# -ge 2 ]] || die "--label requires a string"
      LABEL="$2"
      shift 2
      ;;
    --rekey)
      MODE="rekey"
      shift
      ;;
    --uninstall)
      MODE="uninstall"
      shift
      ;;
    --no-boot-entry)
      NO_BOOT_ENTRY=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "Unknown argument: $1 (run with --help for usage)"
      ;;
  esac
done

if [[ "${EUID}" -ne 0 ]]; then
  die "This script must be run as root (use: sudo $0 ...)"
fi

command -v python3 >/dev/null 2>&1 || die "python3 is required"
command -v lsblk >/dev/null 2>&1 || die "lsblk is required"
if [[ "${NO_BOOT_ENTRY}" -eq 0 ]]; then
  if ! command -v efibootmgr >/dev/null 2>&1; then
    die "efibootmgr is not installed. Install it with: sudo apt update && sudo apt install -y efibootmgr"
  fi
fi

if [[ "${MODE}" == "install" ]]; then
  if [[ -z "${VARIANT}" ]]; then
    if [[ -n "${EFI_INPUT}" ]]; then
      case "$(basename "${EFI_INPUT}")" in
        *devmode*) VARIANT="devmode" ;;
        *standard*) VARIANT="standard" ;;
        *) die "Could not infer --variant from filename '${EFI_INPUT}'. Pass --variant standard or --variant devmode." ;;
      esac
    else
      die "Specify --variant standard or --variant devmode (or --rekey / --uninstall). Run --help for details."
    fi
  fi

  case "${VARIANT}" in
    standard|devmode) ;;
    *) die "Invalid --variant '${VARIANT}'. Expected 'standard' or 'devmode'." ;;
  esac

  if [[ -z "${EFI_INPUT}" ]]; then
    if [[ -f "./crdybootx64-${VARIANT}.efi" ]]; then
      EFI_INPUT="./crdybootx64-${VARIANT}.efi"
    elif [[ -f "${SCRIPT_DIR}/crdybootx64-${VARIANT}.efi" ]]; then
      EFI_INPUT="${SCRIPT_DIR}/crdybootx64-${VARIANT}.efi"
    else
      die "Could not find crdybootx64-${VARIANT}.efi in current directory or ${SCRIPT_DIR}. Pass --efi <path>."
    fi
  fi
  [[ -f "${EFI_INPUT}" ]] || die "EFI binary not found: ${EFI_INPUT}"

  if [[ -z "${LABEL}" ]]; then
    if [[ "${VARIANT}" == "standard" ]]; then
      LABEL="ChromeOS Flex (Falco Fix)"
    else
      LABEL="ChromeOS Flex (Falco Fix + DevMode)"
    fi
  fi
fi

if [[ "${MODE}" != "uninstall" ]]; then
  [[ -f "${INJECTOR}" ]] || die "Missing helper script: ${INJECTOR}"
fi

if [[ -z "${DISK}" ]]; then
  DISK="$(auto_detect_disk)"
fi
[[ -b "${DISK}" ]] || die "Block device not found: ${DISK}"

EFI_PART="$(part_path "${DISK}" 12)"
[[ -b "${EFI_PART}" ]] || die "EFI-SYSTEM partition 12 not found at ${EFI_PART}"

PART_FSTYPE="$(lsblk -dn -o FSTYPE "${EFI_PART}" 2>/dev/null || true)"
[[ "${PART_FSTYPE}" == "vfat" ]] || die "${EFI_PART} has FSTYPE='${PART_FSTYPE}' (expected vfat)"

echo "Target disk:      ${DISK}"
echo "EFI partition:    ${EFI_PART}"
echo "Mode:             ${MODE}"
if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "Dry run:          YES (no changes will be written to ESP or UEFI NVRAM)"
fi

EFI_MNT="$(mktemp -d /tmp/falco-efi.XXXXXX)"
TMP_DIR="$(mktemp -d /tmp/falco-work.XXXXXX)"

if [[ "${DRY_RUN}" -eq 1 ]]; then
  mount -o ro "${EFI_PART}" "${EFI_MNT}"
else
  mount "${EFI_PART}" "${EFI_MNT}"
fi

STOCK_EFI="${EFI_MNT}/efi/boot/crdybootx64.efi"

if [[ "${MODE}" == "uninstall" ]]; then
  echo "Uninstalling Falco custom crdyboot..."
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    echo "[dry-run] Would remove ${EFI_MNT}/${DEST_DIR}"
    echo "[dry-run] Would delete UEFI entries starting with 'ChromeOS Flex (Falco'"
    exit 0
  fi

  if [[ -d "${EFI_MNT}/${DEST_DIR}" ]]; then
    rm -rf "${EFI_MNT}/${DEST_DIR}"
    sync
    echo "Removed /${DEST_DIR} from ${EFI_PART}"
  else
    echo "/${DEST_DIR} not present on ${EFI_PART} (already removed)"
  fi

  if [[ "${NO_BOOT_ENTRY}" -eq 0 ]]; then
    delete_efiboot_entries_by_prefix "ChromeOS Flex (Falco"
    echo ""
    echo "Updated UEFI boot entries:"
    efibootmgr -v
  fi
  echo "Uninstall complete. Stock ChromeOS Flex bootloader is intact."
  exit 0
fi

[[ -f "${STOCK_EFI}" ]] || die "Stock ChromeOS Flex bootloader not found at ${STOCK_EFI}"

echo ""
echo "Stock .vbpubk key info (${STOCK_EFI}):"
python3 "${INJECTOR}" inspect "${STOCK_EFI}"

if [[ "${MODE}" == "rekey" ]]; then
  shopt -s nullglob
  EXISTING_EFIS=("${EFI_MNT}/${DEST_DIR}"/crdybootx64*.efi)
  shopt -u nullglob
  if [[ ${#EXISTING_EFIS[@]} -eq 0 ]]; then
    die "No installed binaries found under ${EFI_MNT}/${DEST_DIR}/crdybootx64*.efi"
  fi

  for dest_efi in "${EXISTING_EFIS[@]}"; do
    base="$(basename "${dest_efi}")"
    out_tmp="${TMP_DIR}/${base}"
    echo ""
    echo "Re-keying ${base}..."
    python3 "${INJECTOR}" inject \
      --stock "${STOCK_EFI}" \
      --target "${dest_efi}" \
      --output "${out_tmp}"
    if [[ "${DRY_RUN}" -eq 0 ]]; then
      cp "${out_tmp}" "${dest_efi}"
    else
      echo "[dry-run] Would overwrite ${dest_efi}"
    fi
  done

  if [[ "${DRY_RUN}" -eq 0 ]]; then
    sync
    echo ""
    echo "Re-key complete! All installed Falco crdyboot binaries now use the current stock .vbpubk."
  fi
  exit 0
fi

# MODE == install
DEST_NAME="crdybootx64-${VARIANT}.efi"
DEST_FULL="${EFI_MNT}/${DEST_DIR}/${DEST_NAME}"
LOADER_WIN="\\${DEST_DIR//\//\\}\\${DEST_NAME}"
STAGED_EFI="${TMP_DIR}/${DEST_NAME}"

echo ""
echo "Injecting stock .vbpubk into ${EFI_INPUT}..."
python3 "${INJECTOR}" inject \
  --stock "${STOCK_EFI}" \
  --target "${EFI_INPUT}" \
  --output "${STAGED_EFI}"

# Sanity-check expected cmdline strings in the binary before installing.
if ! grep -a -q "initcall_blacklist=chromeos_laptop_init" "${STAGED_EFI}"; then
  die "Sanity check failed: ${EFI_INPUT} does not contain 'initcall_blacklist=chromeos_laptop_init'"
fi
if [[ "${VARIANT}" == "devmode" ]]; then
  if ! grep -a -q "cros_debug" "${STAGED_EFI}"; then
    die "Sanity check failed: --variant devmode selected, but ${EFI_INPUT} does not contain 'cros_debug'"
  fi
else
  if grep -a -q "lsm=capability,yama,loadpin,safesetid,chromiumos,selinux" "${STAGED_EFI}"; then
    die "Sanity check failed: --variant standard selected, but ${EFI_INPUT} looks like a devmode binary!"
  fi
fi

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo ""
  echo "[dry-run] Would install ${STAGED_EFI} -> ${DEST_FULL}"
  echo "[dry-run] Would create UEFI boot entry '${LABEL}' -> '${LOADER_WIN}' on ${DISK} part 12"
  exit 0
fi

mkdir -p "${EFI_MNT}/${DEST_DIR}"
cp "${STAGED_EFI}" "${DEST_FULL}"
sync
echo ""
echo "Installed ${DEST_FULL}"

if [[ "${NO_BOOT_ENTRY}" -eq 0 ]]; then
  delete_efiboot_entries_exact "${LABEL}"
  echo "Creating UEFI boot entry '${LABEL}' -> ${LOADER_WIN}..."
  efibootmgr \
    --create \
    --disk "${DISK}" \
    --part 12 \
    --label "${LABEL}" \
    --loader "${LOADER_WIN}" >/dev/null

  echo ""
  echo "Current UEFI boot configuration:"
  efibootmgr -v
else
  echo "Skipped UEFI NVRAM registration (--no-boot-entry)."
fi

echo ""
echo "Done! Stock ChromeOS Flex (/efi/boot/bootx64.efi) was NOT modified."
echo "Reboot and remove the Ubuntu USB to boot '${LABEL}'."
echo "If you ever need stock ChromeOS Flex, press ESC at boot -> Boot Manager -> ChromeOS Flex."
