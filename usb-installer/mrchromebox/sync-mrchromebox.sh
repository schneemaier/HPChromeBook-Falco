#!/usr/bin/env bash
# Download and verify MrChromebox's official scripts, Falco UEFI Full ROM(s),
# and utility tarballs into a self-contained offline cache directory on the USB/SD stick.
#
# Attribution: Firmware Utility scripts and coreboot/EDK2 Full ROMs are created by
# MrChromebox (https://mrchromebox.tech / https://github.com/MrChromebox/scripts).
#
# Usage:
#   ./sync-mrchromebox.sh --dest /mnt/usb/falco-mrchromebox [--include-previous]

set -euo pipefail

DEST=""
BOARD="falco"
INCLUDE_PREVIOUS=1
SCRIPTS_BASE="https://raw.githubusercontent.com/MrChromebox/scripts/main"

usage() {
  cat <<'EOF'
Usage:
  ./sync-mrchromebox.sh --dest <target-dir> [--board falco] [--no-previous]
EOF
}

die() {
  echo "ERROR: $*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dest)        DEST="$2"; shift 2 ;;
    --board)       BOARD="$2"; shift 2 ;;
    --no-previous) INCLUDE_PREVIOUS=0; shift ;;
    -h|--help)     usage; exit 0 ;;
    *)             die "Unknown argument: $1" ;;
  esac
done

[[ -n "${DEST}" ]] || die "--dest is required"
command -v curl >/dev/null 2>&1 || die "curl is required"
command -v sha1sum >/dev/null 2>&1 || die "sha1sum is required"

TMP="$(mktemp -d /tmp/mrcbx-sync.XXXXXX)"
cleanup() {
  rm -rf "${TMP}" || true
}
trap cleanup EXIT

mkdir -p "${TMP}/scripts" "${TMP}/util" "${TMP}/firmware/full_rom"

echo "=== 1. Downloading MrChromebox official scripts ==="
SCRIPT_FILES=(
  firmware-util.sh
  firmware.sh
  functions.sh
  sources.sh
  device-db.sh
  device-db-functions.sh
  download-fullrom.sh
  LICENSE
)
for f in "${SCRIPT_FILES[@]}"; do
  echo "  fetching scripts/${f}..."
  curl -fsSL "${SCRIPTS_BASE}/${f}" -o "${TMP}/scripts/${f}"
done
chmod +x "${TMP}/scripts/firmware-util.sh" "${TMP}/scripts/download-fullrom.sh"

# Parse release metadata from MrChromebox's sources.sh in a subshell
# shellcheck source=/dev/null
eval "$(
  bash -c '
    source "$1"
    printf "REL_CUR_VER=%q\n" "${release_current_version:-}"
    printf "REL_CUR_DATE=%q\n" "${release_current_date:-}"
    printf "REL_PREV_VER=%q\n" "${release_previous_version:-}"
    printf "REL_PREV_DATE=%q\n" "${release_previous_date:-}"
    printf "FULLROM_SRC=%q\n" "${fullrom_source:-https://www.mrchromebox.tech/files/firmware/full_rom/}"
    printf "UTIL_SRC=%q\n" "${util_source:-https://www.mrchromebox.tech/files/util/}"
    printf "HOTFIX_DATE=%q\n" "${FW_HOTFIX['"${BOARD}"']:-}"
  ' _ "${TMP}/scripts/sources.sh"
)"

[[ -n "${REL_CUR_VER}" && -n "${REL_CUR_DATE}" ]] || die "Failed to parse release_current_* from sources.sh"

download_rom_slot() {
  local ver="$1"
  local date_str="$2"
  local is_hotfix="${3:-0}"
  local rom="coreboot_edk2-${BOARD}-mrchromebox_${date_str}.rom"
  local rel_subdir=""
  local out_dir=""
  local url_base=""

  if [[ "${is_hotfix}" -eq 1 ]]; then
    out_dir="${TMP}/firmware/full_rom"
    url_base="${FULLROM_SRC}"
  else
    rel_subdir="MrChromebox-${ver}"
    out_dir="${TMP}/firmware/full_rom/${rel_subdir}"
    url_base="${FULLROM_SRC}${rel_subdir}/"
  fi
  mkdir -p "${out_dir}"

  echo "  fetching ${rom} (MrChromebox-${ver})..."
  if ! curl -fsSL "${url_base}${rom}" -o "${out_dir}/${rom}" || \
     ! curl -fsSL "${url_base}${rom}.sha1" -o "${out_dir}/${rom}.sha1"; then
    # Fall back to flat full_rom/ CDN root just like MrChromebox scripts
    echo "  versioned path unavailable; trying flat full_rom/ root..."
    curl -fsSL "${FULLROM_SRC}${rom}" -o "${out_dir}/${rom}"
    curl -fsSL "${FULLROM_SRC}${rom}.sha1" -o "${out_dir}/${rom}.sha1"
  fi

  (
    cd "${out_dir}"
    sha1sum -c "${rom}.sha1"
  )
}

echo "=== 2. Downloading & verifying ${BOARD} Full ROM firmware ==="
if [[ -n "${HOTFIX_DATE}" ]]; then
  download_rom_slot "${REL_CUR_VER}-hotfix" "${HOTFIX_DATE}" 1
  VERSION_STR="MrChromebox-${REL_CUR_VER} hotfix (${HOTFIX_DATE})"
else
  download_rom_slot "${REL_CUR_VER}" "${REL_CUR_DATE}" 0
  VERSION_STR="MrChromebox-${REL_CUR_VER} (${REL_CUR_DATE})"
fi

if [[ "${INCLUDE_PREVIOUS}" -eq 1 && -n "${REL_PREV_VER}" && -n "${REL_PREV_DATE}" ]]; then
  echo "  also caching previous (n-1) release MrChromebox-${REL_PREV_VER}..."
  if ! download_rom_slot "${REL_PREV_VER}" "${REL_PREV_DATE}" 0; then
    echo "  WARNING: Could not fetch previous release MrChromebox-${REL_PREV_VER}; continuing with current release only."
    rm -rf "${TMP}/firmware/full_rom/MrChromebox-${REL_PREV_VER}"
  fi
fi

echo "=== 3. Downloading MrChromebox utility tarballs (Alpine musl & ChromeOS/Linux) ==="
# Musl builds for our mini Alpine USB/SD environment + standard/old builds for vanilla ChromeOS VT-2
UTIL_FILES=(
  flashrom-musl.tar.gz
  cbfstool-musl.tar.gz
  gbb_utility-musl.tar.gz
  flashrom_old.tar.gz
  cbfstool.tar.gz
  gbb_utility.tar.gz
  ectool.tar.gz
  tpmc.tar.gz
)
for u in "${UTIL_FILES[@]}"; do
  echo "  fetching util/${u}..."
  if ! curl -fsSL "${UTIL_SRC}${u}" -o "${TMP}/util/${u}"; then
    # ectool / tpmc are optional on Falco; fail only on core tools
    case "${u}" in
      ectool.tar.gz|tpmc.tar.gz)
        echo "  WARNING: Optional util/${u} not fetched; skipping."
        rm -f "${TMP}/util/${u}"
        ;;
      *)
        die "Failed to download required MrChromebox utility: ${UTIL_SRC}${u}"
        ;;
    esac
  fi
done

printf '%s\n' "${VERSION_STR}" > "${TMP}/VERSION"

echo "=== 4. Installing verified MrChromebox cache into ${DEST} ==="
mkdir -p "${DEST}"
# Replace scripts, util, firmware cleanly while preserving run-mrchromebox.sh / sync-mrchromebox.sh
rm -rf "${DEST}/scripts" "${DEST}/util" "${DEST}/firmware"
cp -r "${TMP}/scripts" "${DEST}/scripts"
cp -r "${TMP}/util" "${DEST}/util"
cp -r "${TMP}/firmware" "${DEST}/firmware"
cp "${TMP}/VERSION" "${DEST}/VERSION"
sync

echo "SUCCESS: Cached ${VERSION_STR} in ${DEST}"
du -sh "${DEST}"
