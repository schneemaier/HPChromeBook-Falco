# Mini Bootable USB Installer (`falco-usb-installer`)

A tiny (**256 MiB raw / ~70–90 MB zipped**), self-contained UEFI Linux USB image for installing, updating, and managing the **HP Chromebook 14 (`falco`) ChromeOS Flex touchpad fix**—no full Ubuntu Live USB or manual terminal commands required.

> **Disclaimer:** Installing a custom UEFI bootloader modifies your EFI System Partition and UEFI NVRAM boot order. Provided **"AS IS" without warranty of any kind** under the [BSD 3-Clause License](../LICENSE)—use at your own risk.

---

## Features

- **Tiny & Fast:** Boots straight into an interactive menu in ~5 seconds (Alpine Linux LTS + minimal RAM initramfs).
- **Writable Self-Updating USB:** Uses a single writable FAT32 EFI partition (`FALCO_USB`). When booted with internet (Wi-Fi or wired/USB Ethernet), it checks GitHub Releases for a newer version, prompts to update, verifies `SHA256SUMS.txt` + PE32+ binaries, and **saves the new version directly back onto the USB stick** so future boots (even offline) already have it.
- **Version Switcher in Menu:** Includes an option in the main menu to check for updates and download either the **latest** release or any **specific** GitHub Release tag onto the USB.
- **Interactive Install & Default Boot Selection:**
  - Install **Standard** (touchpad fix only — no Dev Mode), **Dev Mode** (touchpad fix + `crosh` `shell` / `sudo`), or **Both** side-by-side.
  - Choose which boot entry should be the **default boot** (`Original ChromeOS Flex`, `Standard Fix`, or `Dev Mode Fix`).
  - Built-in **Re-key** (for future Google `vboot` key rotations) and **Uninstall** options.
- **Safe by Default:** Never touches stock `/efi/boot/*`, and always injects your machine's real production `.vbpubk` key so vboot kernel verification stays enabled.

---

## Step 1: Flash the USB Drive or SD Card

Download **`falco-usb-installer.bin.zip`** from GitHub Releases (or unzip the GitHub Actions artifact first if testing from a branch) and flash it to any **USB drive or SD card (512 MB or larger)**—on HP Chromebook 14 (`falco`), the built-in SD card reader is USB-attached and boots directly from MrChromebox UEFI. *(For SD cards, make sure the physical write-protect slider on the side is unlocked.)*

### Option A: From ChromeOS Flex itself (using Chromebook Recovery Utility)
1. Install/open the **Chromebook Recovery Utility** Chrome extension (with an external USB mouse).
2. Unzip `falco-usb-installer.bin.zip` to extract **`falco-usb-installer.bin`** (Chromebook Recovery Utility accepts `.bin` directly and avoids any ZIP-wrapper issues).
3. Click the gear icon (⚙) → **Use local image** → select **`falco-usb-installer.bin`** and write it to your USB drive or SD card.

### Option B: BalenaEtcher (Windows / macOS / Linux)
1. Open **BalenaEtcher** → **Flash from file** → select **`falco-usb-installer.bin.zip`**.
2. Select your USB drive and click **Flash!**.

### Option C: Rufus (Windows)
1. Unzip `falco-usb-installer.bin.zip` to extract `falco-usb-installer.bin`.
2. Open **Rufus** → **SELECT** → change file filter to *All Files* → pick `falco-usb-installer.bin` → **START**.

### Option D: Linux / macOS Command Line (`dd`)
```bash
# Replace /dev/sdX with your USB stick (verify with lsblk first!)
unzip -p falco-usb-installer.bin.zip | sudo dd of=/dev/sdX bs=4M status=progress conv=fsync
```

---

## Step 2: Boot & Run the Wizard on Your Falco

1. Plug the USB stick into your HP Chromebook 14 (`falco`) and power on.
2. Press **`ESC`** at the MrChromebox splash screen → **Boot Manager** → select your USB drive.
3. The menu starts automatically:
   - **Network & Startup Update Check:** Connect to Wi-Fi (built-in AR9462 Wi-Fi works out of the box) or press **`N`** to install offline using the bundled version. If online and a newer Release exists, accept the prompt to update the USB stick permanently.
   - **Install:** Choose **1) Standard**, **2) Dev Mode**, or **3) Both Side-by-Side**.
   - **Default Boot:** Pick which entry should boot by default (`Standard Fix`, `Dev Mode Fix`, or `Original ChromeOS Flex`).
   - **Reboot:** Press **`R`** to sync, unmount, and reboot—then unplug the USB stick.

---

## Building & Testing Locally (Developers)

```bash
sudo apt-get update
sudo apt-get install -y \
  curl tar cpio gzip dosfstools mtools gdisk \
  grub-efi-amd64-bin grub-common kmod zip python3 \
  qemu-system-x86 ovmf

# Build USB image from a dist/ directory containing crdybootx64-*.efi, SHA256SUMS.txt, install.sh, inject_vbpubk.py, LICENSE
sudo ./usb-installer/build-usb-image.sh \
  --payload-dir dist \
  --version v1.0.0 \
  --output dist/falco-usb-installer.bin

# Run automated QEMU + OVMF UEFI boot smoke test
./usb-installer/test-qemu.sh dist/falco-usb-installer.bin
```
