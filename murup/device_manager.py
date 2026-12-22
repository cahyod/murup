"""Deteksi perangkat USB yang aman (tanpa root, memakai lsblk).

Modul ini sengaja menyembunyikan disk internal (SSD/NVMe/eMMC) secara default
sehingga pengguna tidak bisa tanpa sengaja menghapus disk sistem.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field

LSBLK_COLUMNS = "NAME,MODEL,SIZE,TRAN,RM,TYPE,MOUNTPOINT"


@dataclass
class UsbDevice:
    name: str
    path: str
    model: str
    size_bytes: int
    mountpoints: list[str] = field(default_factory=list)

    @property
    def size_human(self) -> str:
        return human_size(self.size_bytes)

    @property
    def label(self) -> str:
        model = self.model.strip() if self.model else "USB Drive"
        return f"{model} ({self.size_human}) - {self.path}"


def human_size(num_bytes: int | float) -> str:
    num = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(num) < 1024.0 or unit == "TiB":
            if unit == "B":
                return f"{int(num)} B"
            return f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} TiB"


def _to_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes")


def _run_lsblk(columns: str = LSBLK_COLUMNS) -> list[dict]:
    result = subprocess.run(
        ["lsblk", "-J", "-b", "-o", columns],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout or "{}").get("blockdevices", [])


def parse_usb_devices(blockdevices: list[dict]) -> list[UsbDevice]:
    """Filter daftar lsblk -> hanya disk USB/removable (disk internal dibuang)."""
    devices: list[UsbDevice] = []
    for dev in blockdevices:
        if dev.get("type") != "disk":
            continue
        transport = (dev.get("tran") or "").strip().lower()
        is_removable = _to_bool(dev.get("rm"))
        if transport != "usb" and not is_removable:
            continue
        size_bytes = int(dev.get("size") or 0)
        if size_bytes <= 0:
            # pembaca kartu kosong / ukuran tak terbaca: tidak bisa ditulis
            continue
        mounts = [
            child.get("mountpoint")
            for child in dev.get("children", []) or []
            if child.get("mountpoint")
        ]
        devices.append(
            UsbDevice(
                name=dev.get("name", ""),
                path=f"/dev/{dev.get('name', '')}",
                model=(dev.get("model") or "").strip(),
                size_bytes=size_bytes,
                mountpoints=mounts,
            )
        )
    return devices


def get_usb_drives() -> list[UsbDevice]:
    """Ambil semua USB drive yang aman ditawarkan ke pengguna."""
    return parse_usb_devices(_run_lsblk())


def disk_of_path(path: str) -> str | None:
    """Kembalikan nama disk induk (mis. 'sdb', 'nvme0n1') dari sebuah path/perangkat."""
    result = subprocess.run(
        ["lsblk", "-J", "-b", "-o", "NAME,MOUNTPOINT,PKNAME"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return None

    def walk(devices: list[dict], parent: str | None = None):
        for dev in devices:
            name = dev.get("name")
            pkname = dev.get("pkname") or parent
            mp = dev.get("mountpoint")
            if mp == path:
                return name if dev.get("type") == "disk" else (pkname or name)
            found = walk(dev.get("children", []) or [], pkname)
            if found:
                return found
        return None

    return walk(data.get("blockdevices", []))


def _disk_info(disk_name: str) -> dict | None:
    for dev in _run_lsblk("NAME,MODEL,SIZE,TRAN,RM,TYPE"):
        if dev.get("type") == "disk" and dev.get("name") == disk_name:
            return dev
    return None


def _is_system_disk(disk_name: str) -> tuple[bool, str]:
    """True bila disk ini menopang root/home/boot (tidak boleh ditimpa)."""
    protected_mounts = {"/", "/boot", "/boot/efi", "/home", "/usr", "/var"}
    result = subprocess.run(
        ["findmnt", "-rn", "-o", "SOURCE,TARGET"],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            source, target = parts[0], parts[-1]
            if target in protected_mounts and source.startswith("/dev/"):
                parent = subprocess.run(
                    ["lsblk", "-no", "PKNAME", source],
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                owner = parent or os.path.basename(source)
                if owner == disk_name:
                    return True, f"disk ini menopang sistem berkas {target}"
    return False, ""


def validate_target_device(path: str, allow_loop: bool = False) -> tuple[bool, str]:
    """Pastikan perangkat aman ditimpa: blok perangkat disk utuh USB/removable,
    bukan disk sistem. Mengembalikan (ok, alasan)."""
    if not path.startswith("/dev/"):
        return False, f"Path perangkat tidak valid: {path}"

    real = os.path.realpath(path)
    name = real[len("/dev/"):]
    if "/" in name or not name:
        return False, f"Bukan nama perangkat blok: {path}"

    sysblk = f"/sys/block/{name}"
    if not os.path.isdir(sysblk):
        return False, f"Perangkat tidak dikenal atau bukan disk utuh (jangan pakai partisi): {path}"

    if os.path.exists(f"{sysblk}/loop"):
        if allow_loop:
            return True, "loop (mode uji)"
        return False, "Perangkat loop tidak diizinkan"

    info = _disk_info(name)
    if info is None:
        return False, f"Tidak bisa membaca informasi disk {path}"

    transport = (info.get("tran") or "").strip().lower()
    is_removable = _to_bool(info.get("rm"))
    if transport != "usb" and not is_removable:
        return False, f"{path} bukan perangkat USB/removable; disk internal dilindungi"

    is_sys, reason = _is_system_disk(name)
    if is_sys:
        return False, f"{path} dilindungi: {reason}"

    return True, "ok"


def _collect_mountpoints(blockdevices: list[dict]) -> list[str]:
    """Ambil path perangkat yang sedang ter-mount dari struktur lsblk -J."""
    mounted: list[str] = []
    for dev in blockdevices:
        if dev.get("mountpoint"):
            mounted.append(f"/dev/{dev.get('name')}")
        mounted.extend(_collect_mountpoints(dev.get("children", []) or []))
    return mounted


def mounted_partitions(device: str) -> list[str]:
    """Daftar partisi ter-mount milik perangkat (butuh lsblk tanpa root)."""
    result = subprocess.run(
        ["lsblk", "-J", "-o", "NAME,MOUNTPOINT", device],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return []
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return []
    return _collect_mountpoints(data.get("blockdevices", []))


def eject_device(device: str, log=None) -> tuple[bool, str]:
    """Unmount semua partisi lalu matikan daya perangkat via udisksctl.

    Mengembalikan (ok, pesan). Tidak membutuhkan root (udisks2 menangani
    lewat polkit).
    """
    log = log or (lambda _m: None)
    if not shutil.which("udisksctl"):
        return False, "udisksctl tidak tersedia (paket udisks2)"

    errors: list[str] = []
    for part in mounted_partitions(device):
        result = subprocess.run(
            ["udisksctl", "unmount", "-b", part, "--no-user-interaction"],
            capture_output=True,
            text=True,
        )
        message = (result.stdout or result.stderr).strip()
        log(message or f"unmount {part}")
        if result.returncode != 0:
            errors.append(f"{part}: {message}")

    result = subprocess.run(
        ["udisksctl", "power-off", "-b", device, "--no-user-interaction"],
        capture_output=True,
        text=True,
    )
    message = (result.stdout or result.stderr).strip()
    log(message or f"power-off {device}")
    if result.returncode != 0:
        errors.append(f"{device}: {message}")

    if errors:
        return False, "; ".join(errors)
    return True, f"{device} sudah di-unmount dan dimatikan dayanya"
