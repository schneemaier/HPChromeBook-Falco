#!/usr/bin/env python3
"""Patch upstream crdyboot to append Falco kernel command-line fixes.

Preserves vboot kernel signature verification (.vbpubk) intact.

Variants:
  standard: Appends `initcall_blacklist=chromeos_laptop_init` so ACPI
            registers CYAP0000:00 cleanly instead of colliding with
            chromeos_laptop's legacy DMI I2C probe.
  devmode:  Same touchpad fix plus `cros_debug` and disabling Landlock/Lockdown
            LSMs so crosh `shell` and `sudo` work in Developer Mode.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys

VARIANT_CMDLINE: dict[str, str] = {
    "standard": "initcall_blacklist=chromeos_laptop_init",
    "devmode": (
        "initcall_blacklist=chromeos_laptop_init "
        "cros_debug "
        "lsm=capability,yama,loadpin,safesetid,chromiumos,selinux"
    ),
}

MARKER = "// HPChromeBook-Falco custom kernel cmdline patch"


def patch_linux_rs(source: str, extra_cmdline: str) -> str:
    """Return patched contents of `crdyboot/src/linux.rs`."""
    if MARKER in source:
        raise ValueError(
            "crdyboot/src/linux.rs is already patched; reset the checkout before re-patching."
        )

    extra = extra_cmdline.strip()
    if not extra:
        raise ValueError("extra_cmdline must not be empty")
    if '"' in extra or "\\" in extra or "\n" in extra or "\r" in extra:
        raise ValueError(f"Unsafe characters in extra_cmdline: {extra!r}")

    # 1. Ensure `kernel_cmdline` is mutable in `vboot_load_kernel`.
    #    Match either `let kernel_cmdline: String;` or `let mut kernel_cmdline: String;`.
    decl_pattern = re.compile(
        r"(^[ \t]*let )(mut )?(kernel_cmdline(?::\s*String)?\s*;)",
        re.MULTILINE,
    )
    decl_matches = list(decl_pattern.finditer(source))
    if len(decl_matches) != 1:
        raise RuntimeError(
            f"Expected exactly 1 `let kernel_cmdline` declaration in linux.rs, "
            f"found {len(decl_matches)}"
        )

    m = decl_matches[0]
    if m.group(2) is None:
        source = (
            source[: m.start()]
            + f"{m.group(1)}mut {m.group(3)}"
            + source[m.end() :]
        )

    # 2. Append extra kernel parameters right before UCS-2 conversion of `kernel_cmdline`.
    ucs2_pattern = re.compile(
        r"(^[ \t]*)(let\s+kernel_cmdline\s*=\s*CString16::try_from\(\s*kernel_cmdline\.as_str\(\)\s*\))",
        re.MULTILINE,
    )
    ucs2_matches = list(ucs2_pattern.finditer(source))
    if len(ucs2_matches) != 1:
        raise RuntimeError(
            f"Expected exactly 1 `CString16::try_from(kernel_cmdline.as_str())` site in linux.rs, "
            f"found {len(ucs2_matches)}"
        )

    m = ucs2_matches[0]
    indent = m.group(1)
    injection = (
        f"{indent}{MARKER}\n"
        f'{indent}const FALCO_CMDLINE_APPEND: &str = " {extra}";\n'
        f'{indent}info!("falco cmdline append:{{FALCO_CMDLINE_APPEND}}");\n'
        f"{indent}kernel_cmdline.push_str(core::hint::black_box(FALCO_CMDLINE_APPEND));\n"
        f"\n"
    )
    source = source[: m.start()] + injection + source[m.start() :]

    return source


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Patch crdyboot/src/linux.rs to append Falco kernel cmdline parameters."
    )
    parser.add_argument(
        "--crdyboot-dir",
        type=pathlib.Path,
        required=True,
        help="Path to the checked-out crdyboot repository root.",
    )
    parser.add_argument(
        "--variant",
        choices=sorted(VARIANT_CMDLINE.keys()),
        required=True,
        help="Build variant to patch for (`standard` or `devmode`).",
    )
    parser.add_argument(
        "--extra-cmdline",
        default="",
        help="Optional additional kernel parameters to append after the variant defaults.",
    )
    args = parser.parse_args(argv)

    linux_rs = args.crdyboot_dir / "crdyboot" / "src" / "linux.rs"
    if not linux_rs.is_file():
        print(f"ERROR: Cannot find {linux_rs}", file=sys.stderr)
        return 1

    cmdline = VARIANT_CMDLINE[args.variant]
    if args.extra_cmdline.strip():
        cmdline = f"{cmdline} {args.extra_cmdline.strip()}"

    original = linux_rs.read_text(encoding="utf-8")
    patched = patch_linux_rs(original, cmdline)
    linux_rs.write_text(patched, encoding="utf-8")

    print(f"Patched {linux_rs} for variant={args.variant}")
    print(f"Appended kernel cmdline: {cmdline}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
