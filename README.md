# HPChromeBook-Falco

Resources and fixes for the **HP Chromebook 14 (`falco`, Intel Haswell Celeron 2955U)** running **MrChromebox UEFI Full ROM firmware** and **ChromeOS Flex**.

## Contents

- **[`usb-installer/`](usb-installer/README.md)** — Mini (<256 MiB raw / ~70–90 MB zipped) bootable UEFI USB installer with an interactive menu, built-in Wi-Fi, persistent self-updates from GitHub Releases (latest or specific version), side-by-side install, and default boot entry selection.
- **[`flex-crdyboot/`](flex-crdyboot/README.md)** — Automated GitHub Actions build and Ubuntu installer for a patched `crdybootx64.efi` bootloader that fixes the built-in Cypress APA I2C touchpad (`CYAP0000:00`) on ChromeOS Flex 6.12+ (M146+) without modifying the ChromeOS kernel or rootfs:
  - **Standard variant**: touchpad fix only (`initcall_blacklist=chromeos_laptop_init`), keeping vboot signature checks, `dm-verity`, `LoadPin`, `Lockdown`, `Landlock`, and `SELinux` intact.
  - **Dev Mode variant**: touchpad fix + Developer Mode (`cros_debug` and Landlock disabled so `crosh` `shell` + `sudo` work), keeping vboot signature checks intact.
- **`overlay-falco/`, `chipset-hsw/`, `project-freon/`** — Archived legacy ChromiumOS board overlays for reference.

## Upstream Kernel Fix Status

An upstream Linux kernel patch fixing the root cause—**`[PATCH] platform/chrome: chromeos_laptop: skip I2C clients already in ACPI`** by Matt DeVillier (MrChromebox)—was submitted on December 25, 2026: [lore.kernel.org/chrome-platform](https://lore.kernel.org/chrome-platform/20261225193536.3188834-1-matt.devillier@gmail.com/T/#u).

- **Safe now and after the patch ships:** This `crdyboot` workaround (`initcall_blacklist=chromeos_laptop_init`) is safe to use while waiting for the upstream kernel patch to land and reach ChromeOS Flex Stable, and **remains completely safe even after the patch is released**. On `falco` with MrChromebox UEFI firmware, the touchpad (`CYAP0000:00`) is defined natively in ACPI, so skipping `chromeos_laptop_init` causes no conflict with the patched kernel.
- **Easy to switch back anytime:** Stock `/efi/boot/*` and the original `ChromeOS Flex` boot entry are never modified. Once a future ChromeOS Flex update includes the upstream kernel fix, you can test native boot (`ESC` → Boot Manager → `ChromeOS Flex`) and optionally switch back to stock boot or uninstall the workaround.

## Credits & Disclosure

The troubleshooting scripts, GitHub Actions workflows, and documentation in [`flex-crdyboot/`](flex-crdyboot/README.md) were created with assistance from **Google Antigravity** and tested/verified on real HP Chromebook 14 (`falco`) hardware.

## License & Disclaimer

Licensed under the [BSD 3-Clause License](LICENSE). Compiled `crdyboot` binaries and the archived board overlays remain under their respective ChromiumOS BSD 3-Clause copyrights.

> **Disclaimer:** This software, bootloader build workflow, and installation instructions modify UEFI boot entries and EFI System Partition files. Everything in this repository is provided **"AS IS" without warranty of any kind** (see [LICENSE](LICENSE))—use at your own risk and always back up important data before making boot changes.
