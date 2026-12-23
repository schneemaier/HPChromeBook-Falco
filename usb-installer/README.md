# All-in-One Bootable USB / SD Installer (`falco-usb-installer`)

A tiny (**256 MiB raw / ~100 MB zipped**), self-contained UEFI Linux USB/SD image for **HP Chromebook 14 (`falco`)** that handles **both**:
1. **Flashing / updating MrChromebox UEFI Full ROM BIOS** (even offline—includes MrChromebox's official Firmware Utility scripts, utilities, and verified Falco Full ROM images, plus saves stock BIOS backups directly into `/falco-backups/` on the USB/SD stick).
2. **Installing & managing the ChromeOS Flex 6.12+ touchpad fix** (`crdybootx64`, Standard or Dev Mode, side-by-side install, default boot entry selection, re-keying, and persistent self-updates).

> **Disclaimer:** Flashing custom UEFI firmware (`flashrom`) carries brick risk if interrupted or misconfigured, and installing a custom UEFI bootloader modifies your EFI System Partition and UEFI NVRAM boot order. Everything is provided **"AS IS" without warranty of any kind** under the [BSD 3-Clause License](../LICENSE)—use at your own risk.
>
> **Attribution:** The bundled Firmware Utility scripts and coreboot/EDK2 Full ROM firmware are created by **MrChromebox** ([mrchromebox.tech](https://mrchromebox.tech) / [MrChromebox/scripts](https://github.com/MrChromebox/scripts)).

---

## What's Stored on the Writable `FALCO_USB` FAT32 Partition

| Folder | Contents |
|---|---|
| `/EFI/BOOT/` & `/boot/` | Minimal Alpine Linux 6.12 LTS UEFI boot environment (`iomem=relaxed`, `simpledrm`, `ath9k` Wi-Fi, `efibootmgr`, `dmidecode`, GNU `tar`). |
| `/falco-payload/` | Writable `crdybootx64-standard.efi`, `crdybootx64-devmode.efi`, `SHA256SUMS.txt`, `install.sh`, `inject_vbpubk.py`, `wizard.py`, `VERSION`, `LICENSE`. |
| `/falco-mrchromebox/` | Writable offline cache of MrChromebox's official scripts, musl & ChromeOS utilities (`flashrom`, `cbfstool`, `gbb_utility`), verified Falco UEFI Full ROM(s), `run-mrchromebox.sh`, and `sync-mrchromebox.sh`. |
| `/falco-backups/` | Where your personal stock BIOS backup (`stock-firmware-FALCO-*.rom`) is saved safely on your own USB/SD card. |

---

## Step 1: Flash the USB Drive or SD Card

Download **`falco-usb-installer.bin.zip`** from GitHub Releases (or unzip the GitHub Actions artifact first if testing from a branch) and flash it to any **USB drive or SD card (512 MB or larger)**—on HP Chromebook 14 (`falco`), the built-in SD card reader is USB-attached and boots directly from MrChromebox UEFI. *(For SD cards, make sure the physical write-protect slider on the side is unlocked.)*

### Option A: From ChromeOS / ChromeOS Flex (Chromebook Recovery Utility)
1. Install/open the **Chromebook Recovery Utility** Chrome extension.
2. Unzip `falco-usb-installer.bin.zip` to extract **`falco-usb-installer.bin`**.
3. Click the gear icon (⚙) → **Use local image** → select **`falco-usb-installer.bin`** and write it to your USB drive or SD card.

### Option B: BalenaEtcher (Windows / macOS / Linux)
1. Open **BalenaEtcher** → **Flash from file** → select **`falco-usb-installer.bin.zip`**.
2. Select your USB drive or SD card and click **Flash!**.

### Option C: Rufus (Windows)
1. Unzip `falco-usb-installer.bin.zip` to extract `falco-usb-installer.bin`.
2. Open **Rufus** → **SELECT** → change file filter to *All Files* → pick `falco-usb-installer.bin` → **START**.

### Option D: Linux / macOS Command Line (`dd`)
```bash
# Replace /dev/sdX with your USB/SD device (verify with lsblk first!)
unzip -p falco-usb-installer.bin.zip | sudo dd of=/dev/sdX bs=4M status=progress conv=fsync
```

---

## Step 2 (Vanilla Stock Falco Only): Flash MrChromebox UEFI BIOS

> **Why can't a vanilla Falco boot this USB/SD directly first?** Stock ChromeOS firmware does not support UEFI booting. You run MrChromebox's script from stock ChromeOS Developer Mode once, using the **exact same** `FALCO_USB` card/stick—and after MrChromebox UEFI is flashed, the Falco boots directly from this same USB/SD stick!

1. **Remove the hardware Write-Protect (WP) screw** inside your HP Chromebook 14 (`falco`) (see [docs.mrchromebox.tech](https://docs.mrchromebox.tech/docs/fwscript.html)).
2. Put the Chromebook into **Developer Mode** (`Esc + Refresh + Power`, then `Ctrl+D`).
3. Insert this **`FALCO_USB`** SD card or USB stick into the Falco.
4. At the ChromeOS sign-in screen (or logged in), press **`Ctrl + Alt + F2`** (`→` key) to open VT-2, log in as `chronos`, and run:
   ```bash
   sudo bash /media/removable/FALCO_USB/falco-mrchromebox/run-mrchromebox.sh
   ```
   *(If ChromeOS hasn't auto-mounted the card in VT-2 yet, mount it first:)*
   ```bash
   sudo mkdir -p /tmp/falco_usb && sudo mount -L FALCO_USB /tmp/falco_usb
   sudo bash /tmp/falco_usb/falco-mrchromebox/run-mrchromebox.sh
   ```
5. Choose **Offline** (uses the verified Falco Full ROM cached right on the USB/SD stick—no Wi-Fi required!) or **Online / Update Cache**.
6. In MrChromebox's menu, choose **Install/Update UEFI (Full ROM) Firmware**. When asked to back up your stock firmware, choose **Yes**—it will save `stock-firmware-FALCO-*.rom` directly into `/falco-backups/` on this USB/SD stick!
7. Reboot and install **ChromeOS Flex** onto the internal SSD using a standard ChromeOS Flex installer USB.

---

## Step 3: Boot This Same USB/SD to Install the Touchpad Fix (or Update BIOS Later)

1. Plug this **`FALCO_USB`** SD card or USB stick into your Falco and power on.
2. Press **`ESC`** at the MrChromebox splash screen → **Boot Manager** → select your USB drive / SD card.
3. Follow the interactive menu:
   - **Startup Wi-Fi & Self-Update:** Optionally connect to built-in `ath9k` Wi-Fi; if a newer `crdyboot` Release exists, it prompts to download, verify, and **persistently update `/falco-payload/` on the USB/SD stick**.
   - **Touchpad Fix (Options 1–3):** Install **Standard** (touchpad fix only), **Dev Mode** (`crosh` `shell` + `sudo`), or **Both** side-by-side, then pick your **default boot entry** (`Standard Fix`, `Dev Mode Fix`, or `Original ChromeOS Flex`).
   - **Check for Updates (Option 5):** Download the latest or any specific `crdyboot` Release onto the USB/SD stick.
   - **MrChromebox BIOS Utility (Option 8):** Update or re-flash MrChromebox UEFI BIOS **offline** (using cached Falco ROM), **update** the cached MrChromebox ROM & scripts on the USB/SD stick online, run MrChromebox online, or view saved backups in `/falco-backups/`.
   - **Reboot (`R`):** Cleanly syncs and unmounts the USB/SD stick before rebooting.

---

## Building & Testing Locally (Developers)

```bash
sudo apt-get update
sudo apt-get install -y \
  curl tar cpio gzip dosfstools mtools gdisk \
  grub-efi-amd64-bin grub-common kmod zip python3 \
  qemu-system-x86 ovmf

# Build USB/SD image (automatically caches MrChromebox scripts, tools, and Falco ROMs)
sudo ./usb-installer/build-usb-image.sh \
  --payload-dir dist \
  --version v1.0.0 \
  --output dist/falco-usb-installer.bin

# Run automated QEMU + OVMF UEFI boot smoke test (verifies fb0, efibootmgr, /dev/fd,
# iomem=relaxed, Falco ROM SHA-1, and musl flashrom/cbfstool/gbb_utility execution)
./usb-installer/test-qemu.sh dist/falco-usb-installer.bin
```
