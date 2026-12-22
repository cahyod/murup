"""Inspeksi berkas ISO: deteksi jenis boot (casper / live-boot / Windows),
lokasi kernel & initrd, serta perhitungan/verifikasi checksum."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

CHUNK_SIZE = 4 * 1024 * 1024


@dataclass
class IsoInfo:
    path: str
    size_bytes: int
    kind: str  # "casper" | "live-boot" | "windows" | "unknown"
    kernel_path: str | None = None
    initrd_path: str | None = None
    persistent_kind: str | None = None
    entries_count: int = 0
    details: dict = field(default_factory=dict)

    @property
    def supports_persistence(self) -> bool:
        return self.persistent_kind is not None

    @property
    def kind_label(self) -> str:
        return {
            "casper": "Linux (casper/Ubuntu)",
            "live-boot": "Linux (live-boot/Debian)",
            "windows": "Windows",
            "unknown": "Tidak diketahui",
        }.get(self.kind, self.kind)


def _parse_7z_listing(output: str) -> list[str]:
    """Parse keluaran `7z l -ba`. Tetap dipakai walau 7z mengembalikan
    kode 2 (mis. ISO terpotong) selama daftar berkas terbaca."""
    entries: list[str] = []
    for line in output.splitlines():
        # Format 7z -ba:
        #   tanggal waktu attr [ukuran ukuran] path
        # Directory: "2026-09-15 06:18:30 D.... .disk"
        # File:      "2026-09-15 06:18:09 .....  0  0 .disk/base_installable"
        match = re.match(
            r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+[A-Za-z.]{5}\s+"
            r"(?:\s*-?\d+\s+-?\d+\s+)?(.+)$",
            line,
        )
        if match:
            entries.append(match.group(1).strip())
    return entries


def list_iso_entries(iso_path: str | os.PathLike) -> list[str]:
    """Daftar path di dalam ISO (tanpa root). Pakai 7z, fallback xorriso."""
    iso_path = str(iso_path)
    seven_zip = shutil.which("7z") or shutil.which("7za")
    if seven_zip:
        result = subprocess.run(
            [seven_zip, "l", "-ba", iso_path],
            capture_output=True,
            text=True,
        )
        entries = _parse_7z_listing(result.stdout)
        if entries:
            return entries

    xorriso = shutil.which("xorriso")
    if xorriso:
        result = subprocess.run(
            [xorriso, "-indev", iso_path, "-find", "/", "-maxdepth", "3"],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return [line.strip() for line in result.stdout.splitlines() if line.strip()]

    raise RuntimeError(
        "Tidak bisa membaca isi ISO: pasang paket p7zip-full atau xorriso"
    )


def classify_entries(entries: list[str]) -> IsoInfo:
    """Tentukan jenis ISO dari daftar path di dalamnya."""
    norm = {e.lstrip("./").lower() for e in entries if e}
    lower_map = {e.lower(): e for e in entries}

    def find(predicate) -> str | None:
        for lower, original in lower_map.items():
            if predicate(lower.lstrip("./")):
                return original
        return None

    # Windows: sources/install.wim atau install.esd dan bootmgr
    if any(
        p.startswith("sources/install.wim")
        or p.startswith("sources/install.esd")
        for p in norm
    ) or "bootmgr" in norm or "bootmgr.efi" in norm:
        kernel = find(lambda p: p.startswith("casper/") and "vmlinuz" in p)
        return IsoInfo(
            path="",
            size_bytes=0,
            kind="windows",
            kernel_path=kernel,
            entries_count=len(entries),
        )

    # Ubuntu / casper
    kernel_hint = find(
        lambda p: p in ("casper/vmlinuz", "casper/vmlinuz.efi")
        or (p.startswith("casper/vmlinuz") and not p.endswith("/"))
    )
    initrd_hint = find(lambda p: p == "casper/initrd" or p.startswith("casper/initrd"))
    if kernel_hint and initrd_hint:
        return IsoInfo(
            path="",
            size_bytes=0,
            kind="casper",
            kernel_path="/" + kernel_hint.lstrip("/"),
            initrd_path="/" + initrd_hint.lstrip("/"),
            persistent_kind="casper",
            entries_count=len(entries),
        )

    # Debian live-boot: live/vmlinuz-* + live/initrd.img-*
    deb_kernel = find(
        lambda p: p.startswith("live/vmlinuz") or p.startswith("live/bzimage")
    )
    deb_initrd = find(lambda p: p.startswith("live/initrd"))
    if deb_kernel and deb_initrd:
        return IsoInfo(
            path="",
            size_bytes=0,
            kind="live-boot",
            kernel_path="/" + deb_kernel.lstrip("/"),
            initrd_path="/" + deb_initrd.lstrip("/"),
            persistent_kind="live-boot",
            entries_count=len(entries),
        )

    return IsoInfo(path="", size_bytes=0, kind="unknown", entries_count=len(entries))


def inspect_iso(iso_path: str | os.PathLike) -> IsoInfo:
    """Baca metadata ISO: ukuran, jenis, kernel/initrd, dukungan persistent."""
    path = Path(iso_path)
    if not path.is_file():
        raise FileNotFoundError(f"Berkas ISO tidak ditemukan: {iso_path}")
    entries = list_iso_entries(path)
    info = classify_entries(entries)
    info.path = str(path)
    info.size_bytes = path.stat().st_size
    return info


def is_valid_iso_name(path: str | os.PathLike) -> bool:
    return str(path).lower().endswith((".iso", ".img"))


def compute_checksum(
    file_path: str | os.PathLike,
    algorithm: str = "sha256",
    progress: Callable[[int, int], None] | None = None,
) -> str:
    """Hitung checksum berkas secara streaming. progress(bytes_done, total)."""
    digest = hashlib.new(algorithm)
    total = os.path.getsize(file_path)
    done = 0
    with open(file_path, "rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
            done += len(chunk)
            if progress:
                progress(min(done, total), total)
    return digest.hexdigest()


def verify_checksum(
    file_path: str | os.PathLike,
    expected: str,
    algorithm: str = "sha256",
) -> bool:
    return compute_checksum(file_path, algorithm).lower() == expected.strip().lower()


def read_iso_file(iso_path: str | os.PathLike, entry: str) -> bytes:
    """Baca satu berkas kecil dari dalam ISO (mis. boot/grub/grub.cfg)."""
    seven_zip = shutil.which("7z") or shutil.which("7za")
    if not seven_zip:
        raise RuntimeError("7z diperlukan untuk membaca berkas dari ISO")
    result = subprocess.run(
        [seven_zip, "x", "-so", str(iso_path), entry.lstrip("/")],
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Gagal membaca {entry} dari ISO")
    return result.stdout
