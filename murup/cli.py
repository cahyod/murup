"""Antarmuka CLI Murup.

Contoh:
  murup --iso ubuntu.iso --info
  murup --iso ubuntu.iso --checksum sha256
  murup --iso ubuntu.iso --device /dev/sdb [--persist-gib 10] [--yes]
  murup                      # membuka GUI
"""
from __future__ import annotations

import argparse
import sys

from . import __version__, device_manager, iso_inspector, persistence, writer


def _cmd_info(iso: str) -> int:
    info = iso_inspector.inspect_iso(iso)
    print(f"Berkas      : {info.path}")
    print(f"Ukuran      : {device_manager.human_size(info.size_bytes)} ({info.size_bytes} bytes)")
    print(f"Jenis       : {info.kind_label}")
    print(f"Kernel      : {info.kernel_path or '-'}")
    print(f"Initrd      : {info.initrd_path or '-'}")
    persistent_text = (
        f"didukung ({info.persistent_kind})" if info.supports_persistence else "tidak didukung"
    )
    print(f"Persistent  : {persistent_text}")
    return 0


def _cmd_checksum(iso: str, algorithm: str) -> int:
    digest = iso_inspector.compute_checksum(iso, algorithm)
    print(f"{algorithm.lower()}  {digest}  {iso}")
    return 0


def _cmd_devices() -> int:
    drives = device_manager.get_usb_drives()
    if not drives:
        print("Tidak ada USB terdeteksi")
        return 1
    for dev in drives:
        print(f"{dev.path}\t{dev.label}\t{dev.size_human}")
    return 0


def _cmd_flash(iso: str, device: str, persist_gib: float, separate_home: bool,
               assume_yes: bool) -> int:
    info = iso_inspector.inspect_iso(iso)
    ok, reason = device_manager.validate_target_device(device)
    if not ok:
        print(f"Target ditolak: {reason}", file=sys.stderr)
        return 1
    if persist_gib and not info.supports_persistence:
        print(f"ISO jenis '{info.kind}' tidak mendukung persistent storage", file=sys.stderr)
        return 1

    size = device_manager.human_size
    print(f"ISO      : {info.path} ({size(info.size_bytes)}, {info.kind_label})")
    print(f"Perangkat: {device}")
    if persist_gib:
        print(f"Persistent: {persist_gib:g} GiB ({'casper-rw' if info.kind == 'casper' else 'persistence'})")
    print("PERINGATAN: seluruh data pada perangkat target akan dihapus.")
    if not assume_yes:
        try:
            answer = input("Lanjutkan? [y/N] ").strip().lower()
        except EOFError:
            answer = "n"
        if answer not in ("y", "ya", "yes"):
            print("Dibatalkan.")
            return 130

    last_percent = -1

    def on_event(event: dict) -> None:
        nonlocal last_percent
        kind = event.get("event")
        if kind == "progress":
            percent = int(event.get("percent", 0))
            if percent != last_percent:
                last_percent = percent
                print(
                    f"\rMenulis: {percent:3d}%  {size(event.get('bytes', 0))}"
                    f"  ({size(event.get('speed_bps', 0))}/s)  ETA {event.get('eta_s', 0):.0f}s",
                    end="",
                    flush=True,
                )
        elif kind == "stage":
            print(f"\n[stage] {event.get('stage')}")
        elif kind == "log":
            print(f"  {event.get('message')}")
        elif kind == "error":
            print(f"\nERROR: {event.get('message')}", file=sys.stderr)

    try:
        result = writer.launch_flash(iso, device, persist_gib, separate_home, on_event)
    except writer.FlashError as exc:
        print(f"\nGagal: {exc}", file=sys.stderr)
        return 1

    print("\nSelesai.")
    print(f"Bytes ditulis: {result.get('bytes_written')}")
    if result.get("persistence"):
        pres = result["persistence"]
        print(f"Persistent  : {pres.get('persistent_label')} -> {pres.get('partitions')}")
        print(f"Boot EFI    : {'ya' if pres.get('efi_boot') else 'tidak'} | BIOS: {'ya' if pres.get('bios_boot') else 'tidak'}")
    print("Partisi akhir:")
    for part in result.get("verified_labels", []):
        indent = "  " if part.get("name") in (device, device.replace("/dev/", "")) else "    "
        print(f"{indent}{part.get('name')}\t{part.get('fstype') or '-'}\t{part.get('label') or '-'}\t{part.get('size') or ''}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="murup", description="Murup - USB bootable maker")
    parser.add_argument("--version", action="version", version=f"Murup {__version__}")
    parser.add_argument("--iso", help="Berkas ISO/IMG")
    parser.add_argument("--device", help="Perangkat USB tujuan, mis. /dev/sdb")
    parser.add_argument("--persist-gib", type=float, default=0.0,
                        help="Ukuran persistent storage dalam GiB (0 = nonaktif)")
    parser.add_argument("--separate-home", action="store_true",
                        help="Buat partisi home-rw terpisah (4 GiB)")
    parser.add_argument("--info", action="store_true", help="Tampilkan info ISO lalu keluar")
    parser.add_argument("--checksum", nargs="?", const="sha256", choices=["sha256", "md5", "sha1"],
                        help="Hitung checksum ISO lalu keluar")
    parser.add_argument("--devices", action="store_true", help="Daftar USB terdeteksi")
    parser.add_argument("--yes", "-y", action="store_true", help="Jangan minta konfirmasi")
    args = parser.parse_args(argv)

    if args.devices:
        return _cmd_devices()
    if args.iso and args.info:
        return _cmd_info(args.iso)
    if args.iso and args.checksum:
        return _cmd_checksum(args.iso, args.checksum)
    if args.iso and args.device:
        return _cmd_flash(args.iso, args.device, args.persist_gib,
                          args.separate_home, args.yes)
    if args.iso and not (args.info or args.checksum or args.device):
        parser.error("--iso membutuhkan --info, --checksum, atau --device")

    # Tanpa argumen -> GUI
    from .application import run_gui
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
