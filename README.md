# HPChromeBook-Falco

Resources, firmware backups, and fixes for the **HP Chromebook 14 (`falco`, Intel Haswell Celeron 2955U)** running **MrChromebox UEFI Full ROM firmware** and **ChromeOS Flex**.

## Contents

- **[`flex-crdyboot/`](flex-crdyboot/README.md)** — Automated GitHub Actions build and Ubuntu installer for a patched `crdybootx64.efi` bootloader that fixes the built-in Cypress APA I2C touchpad (`CYAP0000:00`) on ChromeOS Flex 6.12+ (M146+) without modifying the ChromeOS kernel or rootfs:
  - **Standard variant**: touchpad fix only (`initcall_blacklist=chromeos_laptop_init`), keeping vboot signature checks, `dm-verity`, `LoadPin`, `Lockdown`, `Landlock`, and `SELinux` intact.
  - **Dev Mode variant**: touchpad fix + Developer Mode (`cros_debug` and Landlock disabled so `crosh` `shell` + `sudo` work), keeping vboot signature checks intact.
- **`stock-firmware-FALCO-20210828.rom`** — Stock ChromeOS firmware backup (`HWID: FALCO C2B-C6Q-H4N`).
- **`overlay-falco/`, `chipset-hsw/`, `project-freon/`** — Archived legacy ChromiumOS board overlays for reference.
