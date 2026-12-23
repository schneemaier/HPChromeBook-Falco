# ChromeOS Flex Touchpad Fix for HP Chromebook 14 (`falco`)

This folder contains the build workflow scripts and installer to restore the built-in Cypress APA I2C touchpad (`CYAP0000:00`) on an **HP Chromebook 14 (`falco`)** running **ChromeOS Flex (`reven`)** with **MrChromebox UEFI Full ROM firmware**.

---

## Why the Touchpad Stopped Working (Root Cause)

Starting with ChromeOS Flex's upgrade from Linux 6.6 to Linux 6.12 (around M146), the touchpad breaks due to an I2C driver probe collision between ChromeOS's built-in `chromeos_laptop` DMI quirk driver and MrChromebox's ACPI DSDT:

1. ChromeOS Flex 6.12 compiles both `cyapatp` and `chromeos_laptop` **built-in** (`=y`) while `i2c-designware-platform` is a **loadable module** (`=m`).
2. `chromeos_laptop_init` matches `DMI_BIOS_VENDOR="coreboot"` + `DMI_PRODUCT_NAME="Falco"` early at boot and registers an I2C bus notifier.
3. When `i2c-designware-platform` loads `INT33C2:00` (`i2c-8`), `chromeos_laptop` fires **before** ACPI enumerates `CYAP0000:00`, instantiates a legacy DMI client `cyapa 8-0067` with an invalid IRQ, and fails with `-22` (`-EINVAL`) while leaving address `0x67` occupied:
   ```text
   cyapa 8-0067: failed to request threaded irq: -22
   cyapa 8-0067: probe with driver cyapa failed with error -22
   i2c i2c-8: Failed to register i2c client CYAP0000:00 at 0x67 (-16)
   ```
4. MrChromebox's `falco` ACPI table already defines `CYAP0000:00` cleanly with its proper IOAPIC interrupt. Passing `initcall_blacklist=chromeos_laptop_init` on the kernel command line stops `chromeos_laptop` from running so ACPI binds the touchpad cleanly—no custom kernel needed.

---

## How This Solution Works

ChromeOS Flex boots via `crdyboot` (UEFI bootloader), which reads the signed kernel and signed command line from `KERN-A`/`KERN-B` using Google's `vboot` library.

1. **GitHub Actions** ([`.github/workflows/build-crdyboot.yml`](../.github/workflows/build-crdyboot.yml)) compiles upstream Google `crdyboot` with [`patch_crdyboot.py`](patch_crdyboot.py) into **two** `x86_64-unknown-uefi` binaries:
   | Binary | Kernel cmdline appended | Security / Features |
   |---|---|---|
   | **`crdybootx64-standard.efi`** *(Recommended)* | `initcall_blacklist=chromeos_laptop_init` | Touchpad fix only. Keeps **vboot signature check**, `dm-verity`, `LoadPin`, `Lockdown`, `Landlock`, and `SELinux` completely intact. |
   | **`crdybootx64-devmode.efi`** | `initcall_blacklist=chromeos_laptop_init cros_debug lsm=capability,yama,loadpin,safesetid,chromiumos,selinux` | Touchpad fix + Developer Mode (`crosh` `shell` and `sudo` enabled by omitting `landlock`/`lockdown` from `lsm=`). Keeps **vboot signature check**, `dm-verity`, `LoadPin`, and `SELinux` intact. |
2. **At install time (from Ubuntu)**, [`install.sh`](install.sh) + [`inject_vbpubk.py`](inject_vbpubk.py):
   - Extracts Google's real production public key (`.vbpubk` PE section, e.g. `mp-v11`) directly from your existing stock `/efi/boot/crdybootx64.efi`.
   - Injects it into the compiled `crdybootx64-*.efi` binary and verifies it byte-for-byte.
   - Installs the binary to `/efi/falco/crdybootx64-<variant>.efi` on `EFI-SYSTEM` (partition 12), **without touching `/efi/boot/*`**.
   - Registers a persistent UEFI NVRAM entry via `efibootmgr` while keeping the stock `ChromeOS Flex` entry right behind it as a fallback.

Because ChromeOS Flex's kernel and rootfs are **untouched**, automatic ChromeOS Flex OTA updates continue to work normally and survive reboots.

---

## Step 1: Build the Binaries on GitHub Actions

1. Open your repository on GitHub → **Actions** tab → **Build Falco crdyboot (ChromeOS Flex Touchpad Fix)**.
2. Click **Run workflow**:
   - Leave `crdyboot_ref` at the pinned tested upstream commit (or set `main` to track latest upstream).
   - Optionally check **`Publish a GitHub Release with both EFI binaries`** if you want permanent download links under **Releases**.
3. Wait ~3–5 minutes for the workflow to finish, then download the artifact zip (`falco-crdyboot-<sha>.zip`) or the Release files.

The bundle contains:
- `crdybootx64-standard.efi`
- `crdybootx64-devmode.efi`
- `SHA256SUMS.txt`
- `install.sh`
- `inject_vbpubk.py`

---

## Step 2: Install from Ubuntu (Live USB)

Boot your HP Chromebook 14 into Ubuntu (Live USB works—just connect to Wi-Fi or copy the downloaded zip onto the USB), open a terminal, and unzip the artifact:

```bash
unzip falco-crdyboot-*.zip -d falco-crdyboot
cd falco-crdyboot
chmod +x install.sh inject_vbpubk.py
sha256sum -c SHA256SUMS.txt
```

Ensure `efibootmgr` is installed:

```bash
sudo apt update && sudo apt install -y efibootmgr
```

### Option A: Standard (Touchpad Fix Only — No Developer Mode) *(Recommended)*

First test with `--dry-run` (reads ESP read-only, makes no changes):

```bash
sudo ./install.sh --variant standard --dry-run
```

Then install:

```bash
sudo ./install.sh --variant standard
```

### Option B: Developer Mode (Touchpad Fix + `crosh` `shell` / `sudo`)

```bash
sudo ./install.sh --variant devmode --dry-run
sudo ./install.sh --variant devmode
```

### Installing Both Side-by-Side

You can install **both** variants so you can pick either one from MrChromebox's boot menu (`ESC` → Boot Manager):

```bash
sudo ./install.sh --variant devmode
sudo ./install.sh --variant standard   # Installed last -> becomes the default boot entry
```

> **Note:** If auto-detection doesn't find your internal SSD, pass `--disk /dev/sda` explicitly.

---

## Step 3: Verify in ChromeOS Flex

1. Reboot and remove the Ubuntu USB drive.
2. ChromeOS Flex should boot automatically and the built-in touchpad should work immediately at the sign-in screen.
3. To confirm, open `chrome://system` → expand **`dmesg`** and check:
   - `Kernel command line:` ends with `initcall_blacklist=chromeos_laptop_init` (and `cros_debug lsm=...` if using Dev Mode).
   - `input: Cypress APA Trackpad (cyapa)` appears with no `failed to request threaded irq: -22` or `-16` errors.

---

## Maintenance & Troubleshooting

### Booting Stock ChromeOS Flex (Fallback)
Stock `/efi/boot/bootx64.efi` and the `ChromeOS Flex` UEFI entry are never modified. Press **`ESC`** at the MrChromebox splash screen → **Boot Manager** → **`ChromeOS Flex`**.

### If a ChromeOS Flex Update Changes Boot Order
If an update ever moves `ChromeOS Flex` above `ChromeOS Flex (Falco Fix)`:
- Press **`ESC`** at boot → **Boot Maintenance Manager** → **Boot Options** → **Change Boot Order** and move `ChromeOS Flex (Falco Fix)` back to the top (no Ubuntu USB needed).

### If Google Rotates the `vboot` Signing Key (e.g., `mp-v11` → `mp-v12`)
If ChromeOS Flex ever fails to boot via `ChromeOS Flex (Falco Fix)` after a major update because Google rotated its `vboot` public key:
1. Boot Ubuntu Live USB.
2. Run `--rekey` to copy the new production `.vbpubk` from the updated stock `/efi/boot/crdybootx64.efi` into your installed Falco binary (no GitHub rebuild required):
   ```bash
   sudo ./install.sh --rekey
   ```
3. If upstream `crdyboot` itself needs updating (for example, a much larger future kernel), re-run the GitHub Actions workflow with `crdyboot_ref` set to `main` and re-run `install.sh`.

### Complete Uninstall
To remove all custom files and UEFI boot entries cleanly:

```bash
sudo ./install.sh --uninstall
```
