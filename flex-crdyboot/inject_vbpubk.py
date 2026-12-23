#!/usr/bin/env python3
"""Extract and inject the `.vbpubk` PE32+ section between crdyboot EFI binaries.

ChromeOS Flex's official `crdybootx64.efi` embeds Google's production vboot
kernel verification public key (e.g. `mp-v11`) in a `.vbpubk` PE section.
Upstream crdyboot builds embed a test key in an 8192-byte `.vbpubk` section.

This script copies `.vbpubk` directly from a stock ChromeOS Flex
`crdybootx64.efi` into a custom-built `crdybootx64.efi` without requiring
`binutils`/`objcopy` and without rewriting PE headers or alignments.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import pathlib
import struct
import sys

VBPUBK_SECTION_NAME = b".vbpubk\x00"
PE_SIGNATURE = b"PE\x00\x00"
PE32_PLUS_MAGIC = 0x20B
IMAGE_FILE_MACHINE_AMD64 = 0x8664


@dataclasses.dataclass(frozen=True)
class PeSection:
    name: bytes
    virtual_size: int
    virtual_address: int
    size_of_raw_data: int
    pointer_to_raw_data: int


@dataclasses.dataclass(frozen=True)
class PeInfo:
    e_lfanew: int
    checksum_offset: int
    existing_checksum: int
    vbpubk: PeSection


@dataclasses.dataclass(frozen=True)
class Vb2PackedKey:
    key_offset: int
    key_size: int
    algorithm: int
    key_version: int


def parse_pe32_plus(data: bytes, label: str) -> PeInfo:
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError(f"{label}: not a valid MZ/PE file")

    (e_lfanew,) = struct.unpack_from("<I", data, 0x3C)
    if e_lfanew + 24 > len(data) or data[e_lfanew : e_lfanew + 4] != PE_SIGNATURE:
        raise ValueError(f"{label}: missing PE signature at offset {e_lfanew:#x}")

    machine, num_sections, _, _, _, size_of_opt_header, _ = struct.unpack_from(
        "<HHIIIHH", data, e_lfanew + 4
    )
    if machine != IMAGE_FILE_MACHINE_AMD64:
        raise ValueError(
            f"{label}: expected x86_64 PE machine ({IMAGE_FILE_MACHINE_AMD64:#x}), "
            f"got {machine:#x}"
        )

    opt_offset = e_lfanew + 24
    if opt_offset + size_of_opt_header > len(data) or size_of_opt_header < 88:
        raise ValueError(f"{label}: invalid PE Optional Header size ({size_of_opt_header})")

    (opt_magic,) = struct.unpack_from("<H", data, opt_offset)
    if opt_magic != PE32_PLUS_MAGIC:
        raise ValueError(
            f"{label}: expected PE32+ optional header ({PE32_PLUS_MAGIC:#x}), "
            f"got {opt_magic:#x}"
        )

    checksum_offset = opt_offset + 64
    (existing_checksum,) = struct.unpack_from("<I", data, checksum_offset)

    sec_table_offset = opt_offset + size_of_opt_header
    if sec_table_offset + num_sections * 40 > len(data):
        raise ValueError(f"{label}: section table truncated")

    vbpubk_sections: list[PeSection] = []
    for idx in range(num_sections):
        off = sec_table_offset + idx * 40
        name = data[off : off + 8]
        vsize, vaddr, raw_size, raw_ptr = struct.unpack_from("<IIII", data, off + 8)
        if name == VBPUBK_SECTION_NAME:
            if raw_ptr + raw_size > len(data):
                raise ValueError(f"{label}: .vbpubk section extends past end of file")
            vbpubk_sections.append(
                PeSection(
                    name=name,
                    virtual_size=vsize,
                    virtual_address=vaddr,
                    size_of_raw_data=raw_size,
                    pointer_to_raw_data=raw_ptr,
                )
            )

    if len(vbpubk_sections) == 0:
        raise ValueError(f"{label}: missing .vbpubk section")
    if len(vbpubk_sections) > 1:
        raise ValueError(f"{label}: found {len(vbpubk_sections)} .vbpubk sections (expected 1)")

    return PeInfo(
        e_lfanew=e_lfanew,
        checksum_offset=checksum_offset,
        existing_checksum=existing_checksum,
        vbpubk=vbpubk_sections[0],
    )


def parse_vb2_packed_key(section_data: bytes, label: str) -> Vb2PackedKey:
    """Validate the vb2_packed_key header at the start of `.vbpubk`."""
    if len(section_data) < 32:
        raise ValueError(f"{label}: .vbpubk section too small ({len(section_data)} bytes)")

    key_offset, key_size, algorithm, key_version = struct.unpack_from("<QQQQ", section_data, 0)
    if key_offset < 32 or key_size == 0 or key_offset + key_size > len(section_data):
        raise ValueError(
            f"{label}: invalid vb2_packed_key bounds "
            f"(key_offset={key_offset}, key_size={key_size}, section_len={len(section_data)})"
        )
    if algorithm > 32:
        raise ValueError(f"{label}: unexpected vb2_packed_key algorithm={algorithm}")

    return Vb2PackedKey(
        key_offset=key_offset,
        key_size=key_size,
        algorithm=algorithm,
        key_version=key_version,
    )


def compute_pe_checksum(data: bytes, checksum_offset: int) -> int:
    """Compute the standard PE Optional Header checksum."""
    total = 0
    length = len(data)
    padded_len = length + (length % 2)
    buf = data if length == padded_len else data + b"\x00"

    for offset in range(0, padded_len, 2):
        if offset == checksum_offset or offset == checksum_offset + 2:
            continue
        word = buf[offset] | (buf[offset + 1] << 8)
        total += word
        total = (total & 0xFFFF) + (total >> 16)

    total = (total & 0xFFFF) + (total >> 16)
    return (total + length) & 0xFFFFFFFF


def inject_vbpubk(
    stock_efi_path: pathlib.Path,
    target_efi_path: pathlib.Path,
    output_efi_path: pathlib.Path,
) -> dict[str, object]:
    stock_bytes = stock_efi_path.read_bytes()
    target_bytes = bytearray(target_efi_path.read_bytes())

    stock_pe = parse_pe32_plus(stock_bytes, str(stock_efi_path))
    target_pe = parse_pe32_plus(bytes(target_bytes), str(target_efi_path))

    s_sec = stock_pe.vbpubk
    t_sec = target_pe.vbpubk

    stock_raw = stock_bytes[s_sec.pointer_to_raw_data : s_sec.pointer_to_raw_data + s_sec.size_of_raw_data]
    stock_key = parse_vb2_packed_key(stock_raw, str(stock_efi_path))
    active_len = stock_key.key_offset + stock_key.key_size
    active_key_bytes = stock_raw[:active_len]

    if active_len > t_sec.size_of_raw_data:
        raise ValueError(
            f"Stock .vbpubk key ({active_len} bytes) does not fit into target .vbpubk "
            f"section ({t_sec.size_of_raw_data} bytes)"
        )

    # Also validate trailing bytes beyond active_len if stock section is larger than target.
    if len(stock_raw) > t_sec.size_of_raw_data:
        if any(b != 0 for b in stock_raw[t_sec.size_of_raw_data :]):
            raise ValueError(
                f"Stock .vbpubk has non-zero data beyond target section size ({t_sec.size_of_raw_data})"
            )
        new_section = stock_raw[: t_sec.size_of_raw_data]
    else:
        new_section = stock_raw + (b"\x00" * (t_sec.size_of_raw_data - len(stock_raw)))

    assert len(new_section) == t_sec.size_of_raw_data

    t_start = t_sec.pointer_to_raw_data
    t_end = t_start + t_sec.size_of_raw_data
    target_bytes[t_start:t_end] = new_section

    # Update PE checksum if the target already used one, or compute cleanly.
    if target_pe.existing_checksum != 0:
        new_checksum = compute_pe_checksum(bytes(target_bytes), target_pe.checksum_offset)
        struct.pack_into("<I", target_bytes, target_pe.checksum_offset, new_checksum)

    output_efi_path.parent.mkdir(parents=True, exist_ok=True)
    output_efi_path.write_bytes(bytes(target_bytes))

    # Read back and verify byte-for-byte.
    verify_bytes = output_efi_path.read_bytes()
    verify_pe = parse_pe32_plus(verify_bytes, str(output_efi_path))
    v_sec = verify_pe.vbpubk
    verify_raw = verify_bytes[v_sec.pointer_to_raw_data : v_sec.pointer_to_raw_data + v_sec.size_of_raw_data]
    if verify_raw[:active_len] != active_key_bytes:
        raise RuntimeError("Post-write verification failed: injected .vbpubk mismatch!")

    return {
        "stock_section_size": s_sec.size_of_raw_data,
        "target_section_size": t_sec.size_of_raw_data,
        "key_offset": stock_key.key_offset,
        "key_size": stock_key.key_size,
        "algorithm": stock_key.algorithm,
        "key_version": stock_key.key_version,
        "key_sha256": hashlib.sha256(active_key_bytes).hexdigest(),
    }


def inspect_efi(efi_path: pathlib.Path) -> dict[str, object]:
    data = efi_path.read_bytes()
    pe = parse_pe32_plus(data, str(efi_path))
    sec = pe.vbpubk
    raw = data[sec.pointer_to_raw_data : sec.pointer_to_raw_data + sec.size_of_raw_data]
    key = parse_vb2_packed_key(raw, str(efi_path))
    active = raw[: key.key_offset + key.key_size]
    return {
        "file": str(efi_path),
        "section_offset": sec.pointer_to_raw_data,
        "section_size": sec.size_of_raw_data,
        "virtual_size": sec.virtual_size,
        "key_offset": key.key_offset,
        "key_size": key.key_size,
        "algorithm": key.algorithm,
        "key_version": key.key_version,
        "key_sha256": hashlib.sha256(active).hexdigest(),
    }


def verify_efi(efi_path: pathlib.Path, variant: str) -> dict[str, object]:
    """Validate PE32+ .vbpubk section and expected Falco cmdline strings."""
    info = inspect_efi(efi_path)
    data = efi_path.read_bytes()

    touchpad_fix = b"initcall_blacklist=chromeos_laptop_init"
    dev_lsm = b"lsm=capability,yama,loadpin,safesetid,chromiumos,selinux"

    if touchpad_fix not in data:
        raise ValueError(
            f"{efi_path}: missing required touchpad fix parameter '{touchpad_fix.decode()}'"
        )

    if variant == "devmode":
        if b"cros_debug" not in data or dev_lsm not in data:
            raise ValueError(
                f"{efi_path}: variant 'devmode' selected, but binary is missing devmode parameters"
            )
    elif variant == "standard":
        if dev_lsm in data:
            raise ValueError(
                f"{efi_path}: variant 'standard' selected, but binary contains devmode LSM override"
            )
    else:
        raise ValueError(f"Unknown variant: {variant}")

    info["variant"] = variant
    return info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect, verify, or copy the `.vbpubk` PE32+ section between crdyboot EFI binaries."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_inspect = sub.add_parser("inspect", help="Inspect the .vbpubk section of an EFI binary.")
    p_inspect.add_argument("efi", type=pathlib.Path, help="Path to crdybootx64.efi")

    p_verify = sub.add_parser(
        "verify",
        help="Validate PE32+ .vbpubk section and expected cmdline strings for a variant.",
    )
    p_verify.add_argument("--efi", type=pathlib.Path, required=True, help="Path to EFI binary")
    p_verify.add_argument(
        "--variant",
        choices=("standard", "devmode"),
        required=True,
        help="Expected build variant (`standard` or `devmode`).",
    )

    p_inject = sub.add_parser(
        "inject",
        help="Copy .vbpubk from stock crdybootx64.efi into a custom-built crdybootx64.efi.",
    )
    p_inject.add_argument(
        "--stock",
        type=pathlib.Path,
        required=True,
        help="Path to stock ChromeOS Flex crdybootx64.efi",
    )
    p_inject.add_argument(
        "--target",
        type=pathlib.Path,
        required=True,
        help="Path to custom-built crdybootx64-*.efi",
    )
    p_inject.add_argument(
        "--output",
        type=pathlib.Path,
        required=True,
        help="Output path for the key-injected crdybootx64.efi",
    )

    args = parser.parse_args(argv)
    try:
        if args.cmd == "inspect":
            info = inspect_efi(args.efi)
            for k, v in info.items():
                print(f"{k}: {v}")
            return 0
        if args.cmd == "verify":
            info = verify_efi(args.efi, args.variant)
            print(f"Verified {args.efi} (variant={args.variant}):")
            for k, v in info.items():
                print(f"  {k}: {v}")
            return 0
        if args.cmd == "inject":
            info = inject_vbpubk(args.stock, args.target, args.output)
            print("Successfully injected stock .vbpubk into custom crdyboot binary:")
            for k, v in info.items():
                print(f"  {k}: {v}")
            return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
