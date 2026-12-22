"""Worker ber-privilese Murup (dijalankan via pkexec).

Protokol: stdout hanya berisi event JSON satu baris (diparse UI/CLI),
log manusiawi dikirim ke stderr.

Event:
  {"event":"log","message":"..."}
  {"event":"progress","stage":"write","bytes":N,"total":N,"percent":..,
   "speed_bps":..,"eta_s":..}
  {"event":"stage","stage":"persistence"|"verify"}
  {"event":"result",...}
  {"event":"error","message":"..."}
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import device_manager, iso_inspector, persistence

WRITE_CHUNK = 4 * 1024 * 1024
PROGRESS_INTERVAL = 0.2


def _lock_dir() -> str:
    for candidate in (os.environ.get("MURUP_LOCK_DIR"), "/run", tempfile.gettempdir()):
        if candidate and os.path.isdir(candidate) and os.access(candidate, os.W_OK):
            return candidate
    return tempfile.gettempdir()


def acquire_device_lock(device: str):
    """Kunci eksklusif per perangkat agar dua proses tidak menulis bersamaan.

    Mengembalikan file handle (tetap terbuka selama proses) atau None bila
    perangkat sedang dipakai proses Murup lain.
    """
    path = os.path.join(_lock_dir(), f"murup-{os.path.basename(device)}.lock")
    handle = open(path, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def emit(event: dict) -> None:
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def log(message: str) -> None:
    emit({"event": "log", "message": message})


def _ensure_unmounted(device: str) -> None:
    persistence._unmount_all(device, log=log)


def flash(args) -> int:
    iso = Path(args.iso).resolve()
    device = args.device

    if not iso.is_file():
        emit({"event": "error", "message": f"ISO tidak ditemukan: {iso}"})
        return 1

    ok, reason = device_manager.validate_target_device(
        device, allow_loop=bool(os.environ.get("MURUP_ALLOW_LOOP"))
    )
    if not ok:
        emit({"event": "error", "message": f"Target ditolak: {reason}"})
        return 1

    lock = acquire_device_lock(device)
    if lock is None:
        emit({"event": "error",
              "message": f"{device} sedang dipakai proses Murup lain; tunggu hingga selesai"})
        return 1

    try:
        info = iso_inspector.inspect_iso(iso)
    except Exception as exc:  # noqa: BLE001
        log(f"peringatan: inspeksi ISO gagal ({exc}); jenis dianggap unknown")
        info = iso_inspector.IsoInfo(path=str(iso), size_bytes=iso.stat().st_size,
                                     kind="unknown")

    persist_bytes = persistence.size_to_bytes(args.persist_gib) if args.persist_gib else 0
    disk_bytes = _blockdev_size(device)
    if disk_bytes <= 0:
        emit({"event": "error",
              "message": f"Ukuran perangkat {device} tidak bisa dibaca (kosong/terlalu kecil)"})
        return 1
    if info.size_bytes > disk_bytes:
        emit({"event": "error",
              "message": f"USB terlalu kecil: ISO {device_manager.human_size(info.size_bytes)} "
                         f"> perangkat {device_manager.human_size(disk_bytes)}"})
        return 1
    if persist_bytes:
        if not info.supports_persistence:
            emit({"event": "error",
                  "message": f"ISO jenis '{info.kind}' tidak mendukung persistent storage"})
            return 1
        kind = info.persistent_kind
        assert kind is not None
        try:
            layout = persistence.compute_layout(
                kind, info.size_bytes, disk_bytes, persist_bytes, args.separate_home
            )
        except persistence.PersistenceError as exc:
            emit({"event": "error", "message": str(exc)})
            return 1
        log(f"Persistent: {layout.persistent_label} "
            f"({persist_bytes / persistence.GIB:.1f} GiB)"
            + (" + home-rw 4 GiB" if args.separate_home else ""))
    else:
        kind = None

    # 1. Unmount semua partisi target
    emit({"event": "stage", "stage": "unmount"})
    _ensure_unmounted(device)

    # 2. Tulis ISO raw dengan progress
    emit({"event": "stage", "stage": "write"})
    _write_raw(iso, device, info.size_bytes)

    # 3. Pastikan partisi ISO yang baru muncul tidak ter-auto-mount, lalu
    #    minta kernel membaca tabel partisi sebelum tahap persistent.
    persistence._unmount_all(device, log=log)
    subprocess.run(["udevadm", "settle"], capture_output=True)
    time.sleep(1.0)

    result: dict = {
        "device": device,
        "iso": str(iso),
        "iso_kind": info.kind,
        "bytes_written": info.size_bytes,
    }

    # 4. Persistent storage (opsional)
    if persist_bytes:
        emit({"event": "stage", "stage": "persistence"})
        try:
            pres = persistence.create_persistence(
                device=device,
                kind=kind or "casper",
                iso_size_bytes=info.size_bytes,
                disk_size_bytes=disk_bytes,
                persist_size_bytes=persist_bytes,
                kernel_path=info.kernel_path or "/casper/vmlinuz",
                initrd_path=info.initrd_path or "/casper/initrd",
                separate_home=args.separate_home,
                log=log,
            )
            result["persistence"] = pres
        except persistence.PersistenceError as exc:
            emit({"event": "error",
                  "message": f"Persistent gagal: {exc} (ISO sudah tertulis)"})
            return 2

    emit({"event": "stage", "stage": "verify"})
    result["verified_labels"] = _list_labels(device)
    emit({"event": "result", **result})
    return 0


def _blockdev_size(device: str) -> int:
    out = subprocess.run(
        ["blockdev", "--getsize64", device], capture_output=True, text=True
    )
    try:
        return int(out.stdout.strip())
    except ValueError:
        return 0


def _write_raw(iso: Path, device: str, expected_size: int) -> None:
    total = expected_size or iso.stat().st_size
    written = 0
    started = time.monotonic()
    last_emit = 0.0
    try:
        with open(iso, "rb") as src, open(device, "wb") as dst:
            while True:
                chunk = src.read(WRITE_CHUNK)
                if not chunk:
                    break
                dst.write(chunk)
                written += len(chunk)
                now = time.monotonic()
                if now - last_emit >= PROGRESS_INTERVAL or written >= total:
                    elapsed = max(now - started, 1e-6)
                    speed = written / elapsed
                    remaining = max(total - written, 0)
                    eta = remaining / speed if speed > 0 else 0
                    emit({
                        "event": "progress",
                        "stage": "write",
                        "bytes": written,
                        "total": total,
                        "percent": round(written * 100.0 / total, 2) if total else 0,
                        "speed_bps": round(speed),
                        "eta_s": round(eta, 1),
                    })
                    last_emit = now
            dst.flush()
            os.fsync(dst.fileno())
    except OSError as exc:
        emit({"event": "error", "message": f"Gagal menulis ke {device}: {exc}"})
        raise SystemExit(1)


def _list_labels(device: str) -> list[dict]:
    result = subprocess.run(
        ["lsblk", "-J", "-o", "NAME,LABEL,FSTYPE,SIZE,MOUNTPOINT", device],
        capture_output=True,
        text=True,
    )
    labels: list[dict] = []

    def walk(devices):
        for dev in devices:
            labels.append({
                "name": dev.get("name"),
                "label": dev.get("label"),
                "fstype": dev.get("fstype"),
                "size": dev.get("size"),
            })
            walk(dev.get("children", []) or [])

    try:
        walk(json.loads(result.stdout or "{}").get("blockdevices", []))
    except json.JSONDecodeError:
        pass
    return labels


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="murup-privileged")
    sub = parser.add_subparsers(dest="command", required=True)

    p_flash = sub.add_parser("flash", help="Tulis ISO ke perangkat USB")
    p_flash.add_argument("--iso", required=True)
    p_flash.add_argument("--device", required=True)
    p_flash.add_argument("--persist-gib", type=float, default=0.0)
    p_flash.add_argument("--separate-home", action="store_true")
    p_flash.set_defaults(func=flash)

    p_info = sub.add_parser("verify", help="Tampilkan partisi & label perangkat")
    p_info.add_argument("--device", required=True)

    args = parser.parse_args(argv)
    if args.command == "flash":
        try:
            return args.func(args)
        except SystemExit as exc:
            return int(exc.code or 0)
        except Exception as exc:  # noqa: BLE001
            emit({"event": "error", "message": f"Kesalahan tak terduga: {exc}"})
            return 1
    if args.command == "verify":
        emit({"event": "result", "device": args.device,
              "partitions": _list_labels(args.device)})
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
