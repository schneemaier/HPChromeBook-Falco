#!/usr/bin/env python3
"""Interactive USB installer wizard for HP Chromebook 14 (Falco) ChromeOS Flex fix.

Runs on the minimal Alpine UEFI USB image. Manages:
  - Optional Wi-Fi / wired networking
  - Automatic startup check for newer GitHub Releases + persistent USB self-update
  - Manual update / version switcher (latest or specific GitHub Release)
  - Installing Standard, Dev Mode, or Both crdyboot variants via install.sh
  - Selecting the default UEFI boot entry (Original, Standard Fix, or Dev Mode Fix)
  - Re-keying after Google vboot key rotation and clean uninstallation
  - Automated QEMU + OVMF smoke testing (--smoke-test)
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

GITHUB_REPO = os.environ.get("FALCO_GITHUB_REPO", "schneemaier/HPChromeBook-Falco")
USB_MOUNT = pathlib.Path(os.environ.get("FALCO_USB_MOUNT", "/mnt/usb"))
PAYLOAD_DIR = pathlib.Path(os.environ.get("FALCO_PAYLOAD_DIR", str(USB_MOUNT / "falco-payload")))
MRCBX_DIR = pathlib.Path(os.environ.get("FALCO_MRCBX_DIR", str(USB_MOUNT / "falco-mrchromebox")))
BACKUP_DIR = pathlib.Path(os.environ.get("FALCO_BACKUP_DIR", str(USB_MOUNT / "falco-backups")))

LABEL_ORIGINAL = "ChromeOS Flex"
LABEL_STANDARD = "ChromeOS Flex (Falco Fix)"
LABEL_DEVMODE = "ChromeOS Flex (Falco Fix + DevMode)"


def clear_screen() -> None:
    if sys.stdout.isatty():
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()


def pause(msg: str = "Press Enter to continue...") -> None:
    try:
        input(f"\n{msg}")
    except EOFError:
        pass


def ask(prompt: str, default: str = "") -> str:
    try:
        val = input(prompt).strip()
    except EOFError:
        return default
    return val if val else default


def ask_yes_no(prompt: str, default_yes: bool = True) -> bool:
    hint = "[Y/n]" if default_yes else "[y/N]"
    while True:
        ans = ask(f"{prompt} {hint}: ").lower()
        if not ans:
            return default_yes
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False
        print("Please answer y or n.")


def run_cmd(
    cmd: list[str],
    *,
    capture: bool = False,
    check: bool = False,
    timeout: int | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        text=True,
        capture_output=capture,
        check=check,
        timeout=timeout,
    )


def get_local_version(payload_dir: pathlib.Path) -> str:
    vf = payload_dir / "VERSION"
    if vf.is_file():
        return vf.read_text(encoding="utf-8").strip() or "unknown"
    return "unknown"


def is_usb_writable(payload_dir: pathlib.Path) -> bool:
    test_file = payload_dir / ".write_probe"
    try:
        test_file.write_text("ok", encoding="utf-8")
        test_file.unlink()
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Networking (Ethernet + Wi-Fi)
# ---------------------------------------------------------------------------


def list_net_interfaces() -> tuple[list[str], list[str]]:
    """Return (wired_ifaces, wifi_ifaces)."""
    wired: list[str] = []
    wifi: list[str] = []
    net_dir = pathlib.Path("/sys/class/net")
    if not net_dir.is_dir():
        return wired, wifi
    for iface_dir in sorted(net_dir.iterdir()):
        name = iface_dir.name
        if name == "lo":
            continue
        if (iface_dir / "wireless").is_dir() or (iface_dir / "phy80211").exists():
            wifi.append(name)
        else:
            wired.append(name)
    return wired, wifi


def has_internet() -> bool:
    if not shutil.which("curl"):
        return False
    try:
        res = run_cmd(
            [
                "curl",
                "-fsSL",
                "--connect-timeout",
                "4",
                "--max-time",
                "6",
                "-H",
                "Accept: application/vnd.github+json",
                "-H",
                "User-Agent: falco-usb-installer",
                f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
            ],
            capture=True,
            timeout=8,
        )
        return res.returncode == 0
    except Exception:
        return False


def try_wired_dhcp() -> bool:
    wired, _ = list_net_interfaces()
    if not wired:
        return False
    for iface in wired:
        run_cmd(["ip", "link", "set", iface, "up"], capture=True)
    # Give carrier a moment
    time.sleep(1)
    for iface in wired:
        carrier_file = pathlib.Path(f"/sys/class/net/{iface}/carrier")
        try:
            if carrier_file.read_text().strip() == "1":
                print(f"Detected wired link on {iface}; requesting IP via DHCP...")
                if shutil.which("dhcpcd"):
                    run_cmd(["dhcpcd", "-4", "-t", "10", iface], capture=True, timeout=15)
                elif shutil.which("udhcpc"):
                    run_cmd(["udhcpc", "-i", iface, "-n", "-q", "-t", "5"], capture=True, timeout=15)
                if has_internet():
                    return True
        except OSError:
            continue
    return False


def scan_wifi(iface: str) -> list[tuple[str, str]]:
    """Return list of (ssid, signal_dbm) sorted by strongest signal."""
    run_cmd(["ip", "link", "set", iface, "up"], capture=True)
    res = run_cmd(["iw", "dev", iface, "scan"], capture=True, timeout=20)
    if res.returncode != 0:
        return []

    networks: dict[str, float] = {}
    cur_sig = -100.0
    for line in res.stdout.splitlines():
        s = line.strip()
        if s.startswith("BSS "):
            cur_sig = -100.0
        elif s.startswith("signal:"):
            m = re.search(r"(-?\d+(?:\.\d+)?)", s)
            if m:
                cur_sig = float(m.group(1))
        elif s.startswith("SSID:"):
            ssid = s[len("SSID:") :].strip()
            if ssid and "\\x00" not in ssid:
                if ssid not in networks or cur_sig > networks[ssid]:
                    networks[ssid] = cur_sig

    ranked = sorted(networks.items(), key=lambda kv: kv[1], reverse=True)
    return [(ssid, f"{sig:.0f} dBm") for ssid, sig in ranked[:20]]


def setup_wifi_interactive() -> bool:
    _, wifi_ifaces = list_net_interfaces()
    if not wifi_ifaces:
        print("No Wi-Fi adapters detected.")
        return False

    iface = wifi_ifaces[0]
    print(f"\nScanning for Wi-Fi networks on {iface}...")
    # Unblock rfkill if blocked
    if shutil.which("rfkill"):
        run_cmd(["rfkill", "unblock", "wifi"], capture=True)
    nets = scan_wifi(iface)

    if nets:
        print("\nAvailable Wi-Fi networks:")
        for idx, (ssid, sig) in enumerate(nets, start=1):
            print(f"  {idx:2d}) {ssid}  ({sig})")
        print("   M) Enter SSID manually")
        print("   C) Cancel / stay offline")
        choice = ask("\nSelect network [1-N / M / C]: ").strip()
        if choice.lower() in ("c", ""):
            return False
        if choice.lower() == "m":
            ssid = ask("Wi-Fi SSID: ")
        elif choice.isdigit() and 1 <= int(choice) <= len(nets):
            ssid = nets[int(choice) - 1][0]
        else:
            print("Invalid selection.")
            return False
    else:
        print("No networks found in scan (you can still enter an SSID manually).")
        ssid = ask("Wi-Fi SSID (or leave blank to cancel): ")
        if not ssid:
            return False

    try:
        psk = getpass.getpass(f"Password for '{ssid}' (leave blank for open network, hidden): ")
    except EOFError:
        psk = ""

    wpa_conf = pathlib.Path("/tmp/falco-wpa.conf")
    if psk:
        # Use wpa_passphrase so special chars/quoting are handled safely
        res = run_cmd(["wpa_passphrase", ssid, psk], capture=True)
        if res.returncode != 0:
            print(f"wpa_passphrase failed: {res.stderr.strip()}")
            return False
        wpa_conf.write_text(res.stdout, encoding="utf-8")
    else:
        escaped = ssid.replace("\\", "\\\\").replace('"', '\\"')
        wpa_conf.write_text(
            f'network={{\n  ssid="{escaped}"\n  key_mgmt=NONE\n}}\n',
            encoding="utf-8",
        )

    print(f"\nConnecting to '{ssid}' on {iface}...")
    run_cmd(["killall", "wpa_supplicant"], capture=True)
    run_cmd(["killall", "dhcpcd"], capture=True)
    time.sleep(0.5)

    res = run_cmd(
        ["wpa_supplicant", "-B", "-i", iface, "-c", str(wpa_conf)],
        capture=True,
        timeout=15,
    )
    if res.returncode != 0:
        print(f"wpa_supplicant failed: {res.stderr.strip() or res.stdout.strip()}")
        return False

    # Wait up to 12 seconds for association
    associated = False
    for _ in range(12):
        link = run_cmd(["iw", "dev", iface, "link"], capture=True)
        if "Connected to" in link.stdout:
            associated = True
            break
        time.sleep(1)

    if not associated:
        print("Timed out waiting for Wi-Fi association (check password/signal).")
        return False

    print("Wi-Fi associated! Requesting IP address via DHCP...")
    if shutil.which("dhcpcd"):
        run_cmd(["dhcpcd", "-4", "-t", "15", iface], capture=True, timeout=20)
    elif shutil.which("udhcpc"):
        run_cmd(["udhcpc", "-i", iface, "-n", "-q", "-t", "8"], capture=True, timeout=20)

    if has_internet():
        print("Connected to the internet!")
        return True
    print("Got Wi-Fi link, but could not reach GitHub API (check DNS/captive portal).")
    return False


# ---------------------------------------------------------------------------
# GitHub Release Update / Version Switcher (persists to USB!)
# ---------------------------------------------------------------------------


def curl_json(url: str) -> object:
    res = run_cmd(
        [
            "curl",
            "-fsSL",
            "--connect-timeout",
            "8",
            "--max-time",
            "20",
            "-H",
            "Accept: application/vnd.github+json",
            "-H",
            "User-Agent: falco-usb-installer",
            url,
        ],
        capture=True,
        timeout=25,
    )
    if res.returncode != 0:
        raise RuntimeError(f"HTTP request failed for {url}: {res.stderr.strip()}")
    return json.loads(res.stdout)


def find_zip_asset(release_obj: dict) -> str | None:
    for asset in release_obj.get("assets", []):
        if asset.get("name") == "falco-crdyboot.zip":
            return asset.get("browser_download_url")
    return None


def fetch_latest_release() -> tuple[str, str]:
    obj = curl_json(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest")
    assert isinstance(obj, dict)
    tag = obj["tag_name"]
    url = find_zip_asset(obj)
    if not url:
        raise RuntimeError(f"Release {tag} does not contain falco-crdyboot.zip")
    return tag, url


def fetch_release_by_tag(tag: str) -> tuple[str, str]:
    obj = curl_json(f"https://api.github.com/repos/{GITHUB_REPO}/releases/tags/{tag}")
    assert isinstance(obj, dict)
    actual_tag = obj["tag_name"]
    url = find_zip_asset(obj)
    if not url:
        raise RuntimeError(f"Release {actual_tag} does not contain falco-crdyboot.zip")
    return actual_tag, url


def fetch_release_list() -> list[tuple[str, str, str]]:
    """Return list of (tag, published_date, zip_url)."""
    arr = curl_json(f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=15")
    assert isinstance(arr, list)
    out: list[tuple[str, str, str]] = []
    for rel in arr:
        if rel.get("draft"):
            continue
        url = find_zip_asset(rel)
        if url:
            tag = rel["tag_name"]
            pub = (rel.get("published_at") or "")[:10]
            out.append((tag, pub, url))
    return out


def verify_sha256sums(staging_dir: pathlib.Path) -> None:
    sums_file = staging_dir / "SHA256SUMS.txt"
    if not sums_file.is_file():
        raise RuntimeError("Downloaded bundle is missing SHA256SUMS.txt")
    for line in sums_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        expected_hash = parts[0].lower()
        filename = parts[-1].lstrip("*")
        fpath = staging_dir / filename
        if not fpath.is_file():
            raise RuntimeError(f"Missing expected file in zip: {filename}")
        actual_hash = hashlib.sha256(fpath.read_bytes()).hexdigest().lower()
        if actual_hash != expected_hash:
            raise RuntimeError(
                f"SHA-256 mismatch for {filename}: expected {expected_hash}, got {actual_hash}"
            )


def download_and_update_usb(tag: str, zip_url: str, payload_dir: pathlib.Path) -> bool:
    print(f"\nDownloading {tag} from:\n  {zip_url}")
    with tempfile.TemporaryDirectory(prefix="falco-upd-") as td:
        td_path = pathlib.Path(td)
        zip_path = td_path / "falco-crdyboot.zip"
        staging = td_path / "extracted"
        staging.mkdir()

        res = run_cmd(
            [
                "curl",
                "-fL",
                "--connect-timeout",
                "10",
                "--max-time",
                "120",
                "--progress-bar",
                "-o",
                str(zip_path),
                zip_url,
            ]
        )
        if res.returncode != 0:
            print("ERROR: Download failed.")
            return False

        print("Extracting and verifying downloaded release...")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(staging)

        verify_sha256sums(staging)

        injector = staging / "inject_vbpubk.py"
        if not injector.is_file():
            injector = payload_dir / "inject_vbpubk.py"

        for variant in ("standard", "devmode"):
            efi = staging / f"crdybootx64-{variant}.efi"
            if not efi.is_file():
                raise RuntimeError(f"Downloaded zip missing crdybootx64-{variant}.efi")
            vres = run_cmd(
                [sys.executable, str(injector), "verify", "--efi", str(efi), "--variant", variant],
                capture=True,
            )
            if vres.returncode != 0:
                raise RuntimeError(
                    f"Binary verification failed for {variant}: {vres.stderr.strip()}"
                )

        if not is_usb_writable(payload_dir):
            print(
                f"WARNING: {payload_dir} is not writable; cannot persist update to USB."
            )
            return False

        # Atomically replace payload files on the USB stick
        update_files = [
            "crdybootx64-standard.efi",
            "crdybootx64-devmode.efi",
            "SHA256SUMS.txt",
            "install.sh",
            "inject_vbpubk.py",
            "LICENSE",
        ]
        for fname in update_files:
            src = staging / fname
            if src.is_file():
                dst = payload_dir / fname
                shutil.copy2(src, dst)
                if fname.endswith((".sh", ".py")):
                    try:
                        dst.chmod(0o755)
                    except OSError:
                        pass

        (payload_dir / "VERSION").write_text(f"{tag}\n", encoding="utf-8")
        run_cmd(["sync"])
        print(f"\nSUCCESS: USB payload updated persistently to {tag}!")
        print("Next time you boot this USB (even offline), it will already have this version.")
        return True


def startup_update_check(payload_dir: pathlib.Path) -> None:
    current = get_local_version(payload_dir)
    print(f"Checking GitHub ({GITHUB_REPO}) for updates (USB has {current})...")
    try:
        latest_tag, zip_url = fetch_latest_release()
    except Exception as exc:
        print(f"Could not check for updates: {exc}")
        return

    if latest_tag == current:
        print(f"USB is already up to date ({current}).")
        return

    print(f"\n*** New version available: {latest_tag} (USB currently has {current}) ***")
    if ask_yes_no(f"Download {latest_tag} and update this USB stick now?", default_yes=True):
        try:
            download_and_update_usb(latest_tag, zip_url, payload_dir)
        except Exception as exc:
            print(f"ERROR updating USB payload: {exc}")
            print(f"Continuing with existing USB version ({current}).")


def interactive_update_menu(payload_dir: pathlib.Path) -> None:
    if not has_internet():
        print("\nNo internet connection detected.")
        if ask_yes_no("Connect to Wi-Fi now?", default_yes=True):
            if not setup_wifi_interactive():
                pause()
                return
        else:
            return

    current = get_local_version(payload_dir)
    print(f"\nFetching releases from github.com/{GITHUB_REPO}...")
    try:
        releases = fetch_release_list()
    except Exception as exc:
        print(f"ERROR fetching releases: {exc}")
        pause()
        return

    if not releases:
        print("No releases containing falco-crdyboot.zip were found.")
        pause()
        return

    print(f"\nCurrent USB payload version: {current}\n")
    print("Available GitHub Releases:")
    for idx, (tag, pub, _) in enumerate(releases, start=1):
        markers = []
        if idx == 1:
            markers.append("latest")
        if tag == current:
            markers.append("installed on USB")
        badge = f"  [{', '.join(markers)}]" if markers else ""
        print(f"  {idx:2d}) {tag:<16s} ({pub}){badge}")

    print("\n   L) Download latest release")
    print("   T) Enter a specific release tag manually")
    print("   B) Back to main menu")

    choice = ask("\nChoose option [L / 1-N / T / B]: ").strip()
    if choice.lower() in ("b", ""):
        return

    try:
        if choice.lower() == "l":
            tag, _, url = releases[0]
        elif choice.lower() == "t":
            wanted = ask("Enter exact release tag (e.g. v1.0.0): ").strip()
            if not wanted:
                return
            tag, url = fetch_release_by_tag(wanted)
        elif choice.isdigit() and 1 <= int(choice) <= len(releases):
            tag, _, url = releases[int(choice) - 1]
        else:
            print("Invalid selection.")
            pause()
            return

        if tag == current:
            if not ask_yes_no(f"USB already has {tag}. Re-download and refresh it anyway?", default_yes=False):
                return
        download_and_update_usb(tag, url, payload_dir)
    except Exception as exc:
        print(f"ERROR: {exc}")
    pause()


# ---------------------------------------------------------------------------
# UEFI Boot Entry Inspection & Default Boot Selector (Option A)
# ---------------------------------------------------------------------------


def parse_efibootmgr() -> tuple[list[str], dict[str, tuple[str, str]]]:
    """Return (boot_order, {bootnum: (label, raw_detail)})."""
    res = run_cmd(["efibootmgr", "-v"], capture=True)
    if res.returncode != 0:
        raise RuntimeError(f"efibootmgr failed: {res.stderr.strip() or res.stdout.strip()}")

    boot_order: list[str] = []
    entries: dict[str, tuple[str, str]] = {}

    for line in res.stdout.splitlines():
        m_order = re.match(r"^BootOrder:\s*(.+)$", line)
        if m_order:
            boot_order = [x.strip().upper() for x in m_order.group(1).split(",") if x.strip()]
            continue
        m_entry = re.match(r"^Boot([0-9A-Fa-f]{4})\*?\s+([^\t]+)(?:\t(.*))?$", line)
        if m_entry:
            num = m_entry.group(1).upper()
            label = m_entry.group(2).strip()
            detail = (m_entry.group(3) or "").strip()
            entries[num] = (label, detail)

    return boot_order, entries


def find_chromeos_entries(
    entries: dict[str, tuple[str, str]],
) -> list[tuple[str, str, str]]:
    """Return list of (kind, bootnum, label) for Original, Standard, DevMode."""
    found: list[tuple[str, str, str]] = []
    seen_nums: set[str] = set()

    def match_one(kind: str, exact_label: str, path_substr: str) -> None:
        for num, (label, detail) in entries.items():
            if num in seen_nums:
                continue
            if label == exact_label or path_substr.lower() in detail.lower():
                found.append((kind, num, label))
                seen_nums.add(num)
                return

    match_one("Standard Fix (No Dev Mode)", LABEL_STANDARD, r"falco\crdybootx64-standard.efi")
    match_one("Dev Mode Fix", LABEL_DEVMODE, r"falco\crdybootx64-devmode.efi")
    match_one("Original ChromeOS Flex", LABEL_ORIGINAL, r"\efi\boot\bootx64.efi")
    return found


def set_default_bootnum(target_num: str, current_order: list[str]) -> None:
    target_num = target_num.upper()
    new_order = [target_num] + [b for b in current_order if b != target_num]
    order_str = ",".join(new_order)
    res = run_cmd(["efibootmgr", "--bootorder", order_str], capture=True)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to set BootOrder: {res.stderr.strip() or res.stdout.strip()}")


def prompt_default_boot() -> None:
    try:
        boot_order, entries = parse_efibootmgr()
    except Exception as exc:
        print(f"ERROR reading UEFI boot entries: {exc}")
        return

    cros_entries = find_chromeos_entries(entries)
    if not cros_entries:
        print("No ChromeOS Flex UEFI boot entries found.")
        return

    current_default = boot_order[0] if boot_order else ""
    print("\n============================================================")
    print("  Select Default Boot Entry")
    print("============================================================")
    for idx, (kind, num, label) in enumerate(cros_entries, start=1):
        star = "  <-- CURRENT DEFAULT" if num == current_default else ""
        print(f"  {idx}) {label:<36s} [Boot{num}] ({kind}){star}")
    print("  K) Keep current default")

    choice = ask(f"\nWhich option should boot by default? [1-{len(cros_entries)} / K]: ").strip()
    if choice.lower() in ("k", ""):
        print("Keeping current default boot entry.")
        return

    if choice.isdigit() and 1 <= int(choice) <= len(cros_entries):
        kind, num, label = cros_entries[int(choice) - 1]
        try:
            set_default_bootnum(num, boot_order)
            print(f"\nDefault boot set to: {label} (Boot{num})")
            new_order, _ = parse_efibootmgr()
            print(f"Updated BootOrder: {','.join(new_order)}")
        except Exception as exc:
            print(f"ERROR updating BootOrder: {exc}")
    else:
        print("Invalid selection; boot order unchanged.")


# ---------------------------------------------------------------------------
# Installer Invocation
# ---------------------------------------------------------------------------


def run_install_sh(payload_dir: pathlib.Path, extra_args: list[str]) -> bool:
    install_sh = payload_dir / "install.sh"
    if not install_sh.is_file():
        print(f"ERROR: Missing {install_sh}")
        return False
    cmd = ["bash", str(install_sh), *extra_args]
    print(f"\nRunning: {' '.join(cmd)}\n")
    res = subprocess.run(cmd, cwd=str(payload_dir))
    return res.returncode == 0


def get_mrchromebox_version(mrcbx_dir: pathlib.Path) -> str:
    vf = mrcbx_dir / "VERSION"
    if vf.is_file():
        return vf.read_text(encoding="utf-8").strip() or "unknown"
    return "not cached"


def mrchromebox_menu(mrcbx_dir: pathlib.Path, backup_dir: pathlib.Path) -> None:
    runner = mrcbx_dir / "run-mrchromebox.sh"
    if not runner.is_file():
        print(f"ERROR: Missing {runner}")
        pause()
        return

    while True:
        clear_screen()
        ver = get_mrchromebox_version(mrcbx_dir)
        roms = sorted(mrcbx_dir.glob("firmware/full_rom/**/coreboot_edk2-falco-*.rom"))
        backups = sorted(backup_dir.glob("*.rom")) if backup_dir.is_dir() else []

        print("============================================================")
        print("  MrChromebox UEFI Firmware Utility (Falco All-in-One)")
        print("============================================================")
        print(f"  Cached on USB/SD : {ver}")
        print(f"  Cached Falco ROMs: {len(roms)}")
        for r in roms:
            print(f"    - {r.parent.name}/{r.name}")
        print(f"  Saved Backups    : {len(backups)} (in {backup_dir})")
        print("  Attribution      : https://mrchromebox.tech")
        print("============================================================")
        print(
            """
    1) Run MrChromebox OFFLINE (use cached Falco ROM & tools on USB/SD)
    2) Update Cached MrChromebox Scripts & Falco ROM on USB/SD (Online)
    3) Run MrChromebox ONLINE  (latest directly from mrchromebox.tech)
    4) List Saved BIOS Backups on USB/SD
    B) Back to Main Menu
"""
        )
        choice = ask("Select an option [1-4 / B]: ").strip().lower()
        if choice in ("b", ""):
            return
        elif choice == "1":
            subprocess.run(["bash", str(runner), "--offline"])
            pause()
        elif choice == "2":
            if not has_internet():
                print("\nNo internet connection detected.")
                if ask_yes_no("Connect to Wi-Fi now?", default_yes=True):
                    if not setup_wifi_interactive():
                        pause()
                        continue
                else:
                    continue
            subprocess.run(["bash", str(runner), "--update"])
            pause()
        elif choice == "3":
            if not has_internet():
                print("\nNo internet connection detected.")
                if ask_yes_no("Connect to Wi-Fi now?", default_yes=True):
                    if not setup_wifi_interactive():
                        pause()
                        continue
                else:
                    continue
            subprocess.run(["bash", str(runner), "--online"])
            pause()
        elif choice == "4":
            print(f"\nSaved BIOS backups in {backup_dir}:")
            if backups:
                for b in backups:
                    sz = b.stat().st_size
                    print(f"  - {b.name} ({sz // 1024} KiB)")
            else:
                print("  (none saved yet)")
            pause()
        else:
            print("Unknown option.")
            time.sleep(0.8)


def show_status_header(payload_dir: pathlib.Path, online: bool) -> None:
    ver = get_local_version(payload_dir)
    mrcbx_ver = get_mrchromebox_version(MRCBX_DIR)
    net_str = "ONLINE" if online else "OFFLINE"
    rw_str = "writable" if is_usb_writable(payload_dir) else "READ-ONLY"
    print("============================================================")
    print("  HP Chromebook 14 (Falco) - Touchpad Fix & BIOS Utility")
    print("============================================================")
    print(f"  USB Payload Version : {ver} ({rw_str})")
    print(f"  MrChromebox Cache   : {mrcbx_ver}")
    print(f"  Network Status      : {net_str}")
    try:
        boot_order, entries = parse_efibootmgr()
        cros = find_chromeos_entries(entries)
        cur = boot_order[0] if boot_order else ""
        cur_lbl = entries[cur][0] if cur in entries else "unknown"
        print(f"  Current Default Boot: {cur_lbl} (Boot{cur})")
        installed_names = [label for _, _, label in cros]
        print(f"  Available Boot Opts : {', '.join(installed_names) if installed_names else 'none'}")
    except Exception as exc:
        print(f"  UEFI Status         : unavailable ({exc})")
    print("============================================================")


def clean_shutdown(action: str) -> None:
    print(f"\nSyncing disks and unmounting {USB_MOUNT}...")
    run_cmd(["sync"])
    run_cmd(["umount", str(USB_MOUNT)], capture=True)
    run_cmd(["sync"])
    if action == "reboot":
        print("Remove the USB drive now if desired. Rebooting...")
        time.sleep(2)
        run_cmd(["reboot", "-f"])
    else:
        print("Powering off...")
        time.sleep(1)
        run_cmd(["poweroff", "-f"])


# ---------------------------------------------------------------------------
# Automated QEMU + OVMF Smoke Test
# ---------------------------------------------------------------------------


def run_smoke_test(payload_dir: pathlib.Path) -> int:
    print("=== FALCO_USB_SMOKETEST_START ===")
    errors: list[str] = []

    print(f"Python: {sys.version.split()[0]}")
    print(f"Payload dir: {payload_dir}")
    print(f"Payload VERSION: {get_local_version(payload_dir)}")
    print(f"MrChromebox VERSION: {get_mrchromebox_version(MRCBX_DIR)}")

    for tool in (
        "bash",
        "python3",
        "efibootmgr",
        "curl",
        "iw",
        "wpa_supplicant",
        "lsblk",
        "unzip",
        "dmidecode",
        "tar",
        "sha1sum",
        "md5sum",
        "lspci",
    ):
        path = shutil.which(tool)
        print(f"  tool {tool:15s}: {path or 'MISSING'}")
        if not path:
            errors.append(f"Missing required tool: {tool}")

    # Verify iomem=relaxed is active on the kernel command line for internal flashrom access
    cmdline = pathlib.Path("/proc/cmdline").read_text(encoding="utf-8")
    if "iomem=relaxed" not in cmdline:
        errors.append("Missing iomem=relaxed in /proc/cmdline (required by flashrom)")
    else:
        print("  iomem=relaxed   : OK")

    # Verify MrChromebox's exact musl detection check (`ldd /bin/sh | grep -q musl`) succeeds
    ldd_res = run_cmd(["bash", "-c", "ldd /bin/sh 2>/dev/null | grep -q musl"], capture=True)
    if ldd_res.returncode != 0:
        errors.append("ldd /bin/sh did not report musl (MrChromebox would download glibc flashrom)")
    else:
        print("  ldd musl detect : OK")

    efivars = pathlib.Path("/sys/firmware/efi/efivars")
    if not efivars.is_dir():
        errors.append("/sys/firmware/efi/efivars is not available")
    else:
        res = run_cmd(["efibootmgr"], capture=True)
        print(f"  efibootmgr rc={res.returncode}")
        if res.returncode != 0:
            errors.append(f"efibootmgr failed: {res.stderr.strip()}")

    fb0 = pathlib.Path("/dev/fb0")
    if not fb0.exists():
        errors.append("/dev/fb0 framebuffer missing (simpledrm/display driver did not attach)")
    else:
        print("  framebuffer fb0 : OK (/dev/fb0 present)")

    # Verify /dev/fd symlink and bash process substitution (< <(...)) work for install.sh
    fd_res = run_cmd(["bash", "-c", "cat <(echo fd_ok)"], capture=True)
    if fd_res.returncode != 0 or fd_res.stdout.strip() != "fd_ok":
        errors.append(f"bash /dev/fd process substitution failed: {fd_res.stderr.strip()}")
    else:
        print("  bash /dev/fd    : OK")

    # Verify lsblk PARTLABEL and FSTYPE detection on the mounted USB partition without udevd
    blk_res = run_cmd(["blkid", "-L", "FALCO_USB"], capture=True)
    usb_part = blk_res.stdout.strip()
    if usb_part:
        lbl_res = run_cmd(["lsblk", "-dn", "-o", "PARTLABEL,FSTYPE", usb_part], capture=True)
        print(f"  lsblk {usb_part:10s}: {lbl_res.stdout.strip()!r}")
        if "FALCO_USB" not in lbl_res.stdout or "vfat" not in lbl_res.stdout:
            errors.append(f"lsblk PARTLABEL/FSTYPE incomplete on {usb_part}: {lbl_res.stdout!r}")

    if not is_usb_writable(payload_dir):
        errors.append(f"Payload dir {payload_dir} is not writable")
    else:
        print(f"  USB write test  : OK ({payload_dir} is read-write)")

    try:
        verify_sha256sums(payload_dir)
        print("  SHA256SUMS.txt  : OK")
    except Exception as exc:
        errors.append(f"SHA256SUMS verification failed: {exc}")

    injector = payload_dir / "inject_vbpubk.py"
    for variant in ("standard", "devmode"):
        efi = payload_dir / f"crdybootx64-{variant}.efi"
        res = run_cmd(
            [sys.executable, str(injector), "verify", "--efi", str(efi), "--variant", variant],
            capture=True,
        )
        if res.returncode != 0:
            errors.append(f"verify {variant} failed: {res.stderr.strip()}")
        else:
            print(f"  verify {variant:8s} : OK")

    # Verify cached MrChromebox scripts, Falco Full ROM SHA-1, and musl utilities execution
    if not (MRCBX_DIR / "run-mrchromebox.sh").is_file():
        errors.append(f"Missing {MRCBX_DIR / 'run-mrchromebox.sh'}")
    else:
        roms = sorted(MRCBX_DIR.glob("firmware/full_rom/**/coreboot_edk2-falco-*.rom"))
        if not roms:
            errors.append("No cached coreboot_edk2-falco-*.rom found under falco-mrchromebox/")
        else:
            for rom in roms:
                sha1 = rom.with_suffix(".rom.sha1")
                sres = run_cmd(["sha1sum", "-c", sha1.name], capture=True) if False else subprocess.run(
                    ["sha1sum", "-c", sha1.name], cwd=str(rom.parent), text=True, capture_output=True
                )
                if sres.returncode != 0:
                    errors.append(f"MrChromebox ROM SHA-1 check failed for {rom.name}: {sres.stderr.strip()}")
                else:
                    print(f"  MrChromebox ROM : OK ({rom.parent.name}/{rom.name})")

        # Verify musl binaries extract with GNU tar --no-same-owner and execute cleanly on Alpine
        with tempfile.TemporaryDirectory(prefix="smoke-mrcbx-") as mtmp:
            mtmp_p = pathlib.Path(mtmp)
            for tarball, bin_name, flag in (
                ("flashrom-musl.tar.gz", "flashrom", "-h"),
                ("cbfstool-musl.tar.gz", "cbfstool", "--help"),
                ("gbb_utility-musl.tar.gz", "gbb_utility", "--help"),
            ):
                tb = MRCBX_DIR / "util" / tarball
                if not tb.is_file():
                    errors.append(f"Missing MrChromebox utility tarball: {tb}")
                    continue
                tres = run_cmd(
                    ["tar", "-zxf", str(tb), "--no-same-owner", "-C", str(mtmp_p)],
                    capture=True,
                )
                if tres.returncode != 0:
                    errors.append(f"Failed to extract {tarball}: {tres.stderr.strip()}")
                    continue
                bpath = mtmp_p / bin_name
                bpath.chmod(0o755)
                bres = run_cmd([str(bpath), flag], capture=True)
                # Note: cbfstool/gbb_utility may return 0 or 1 on --help, but must not fail to exec (126/127)
                if bres.returncode in (126, 127) or "not found" in bres.stderr.lower() or "error while loading" in bres.stderr.lower():
                    errors.append(f"MrChromebox {bin_name} failed to execute (rc={bres.returncode}): {bres.stderr.strip()}")
                else:
                    print(f"  musl {bin_name:11s}: OK (rc={bres.returncode})")

    if errors:
        print("=== FALCO_USB_SMOKETEST_FAIL ===")
        for err in errors:
            print(f"  ERROR: {err}")
        return 1

    print("=== FALCO_USB_SMOKETEST_PASS ===")
    return 0


# ---------------------------------------------------------------------------
# Main Interactive Loop
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Falco ChromeOS Flex USB Installer Wizard")
    parser.add_argument("--payload-dir", type=pathlib.Path, default=PAYLOAD_DIR)
    parser.add_argument("--smoke-test", action="store_true")
    args = parser.parse_args(argv)

    payload_dir: pathlib.Path = args.payload_dir

    if args.smoke_test:
        return run_smoke_test(payload_dir)

    clear_screen()
    print("============================================================")
    print("  HP Chromebook 14 (Falco) - Touchpad Fix & BIOS Utility")
    print("============================================================")
    print("  Provided 'AS IS' without warranty (BSD-3-Clause LICENSE).")
    print("  Stock ChromeOS Flex (/efi/boot/*) is never overwritten.")
    print("============================================================\n")

    # Step 1: Optional Network + Startup Update Check
    online = has_internet()
    if not online:
        online = try_wired_dhcp()

    if not online:
        _, wifi_ifaces = list_net_interfaces()
        if wifi_ifaces:
            if ask_yes_no(
                "Connect to Wi-Fi to check for newer releases? (Press N to install offline)",
                default_yes=False,
            ):
                online = setup_wifi_interactive()
        else:
            print("Running in offline mode (using payload bundled on this USB).")

    if online:
        startup_update_check(payload_dir)
        pause()

    # Step 2: Main Interactive Menu
    while True:
        clear_screen()
        online = has_internet()
        show_status_header(payload_dir, online)
        print(
            """
  ChromeOS Flex Touchpad Fix:
    1) Install Standard Fix      (Touchpad fix only - NO Dev Mode) [Recommended]
    2) Install Dev Mode Fix      (Touchpad fix + crosh shell & sudo)
    3) Install BOTH Side-by-Side (Standard + Dev Mode)

  Boot & Update Options:
    4) Select Default Boot Entry (Original / Standard / Dev Mode)
    5) Check for Updates         (Download latest or specific crdyboot release)
    6) Re-key Installed Binaries (After a Google vboot key rotation)
    7) Uninstall Falco Fix       (Restore stock ChromeOS Flex only)

  BIOS & Utilities:
    8) MrChromebox BIOS Utility  (Flash/Update UEFI BIOS & Backup to USB/SD)
    9) Wi-Fi / Network Setup
    S) Open Root Shell           (Troubleshooting)
    R) Reboot
    P) Power Off
"""
        )
        choice = ask("Select an option: ").strip().lower()

        if choice == "1":
            ok = run_install_sh(payload_dir, ["--variant", "standard"])
            if ok:
                prompt_default_boot()
            pause()
        elif choice == "2":
            ok = run_install_sh(payload_dir, ["--variant", "devmode"])
            if ok:
                prompt_default_boot()
            pause()
        elif choice == "3":
            ok1 = run_install_sh(payload_dir, ["--variant", "devmode"])
            ok2 = ok1 and run_install_sh(payload_dir, ["--variant", "standard"])
            if ok2:
                prompt_default_boot()
            pause()
        elif choice == "4":
            prompt_default_boot()
            pause()
        elif choice == "5":
            interactive_update_menu(payload_dir)
        elif choice == "6":
            run_install_sh(payload_dir, ["--rekey"])
            pause()
        elif choice == "7":
            if ask_yes_no("Remove /efi/falco and all Falco UEFI boot entries?", default_yes=False):
                run_install_sh(payload_dir, ["--uninstall"])
            pause()
        elif choice == "8":
            mrchromebox_menu(MRCBX_DIR, BACKUP_DIR)
        elif choice == "9":
            if not try_wired_dhcp():
                setup_wifi_interactive()
            pause()
        elif choice == "s":
            print("\nDropping to bash shell. Type 'exit' to return to the wizard.\n")
            subprocess.run(["bash"])
        elif choice == "r":
            clean_shutdown("reboot")
            return 0
        elif choice == "p":
            clean_shutdown("poweroff")
            return 0
        else:
            print("Unknown option.")
            time.sleep(0.8)


if __name__ == "__main__":
    raise SystemExit(main())
