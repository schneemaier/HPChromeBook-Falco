#!/usr/bin/env bash
# Automated QEMU + OVMF UEFI boot smoke test for falco-usb-installer.bin.
# Injects a temporary grub-extra.cfg into a scratch copy of the USB image so GRUB
# boots the smoke-test entry automatically, then asserts FALCO_USB_SMOKETEST_PASS.

set -euo pipefail

IMG_IN="${1:-}"
[[ -n "${IMG_IN}" && -f "${IMG_IN}" ]] || {
  echo "Usage: $0 <path/to/falco-usb-installer.bin>" >&2
  exit 1
}

for tool in qemu-system-x86_64 mcopy timeout; do
  command -v "${tool}" >/dev/null 2>&1 || {
    echo "ERROR: Missing required tool: ${tool}" >&2
    exit 1
  }
done

# Locate OVMF firmware files on Ubuntu/Debian
OVMF_CODE=""
OVMF_VARS=""
for pair in \
  "/usr/share/OVMF/OVMF_CODE_4M.fd:/usr/share/OVMF/OVMF_VARS_4M.fd" \
  "/usr/share/OVMF/OVMF_CODE.fd:/usr/share/OVMF/OVMF_VARS.fd" \
  "/usr/share/ovmf/OVMF.fd:"
do
  c="${pair%%:*}"
  v="${pair#*:}"
  if [[ -f "${c}" ]]; then
    OVMF_CODE="${c}"
    OVMF_VARS="${v}"
    break
  fi
done
[[ -n "${OVMF_CODE}" ]] || {
  echo "ERROR: Could not locate OVMF UEFI firmware (install ovmf package)" >&2
  exit 1
}

TMP="$(mktemp -d /tmp/falco-qemu-test.XXXXXX)"
cleanup() {
  rm -rf "${TMP}" || true
}
trap cleanup EXIT

TEST_IMG="${TMP}/test-usb.bin"
cp "${IMG_IN}" "${TEST_IMG}"

# Select GRUB menuentry 2 ("Falco Installer (Automated Smoke Test)") with timeout=0
cat > "${TMP}/grub-extra.cfg" <<'EOF'
set timeout=0
set default=2
EOF

# Partition 1 starts at sector 2048 = byte offset 1048576
export MTOOLS_SKIP_CHECK=1
mcopy -o -i "${TEST_IMG}@@1048576" "${TMP}/grub-extra.cfg" ::/falco-payload/grub-extra.cfg

PFLASH_ARGS=()
if [[ -n "${OVMF_VARS}" && -f "${OVMF_VARS}" ]]; then
  cp "${OVMF_VARS}" "${TMP}/OVMF_VARS.fd"
  PFLASH_ARGS=(
    -drive "if=pflash,format=raw,readonly=on,file=${OVMF_CODE}"
    -drive "if=pflash,format=raw,file=${TMP}/OVMF_VARS.fd"
  )
else
  PFLASH_ARGS=(-bios "${OVMF_CODE}")
fi

LOG="${TMP}/qemu-serial.log"
echo "Booting ${IMG_IN} under QEMU + OVMF (${OVMF_CODE})..."

# Run QEMU with USB mass-storage device (just like a real USB stick on Falco)
set +e
timeout 120 qemu-system-x86_64 \
  -machine q35 \
  -m 1024 \
  -smp 2 \
  -no-reboot \
  -display none \
  -serial stdio \
  -monitor none \
  "${PFLASH_ARGS[@]}" \
  -device qemu-xhci \
  -drive "id=usbstick,if=none,format=raw,file=${TEST_IMG}" \
  -device usb-storage,drive=usbstick,bootindex=0 \
  >"${LOG}" 2>&1
QEMU_RC=$?
set -e

echo "=== QEMU Serial Output ==="
cat "${LOG}"
echo "=========================="
echo "QEMU exited with code ${QEMU_RC}"

if grep -q "=== FALCO_USB_SMOKETEST_PASS ===" "${LOG}"; then
  echo "PASS: QEMU + OVMF UEFI boot smoke test succeeded!"
  exit 0
else
  echo "FAIL: Did not observe FALCO_USB_SMOKETEST_PASS in QEMU serial output!" >&2
  exit 1
fi
