# ChromeOS Flex Touchpad Fix for HP Chromebook 14 (`falco`)

This folder contains the automated GitHub Actions build workflow and Ubuntu installer to restore the built-in Cypress APA I2C touchpad (`CYAP0000:00`) on an **HP Chromebook 14 (`falco`)** running **ChromeOS Flex (`reven`)** with **MrChromebox UEFI Full ROM firmware**.

> **Disclaimer:** Installing a custom UEFI bootloader modifies your EFI System Partition and UEFI NVRAM boot order. Provided **"AS IS" without warranty of any kind** under the [BSD 3-Clause License](../LICENSE)—use at your own risk.

> **Tip (Easiest Method):** Prefer a guided menu with no Ubuntu Live USB or terminal commands? Use our tiny (~93 MB) bootable USB / SD card installer instead: **[`usb-installer/README.md`](../usb-installer/README.md)**.

---

## Quick Install (from Latest GitHub Release)

You do **not** need to compile anything yourself. Boot your HP Chromebook 14 into an **Ubuntu Live USB** (with Wi-Fi connected) and run:

### 1. Download & Verify the Latest Release Bundle

```bash
curl -fLO https://github.com/schneemaier/HPChromeBook-Falco/releases/latest/download/falco-crdyboot.zip
unzip falco-crdyboot.zip -d falco-crdyboot
cd falco-crdyboot
chmod +x install.sh inject_vbpubk.py
sha256sum -c SHA256SUMS.txt
sudo apt update && sudo apt install -y efibootmgr
```

The zip bundle includes:
- `crdybootx64-standard.efi` — Touchpad fix only *(Recommended)*
- `crdybootx64-devmode.efi` — Touchpad fix + Developer Mode (`crosh` `shell` + `sudo`)
- `SHA256SUMS.txt`
- `install.sh` and `inject_vbpubk.py`

> **Important:** Always install using `install.sh`—do **not** copy the raw `.efi` directly onto your EFI partition. The installer extracts your device's real Google production `.vbpubk` public key from stock `/efi/boot/crdybootx64.efi` and injects it into the custom binary so vboot signature verification remains enabled.

### 2. Choose Your Variant & Install

#### Option A: Standard — Touchpad Fix Only (No Developer Mode) *(Recommended)*

```bash
sudo ./install.sh --variant standard --dry-run
sudo ./install.sh --variant standard
```

#### Option B: Developer Mode — Touchpad Fix + `crosh` `shell` / `sudo`

```bash
sudo ./install.sh --variant devmode --dry-run
sudo ./install.sh --variant devmode
```

#### Installing Both Side-by-Side

You can install **both** variants so you can pick either one from MrChromebox's boot menu (`ESC` → Boot Manager):

```bash
sudo ./install.sh --variant devmode
sudo ./install.sh --variant standard   # Installed last -> becomes the default boot entry
```

> **Note:** If auto-detection doesn't find your internal SSD, pass `--disk /dev/sda` explicitly.

### 3. Reboot & Verify in ChromeOS Flex

1. Reboot and remove the Ubuntu USB drive.
2. ChromeOS Flex should boot automatically and the built-in touchpad should work immediately at the sign-in screen.
3. To confirm, open `chrome://system` → expand **`dmesg`** and check:
   - `Kernel command line:` ends with `initcall_blacklist=chromeos_laptop_init` (and `cros_debug lsm=...` if using Dev Mode).
   - `input: Cypress APA Trackpad (cyapa)` appears with no `failed to request threaded irq: -22` or `-16` errors.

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

### Upstream Kernel Fix Status

An upstream Linux kernel patch fixing this race condition—**`[PATCH] platform/chrome: chromeos_laptop: skip I2C clients already in ACPI`** by Matt DeVillier (MrChromebox)—was submitted on December 25, 2026: [lore.kernel.org/chrome-platform](https://lore.kernel.org/chrome-platform/20261225193536.3188834-1-matt.devillier@gmail.com/T/#u).

- **Safe before and after the patch is released:** Using this `crdyboot` workaround (`initcall_blacklist=chromeos_laptop_init`) is safe until the upstream fix reaches ChromeOS Flex Stable **and remains completely safe even after that update ships**. On `falco` with MrChromebox UEFI, `chromeos_laptop` has no remaining non-ACPI hardware to initialize, so keeping `initcall_blacklist=chromeos_laptop_init` active causes no issues with a patched kernel.
- **Switching back later:** Because stock `/efi/boot/*` and the original `ChromeOS Flex` UEFI entry are untouched, you can test whether a future ChromeOS Flex release fixes the touchpad natively (`ESC` → Boot Manager → `ChromeOS Flex`) and then switch back or run `sudo ./install.sh --uninstall` (or use the USB installer's Uninstall option) whenever you wish.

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

### Complete Uninstall
To remove all custom files and UEFI boot entries cleanly:

```bash
sudo ./install.sh --uninstall
```

---

## Building & Publishing Releases (Maintainers)

- **CI builds:** Pushes to `main` touching `flex-crdyboot/` or [`.github/workflows/build-crdyboot.yml`](../.github/workflows/build-crdyboot.yml) build and verify both variants as Actions artifacts without publishing a Release.
- **Publishing a new Release:**
  - **Tag push (recommended):** Push a `v*` tag (for example `git tag v1.0.0 && git push origin v1.0.0`). GitHub Actions automatically builds both variants, bundles `falco-crdyboot.zip`, and publishes the GitHub Release.
  - **Manual dispatch:** Open **Actions → Build Falco crdyboot → Run workflow**, optionally set `crdyboot_ref` (e.g. `main` or a commit SHA), and check **`Publish a GitHub Release`**.
- **Monthly upstream monitoring:** [`.github/workflows/check-upstream-crdyboot.yml`](../.github/workflows/check-upstream-crdyboot.yml) runs on the 1st of each month (and can also be triggered manually). When new commits appear in upstream `chromiumos/platform/crdyboot`, it runs an automated test patch + compile against upstream `main` and opens (or updates) a GitHub Issue labeled `upstream-update` with the build result and commit summary.
