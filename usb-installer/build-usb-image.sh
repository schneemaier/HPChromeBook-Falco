#!/usr/bin/env bash
# Build a minimal (<256 MB raw, ~60-80 MB zipped), writable GPT UEFI USB installer image
# for HP Chromebook 14 (Falco) ChromeOS Flex touchpad fix.
#
# Output: a raw GPT image (.bin) with a single writable FAT32 EFI System Partition
# labeled FALCO_USB containing:
#   /EFI/BOOT/BOOTX64.EFI     - Standalone GRUB x86_64 UEFI loader
#   /boot/vmlinuz-lts         - Alpine Linux LTS kernel
#   /boot/initramfs-falco.gz  - Minimal Alpine RAM rootfs (python3, efibootmgr, wifi, curl)
#   /falco-payload/           - Writable crdyboot binaries, installer, wizard, VERSION, LICENSE

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

ALPINE_BRANCH="${ALPINE_BRANCH:-v3.21}"
ALPINE_MIRROR="${ALPINE_MIRROR:-https://dl-cdn.alpinelinux.org/alpine}"
PAYLOAD_DIR=""
VERSION="dev"
OUTPUT_IMG=""
IMAGE_SIZE_MB=256

usage() {
  cat <<'EOF'
Usage:
  sudo ./build-usb-image.sh \
    --payload-dir <dir-with-efi-and-scripts> \
    --version <tag-or-version> \
    --output <path/to/falco-usb-installer.bin> \
    [--size-mb 256]
EOF
}

die() {
  echo "ERROR: $*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --payload-dir) PAYLOAD_DIR="$2"; shift 2 ;;
    --version)     VERSION="$2"; shift 2 ;;
    --output)      OUTPUT_IMG="$2"; shift 2 ;;
    --size-mb)     IMAGE_SIZE_MB="$2"; shift 2 ;;
    -h|--help)     usage; exit 0 ;;
    *)             die "Unknown argument: $1" ;;
  esac
done

[[ -n "${PAYLOAD_DIR}" && -d "${PAYLOAD_DIR}" ]] || die "--payload-dir must be an existing directory"
[[ -n "${OUTPUT_IMG}" ]] || die "--output is required"

for required in \
  crdybootx64-standard.efi \
  crdybootx64-devmode.efi \
  SHA256SUMS.txt \
  install.sh \
  inject_vbpubk.py \
  LICENSE
do
  [[ -f "${PAYLOAD_DIR}/${required}" ]] || die "Missing required payload file: ${PAYLOAD_DIR}/${required}"
done

for tool in curl tar cpio gzip sgdisk mkfs.vfat mmd mcopy mdir grub-mkstandalone depmod python3; do
  command -v "${tool}" >/dev/null 2>&1 || die "Required build tool not found: ${tool}"
done

WORK="$(mktemp -d /tmp/falco-usb-build.XXXXXX)"
cleanup() {
  rm -rf "${WORK}" || true
}
trap cleanup EXIT

ROOTFS="${WORK}/rootfs"
mkdir -p "${ROOTFS}" "${WORK}/apk-static"

echo "=== 1. Fetching Alpine ${ALPINE_BRANCH} apk-tools-static ==="
MAIN_REPO="${ALPINE_MIRROR}/${ALPINE_BRANCH}/main"
COMM_REPO="${ALPINE_MIRROR}/${ALPINE_BRANCH}/community"
curl -fsSL "${MAIN_REPO}/x86_64/APKINDEX.tar.gz" -o "${WORK}/APKINDEX.tar.gz"
tar -xzf "${WORK}/APKINDEX.tar.gz" -C "${WORK}" APKINDEX

APK_STATIC_VER="$(awk '
  /^P:apk-tools-static$/ { found=1; next }
  found && /^V:/ { print substr($0, 3); exit }
  /^$/ { found=0 }
' "${WORK}/APKINDEX")"
[[ -n "${APK_STATIC_VER}" ]] || die "Could not determine apk-tools-static version from APKINDEX"

APK_STATIC_PKG="apk-tools-static-${APK_STATIC_VER}.apk"
echo "Downloading ${APK_STATIC_PKG}..."
curl -fsSL "${MAIN_REPO}/x86_64/${APK_STATIC_PKG}" -o "${WORK}/${APK_STATIC_PKG}"
tar -xzf "${WORK}/${APK_STATIC_PKG}" -C "${WORK}/apk-static" sbin/apk.static
APK_BIN="${WORK}/apk-static/sbin/apk.static"

echo "=== 2. Bootstrapping minimal Alpine ${ALPINE_BRANCH} rootfs ==="
mkdir -p "${ROOTFS}/etc/apk"
printf '%s\n%s\n' "${MAIN_REPO}" "${COMM_REPO}" > "${ROOTFS}/etc/apk/repositories"

"${APK_BIN}" \
  --arch x86_64 \
  -X "${MAIN_REPO}" \
  -X "${COMM_REPO}" \
  -U --allow-untrusted \
  --root "${ROOTFS}" \
  --initdb \
  add --no-cache \
    alpine-baselayout \
    alpine-keys \
    busybox \
    busybox-binsh \
    bash \
    kmod \
    util-linux \
    efibootmgr \
    dosfstools \
    python3 \
    curl \
    ca-certificates \
    ca-certificates-bundle \
    unzip \
    iw \
    wpa_supplicant \
    dhcpcd \
    iproute2 \
    wireless-regdb \
    dmidecode \
    tar \
    coreutils \
    grep \
    sed \
    pciutils \
    usbutils \
    which \
    libusb \
    pciutils-libs \
    zlib \
    musl-fts \
    musl-utils \
    linux-firmware-none \
    linux-lts

# Ensure busybox symlinks and required binaries are present in rootfs
if [[ ! -e "${ROOTFS}/sbin/mdev" || ! -e "${ROOTFS}/sbin/poweroff" ]]; then
  chroot "${ROOTFS}" /bin/busybox --install -s
fi
for bin in /bin/bash /usr/bin/python3 /usr/bin/curl /usr/bin/efibootmgr /bin/lsblk /sbin/blkid /usr/sbin/iw /sbin/wpa_supplicant /usr/sbin/dmidecode /bin/tar /usr/bin/sha1sum /usr/bin/md5sum /usr/bin/ldd; do
  if [[ ! -e "${ROOTFS}${bin}" && ! -e "${ROOTFS}/usr${bin}" ]]; then
    # Search anywhere in rootfs PATH
    name="$(basename "${bin}")"
    if ! find "${ROOTFS}/bin" "${ROOTFS}/sbin" "${ROOTFS}/usr/bin" "${ROOTFS}/usr/sbin" -name "${name}" 2>/dev/null | grep -q .; then
      die "Expected binary '${name}' was not installed into Alpine rootfs!"
    fi
  fi
done

echo "=== 3. Extracting kernel & trimming initramfs ==="
[[ -f "${ROOTFS}/boot/vmlinuz-lts" ]] || die "linux-lts did not install /boot/vmlinuz-lts"
cp "${ROOTFS}/boot/vmlinuz-lts" "${WORK}/vmlinuz-lts"
rm -rf "${ROOTFS}/boot"

# Prune large kernel module trees not needed for a console UEFI USB installer
KVER="$(basename "$(echo "${ROOTFS}"/lib/modules/*)")"
MODDIR="${ROOTFS}/lib/modules/${KVER}/kernel"
echo "Kernel version: ${KVER}"
for prune in \
  drivers/gpu/drm/amd \
  drivers/gpu/drm/nouveau \
  drivers/gpu/drm/radeon \
  drivers/gpu/drm/xe \
  sound \
  drivers/media \
  drivers/infiniband \
  drivers/staging \
  drivers/bluetooth \
  drivers/iio \
  drivers/hwmon \
  drivers/isdn \
  drivers/firewire \
  drivers/atm \
  drivers/nfc \
  drivers/fpga \
  drivers/comedi \
  drivers/cxl \
  drivers/thunderbolt \
  drivers/leds \
  drivers/md \
  drivers/target \
  drivers/vhost \
  drivers/xen \
  drivers/net/ethernet/mellanox \
  drivers/net/ethernet/intel/ice \
  drivers/net/ethernet/broadcom \
  drivers/net/ethernet/marvell \
  drivers/net/ethernet/chelsio \
  drivers/net/ethernet/qlogic \
  drivers/net/wireless/intel \
  drivers/net/wireless/marvell \
  drivers/net/wireless/mediatek \
  drivers/net/wireless/broadcom \
  fs/btrfs \
  fs/xfs \
  fs/ocfs2 \
  fs/ceph \
  fs/nfs \
  fs/nfsd \
  fs/smb \
  fs/gfs2 \
  fs/jfs \
  fs/nilfs2 \
  fs/ubifs
do
  rm -rf "${MODDIR:?}/${prune}"
done

# Rebuild module dependency maps using Alpine's own kmod depmod inside the rootfs
# (Ubuntu 24.04's host depmod expects merged /usr/lib/modules and differs from Alpine's /lib/modules).
rm -f "${ROOTFS}/lib/modules/${KVER}"/modules.*
chroot "${ROOTFS}" /sbin/depmod -a "${KVER}"
echo "--- Verify kmod & modules.dep in rootfs ---"
ls -la "${ROOTFS}/sbin/modprobe" "${ROOTFS}/lib/modules/${KVER}/modules.dep"
chroot "${ROOTFS}" /sbin/modprobe --version
grep -E "simpledrm|efivarfs|usb-storage|ums-realtek|xhci-pci|ath9k|vfat" "${ROOTFS}/lib/modules/${KVER}/modules.dep" | head -n 15 || true

# Prune docs, caches, and Python stdlib test suites
rm -rf \
  "${ROOTFS}/usr/share/doc" \
  "${ROOTFS}/usr/share/man" \
  "${ROOTFS}/usr/share/info" \
  "${ROOTFS}/var/cache/apk" \
  "${ROOTFS}/usr/lib/python3"*/test \
  "${ROOTFS}/usr/lib/python3"*/idlelib \
  "${ROOTFS}/usr/lib/python3"*/tkinter \
  "${ROOTFS}/usr/lib/python3"*/ensurepip \
  "${ROOTFS}/usr/lib/python3"*/turtledemo
find "${ROOTFS}/usr/lib" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

# Configure minimal /etc files and install /init + fallback wizard
mkdir -p "${ROOTFS}/etc" "${ROOTFS}/usr/local/bin" "${ROOTFS}/mnt/usb"
echo "falco-installer" > "${ROOTFS}/etc/hostname"
cat > "${ROOTFS}/etc/hosts" <<'EOF'
127.0.0.1 localhost falco-installer
EOF
# Ensure root user exists cleanly
if ! grep -q '^root:' "${ROOTFS}/etc/passwd" 2>/dev/null; then
  echo "root:x:0:0:root:/root:/bin/bash" > "${ROOTFS}/etc/passwd"
fi

install -m 0755 "${SCRIPT_DIR}/init" "${ROOTFS}/init"
install -m 0755 "${SCRIPT_DIR}/wizard.py" "${ROOTFS}/usr/local/bin/falco-wizard.py"

echo "=== 4. Packing initramfs-falco.gz ==="
du -sh "${ROOTFS}"/* 2>/dev/null | sort -h || true
(
  cd "${ROOTFS}"
  find . -print0 | cpio --null -o --format=newc 2>/dev/null | gzip -9 > "${WORK}/initramfs-falco.gz"
)
ls -lh "${WORK}/vmlinuz-lts" "${WORK}/initramfs-falco.gz"

echo "=== 5. Fetching offline MrChromebox scripts, tools, and Falco Full ROM(s) ==="
MRCBX_STAGE="${WORK}/falco-mrchromebox"
bash "${SCRIPT_DIR}/mrchromebox/sync-mrchromebox.sh" --dest "${MRCBX_STAGE}"
install -m 0755 "${SCRIPT_DIR}/mrchromebox/run-mrchromebox.sh" "${MRCBX_STAGE}/run-mrchromebox.sh"
install -m 0755 "${SCRIPT_DIR}/mrchromebox/sync-mrchromebox.sh" "${MRCBX_STAGE}/sync-mrchromebox.sh"

echo "=== 6. Building standalone GRUB x86_64 UEFI loader ==="
cat > "${WORK}/grub.cfg" <<'EOF'
insmod part_gpt
insmod fat
insmod search_label
insmod all_video
insmod efi_gop
insmod linux

search --no-floppy --label --set=root FALCO_USB
set gfxmode=auto
set gfxpayload=keep
set timeout=2
set default=0

if [ -f ($root)/falco-payload/grub-extra.cfg ]; then
  source ($root)/falco-payload/grub-extra.cfg
fi

menuentry "Falco ChromeOS Flex Touchpad Fix & BIOS Utility" {
  linux ($root)/boot/vmlinuz-lts loglevel=3 fbcon=nodefer iomem=relaxed vt.global_cursor_default=1 console=tty0
  initrd ($root)/boot/initramfs-falco.gz
}

menuentry "Falco Installer (Verbose Debug)" {
  linux ($root)/boot/vmlinuz-lts loglevel=7 fbcon=nodefer iomem=relaxed vt.global_cursor_default=1 console=tty0 console=ttyS0,115200
  initrd ($root)/boot/initramfs-falco.gz
}

menuentry "Falco Installer (Automated Smoke Test)" {
  linux ($root)/boot/vmlinuz-lts quiet loglevel=3 fbcon=nodefer iomem=relaxed console=ttyS0,115200 falco.smoketest=1
  initrd ($root)/boot/initramfs-falco.gz
}
EOF

grub-mkstandalone \
  --format=x86_64-efi \
  --output="${WORK}/BOOTX64.EFI" \
  "boot/grub/grub.cfg=${WORK}/grub.cfg"
ls -lh "${WORK}/BOOTX64.EFI"

echo "=== 7. Creating ${IMAGE_SIZE_MB} MiB GPT FAT32 UEFI USB image ==="
mkdir -p "$(dirname "${OUTPUT_IMG}")"
rm -f "${OUTPUT_IMG}"
truncate -s "${IMAGE_SIZE_MB}M" "${OUTPUT_IMG}"

# Single GPT EFI System Partition starting at 1 MiB (sector 2048), leaving 1 MiB at end for backup GPT
START_SECTOR=2048
TOTAL_SECTORS=$(( IMAGE_SIZE_MB * 2048 ))
END_SECTOR=$(( TOTAL_SECTORS - 2048 - 1 ))
PART_SECTORS=$(( END_SECTOR - START_SECTOR + 1 ))
PART_BYTES=$(( PART_SECTORS * 512 ))

sgdisk \
  --clear \
  --new=1:${START_SECTOR}:${END_SECTOR} \
  --typecode=1:EF00 \
  --change-name=1:FALCO_USB \
  "${OUTPUT_IMG}" >/dev/null

# Build FAT32 filesystem image without needing losetup/mount
ESP_IMG="${WORK}/esp.img"
truncate -s "${PART_BYTES}" "${ESP_IMG}"
mkfs.vfat -F 32 -n FALCO_USB "${ESP_IMG}" >/dev/null

export MTOOLS_SKIP_CHECK=1
mmd -i "${ESP_IMG}" ::/EFI ::/EFI/BOOT ::/boot ::/falco-payload ::/falco-backups

mcopy -i "${ESP_IMG}" "${WORK}/BOOTX64.EFI"        ::/EFI/BOOT/BOOTX64.EFI
mcopy -i "${ESP_IMG}" "${WORK}/vmlinuz-lts"        ::/boot/vmlinuz-lts
mcopy -i "${ESP_IMG}" "${WORK}/initramfs-falco.gz" ::/boot/initramfs-falco.gz

# Populate writable /falco-payload/ on the USB FAT32 partition
printf '%s\n' "${VERSION}" > "${WORK}/VERSION"
mcopy -i "${ESP_IMG}" "${WORK}/VERSION"                           ::/falco-payload/VERSION
mcopy -i "${ESP_IMG}" "${SCRIPT_DIR}/wizard.py"                   ::/falco-payload/wizard.py
mcopy -i "${ESP_IMG}" "${PAYLOAD_DIR}/install.sh"                 ::/falco-payload/install.sh
mcopy -i "${ESP_IMG}" "${PAYLOAD_DIR}/inject_vbpubk.py"           ::/falco-payload/inject_vbpubk.py
mcopy -i "${ESP_IMG}" "${PAYLOAD_DIR}/crdybootx64-standard.efi"   ::/falco-payload/crdybootx64-standard.efi
mcopy -i "${ESP_IMG}" "${PAYLOAD_DIR}/crdybootx64-devmode.efi"    ::/falco-payload/crdybootx64-devmode.efi
mcopy -i "${ESP_IMG}" "${PAYLOAD_DIR}/SHA256SUMS.txt"             ::/falco-payload/SHA256SUMS.txt
mcopy -i "${ESP_IMG}" "${PAYLOAD_DIR}/LICENSE"                    ::/falco-payload/LICENSE

# Populate writable /falco-mrchromebox/ cache (scripts, utils, Falco Full ROMs)
mcopy -s -i "${ESP_IMG}" "${MRCBX_STAGE}" ::/

echo "--- USB FAT32 contents ---"
mdir -i "${ESP_IMG}" ::/ ::/EFI/BOOT ::/boot ::/falco-payload ::/falco-mrchromebox

# Write ESP partition into the GPT image at sector 2048
dd if="${ESP_IMG}" of="${OUTPUT_IMG}" bs=512 seek="${START_SECTOR}" conv=notrunc status=none

echo "=== Built ${OUTPUT_IMG} ($(du -h "${OUTPUT_IMG}" | cut -f1)) ==="
