"""Persistent storage untuk USB Murup (Ubuntu casper & Debian live-boot).

Skema (lihat dok/TEKNIS bagian 6):
  Pilihan 1 (partisi, mode raw):
    p1 iso9660 (di-shrink) | pX ext4 casper-rw | [pY ext4 home-rw] | pZ vfat MURUP_BOOT
  Pilihan 2 (file, mode extract): casper-rw file di partisi data (maks 4 GiB FAT32).

Modul ini memuat fungsi murni (bisa diuji tanpa root) untuk perencanaan
layout dan pembuatan konfigurasi boot, serta fungsi eksekusi yang dijalankan
oleh worker ber-privilese (sgdisk/mkfs/grub-install).
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

MIB = 1024 * 1024
GIB = 1024 * MIB

BOOT_PART_BYTES = 512 * MIB
HOME_PART_BYTES = 4 * GIB
MIN_PERSIST_BYTES = 1 * GIB
MIN_FREE_RESERVE = 16 * MIB

LABELS = {
    "casper": "casper-rw",
    "live-boot": "persistence",
}
BOOT_LABEL = "MURUP_BOOT"
HOME_LABEL = "home-rw"


class PersistenceError(ValueError):
    """Kesalahan validasi/eksekusi persistent storage."""


@dataclass
class PartitionSpec:
    role: str  # "iso" | "persist" | "home" | "boot"
    label: str | None
    fstype: str  # "iso9660" | "ext4" | "vfat"
    size_bytes: int
    type_code: str  # kode tipe sgdisk (0700/8300/ef00)


@dataclass
class PersistenceLayout:
    kind: str
    partitions: list[PartitionSpec] = field(default_factory=list)

    @property
    def persistent_label(self) -> str:
        return LABELS.get(self.kind, "casper-rw")


def compute_layout(
    kind: str,
    iso_size_bytes: int,
    disk_size_bytes: int,
    persist_size_bytes: int,
    separate_home: bool = False,
) -> PersistenceLayout:
    """Hitung tata letak partisi persistent & validasi ruang. Tanpa efek samping.

    Partisi ISO tidak disentuh (iso9660 read-only); partisi baru dibuat di ruang
    bebas setelah partisi ISO yang sudah ada.
    """
    if kind not in LABELS:
        raise PersistenceError(
            f"ISO jenis '{kind}' tidak mendukung persistent storage"
        )
    if iso_size_bytes <= 0 or disk_size_bytes <= 0:
        raise PersistenceError("Ukuran ISO/disk tidak valid")
    if persist_size_bytes < MIN_PERSIST_BYTES:
        raise PersistenceError("Ukuran persistent minimal 1 GiB")

    home_bytes = HOME_PART_BYTES if separate_home else 0
    needed = persist_size_bytes + home_bytes + BOOT_PART_BYTES + MIN_FREE_RESERVE
    free = disk_size_bytes - iso_size_bytes
    if needed > free:
        raise PersistenceError(
            "Ruang disk tidak cukup: perlu "
            f"{needed / GIB:.2f} GiB di luar ISO, tersedia {max(free, 0) / GIB:.2f} GiB "
            f"(maks persistent {max(free - BOOT_PART_BYTES - home_bytes - MIN_FREE_RESERVE, 0) / GIB:.2f} GiB)"
        )

    parts = [
        PartitionSpec("persist", LABELS[kind], "ext4", persist_size_bytes, "8300"),
    ]
    if separate_home:
        parts.append(PartitionSpec("home", HOME_LABEL, "ext4", home_bytes, "8300"))
    parts.append(PartitionSpec("boot", BOOT_LABEL, "vfat", BOOT_PART_BYTES, "ef00"))
    return PersistenceLayout(kind=kind, partitions=parts)


def max_persist_bytes(kind: str, iso_size_bytes: int, disk_size_bytes: int,
                      separate_home: bool = False) -> int:
    """Sisa ruang maksimum untuk partisi persistent (bytes, 0 bila tidak cukup)."""
    if kind not in LABELS:
        return 0
    overhead = BOOT_PART_BYTES + MIN_FREE_RESERVE
    if separate_home:
        overhead += HOME_PART_BYTES
    remaining = disk_size_bytes - iso_size_bytes - overhead
    if remaining < MIN_PERSIST_BYTES:
        return 0
    return remaining


def size_to_bytes(gib: float) -> int:
    return int(float(gib) * GIB)


def grub_cfg_text(kind: str, kernel_path: str, initrd_path: str) -> str:
    """grub.cfg kustom untuk partisi MURUP_BOOT: memuat kernel/initrd dari
    partisi ISO sambil menambahkan parameter persistent."""
    kernel = "/" + kernel_path.lstrip("/")
    initrd = "/" + initrd_path.lstrip("/")
    persist_param = (
        "persistent persistent-path=/" if kind == "casper" else "persistence persistence-path=/"
    )
    return f"""\
# Dibuat otomatis oleh Murup. Jangan diedit manual.
set timeout=10
search --no-floppy --set=root --file {kernel}

menuentry "Murup: {kind} (persistent)" {{
    set gfxpayload=keep
    linux {kernel} {persist_param} --- quiet splash
    initrd {initrd}
}}

menuentry "Murup: {kind} (tanpa persistent)" {{
    set gfxpayload=keep
    linux {kernel} --- quiet splash
    initrd {initrd}
}}

menuentry "Boot dari volume berikutnya" {{
    exit 1
}}

if [ "$grub_platform" = "efi" ]; then
menuentry "Pengaturan Firmware UEFI" {{
    fwsetup
}}
fi
"""


def syslinux_cfg_text(kind: str, kernel_path: str, initrd_path: str) -> str:
    """syslinux.cfg untuk boot BIOS dari partisi MURUP_BOOT."""
    kernel = kernel_path.lstrip("/")
    initrd = initrd_path.lstrip("/")
    persist_param = (
        "persistent persistent-path=/" if kind == "casper" else "persistence persistence-path=/"
    )
    return f"""\
DEFAULT murup-persistent
PROMPT 0
TIMEOUT 100

LABEL murup-persistent
    KERNEL /{kernel}
    INITRD /{initrd}
    APPEND {persist_param} --- quiet splash

LABEL murup-nopersist
    KERNEL /{kernel}
    INITRD /{initrd}
    APPEND --- quiet splash
"""


def persistence_conf_text() -> str:
    """Isi /persistence.conf untuk Debian live-boot."""
    return "/ union\n"


def part_dev(device: str, number: int) -> str:
    """Nama perangkat partisi, mis. (/dev/sdb, 1) -> /dev/sdb1,
    (/dev/nvme0n1, 2) -> /dev/nvme0n1p2, (/dev/mmcblk0, 1) -> /dev/mmcblk0p1."""
    sep = "p" if device and device[-1].isdigit() else ""
    return f"{device}{sep}{number}"


# ---------------------------------------------------------------------------
# Eksekusi (root / worker)
# ---------------------------------------------------------------------------

def _run(cmd: list[str], log=print, check: bool = True) -> subprocess.CompletedProcess:
    log("+ " + " ".join(_unwrap(c) for c in cmd))
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.stdout.strip():
        log(result.stdout.strip())
    if result.returncode != 0:
        stderr = _unwrap(result.stderr or "")
        if stderr:
            log(stderr)
        if check:
            detail = f": {stderr}" if stderr else ""
            raise PersistenceError(
                f"Perintah gagal ({result.returncode}): {' '.join(cmd)}{detail}"
            )
    return result


def _part_start_sector(device: str, index: int) -> int:
    result = subprocess.run(
        ["sgdisk", "-i", str(index), device],
        capture_output=True,
        text=True,
        check=True,
    )
    for line in result.stdout.splitlines():
        if "First sector:" in line:
            return int(line.split(":", 1)[1].strip().split()[0])
    raise PersistenceError(f"Tidak bisa membaca start sector partisi {index}")


def _last_partition_number(device: str) -> int:
    result = subprocess.run(
        ["sgdisk", "-p", device], capture_output=True, text=True, check=True
    )
    numbers = []
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if stripped and stripped[0].isdigit():
            numbers.append(int(stripped.split()[0]))
    if not numbers:
        raise PersistenceError("Tidak ada partisi pada perangkat")
    return max(numbers)


def _reread_partition_table(device: str, log=print) -> None:
    """Minta kernel membaca ulang tabel partisi (beberapa metode cadangan)."""
    for cmd in (
        ["partprobe", device],
        ["blockdev", "--rereadpt", device],
        ["partx", "-u", device],
    ):
        result = subprocess.run(cmd, capture_output=True, text=True)
        message = _unwrap(result.stderr or result.stdout or "")
        if result.returncode == 0:
            log(f"{cmd[0]}: tabel partisi dimuat ulang")
            break
        log(f"{cmd[0]} gagal: {message}")
    subprocess.run(["udevadm", "settle"], capture_output=True)


def _write_boot_files(mountpoint: str, kind: str, kernel: str, initrd: str,
                      log=print) -> None:
    grub_dir = Path(mountpoint) / "EFI" / "BOOT"
    grub_dir.mkdir(parents=True, exist_ok=True)
    (grub_dir / "grub.cfg").write_text(grub_cfg_text(kind, kernel, initrd))
    # salinan kedua di /grub untuk boot lewat konfigurasi alternatif
    alt = Path(mountpoint) / "grub"
    alt.mkdir(parents=True, exist_ok=True)
    (alt / "grub.cfg").write_text(grub_cfg_text(kind, kernel, initrd))

    if kind == "live-boot":
        (Path(mountpoint) / "persistence.conf").write_text(persistence_conf_text())

    syslinux_cfg = Path(mountpoint) / "syslinux.cfg"
    syslinux_cfg.write_text(syslinux_cfg_text(kind, kernel, initrd))
    log(f"grub.cfg ditulis ke {grub_dir / 'grub.cfg'}")


def create_persistence(
    device: str,
    kind: str,
    iso_size_bytes: int,
    disk_size_bytes: int,
    persist_size_bytes: int,
    kernel_path: str = "/casper/vmlinuz",
    initrd_path: str = "/casper/initrd",
    separate_home: bool = False,
    log=print,
    run=_run,
) -> dict:
    """Buat persistent storage di USB (dipanggil setelah raw write selesai).

    Langkah: shrink partisi iso9660 -> buat partisi persistent (+ home) ->
    partisi boot FAT32 -> mkfs -> pasang grub2 (UEFI) + syslinux (BIOS bila ada)
    -> tulis grub.cfg/syslinux.cfg kustom -> verifikasi label.
    """
    layout = compute_layout(kind, iso_size_bytes, disk_size_bytes,
                            persist_size_bytes, separate_home)

    # 1. Pastikan tidak ada partisi ter-mount, lalu relokasi backup GPT ke
    #    ujung disk (ISO menaruh backup GPT di akhir citra, bukan akhir disk).
    _unmount_all(device, log)
    run(["sgdisk", "-e", device], log=log)

    # 2. Tambah partisi persistent / home / boot di ruang bebas setelah partisi
    #    ISO yang sudah ada (iso9660 tidak diubah agar tetap bisa boot).
    #    Partisi dengan label sama yang sudah ada (sisa percobaan sebelumnya)
    #    dipakai ulang agar tidak menumpuk partisi.
    existing = _partition_numbers_by_name(device)
    created: dict[str, str] = {}
    for spec in layout.partitions:
        if spec.label in existing:
            number = existing[spec.label]
            log(f"memakai ulang partisi {number} ({spec.label})")
        else:
            sectors = spec.size_bytes // 512
            run(
                [
                    "sgdisk",
                    "-n", f"0:0:+{sectors}",
                    "-t", f"0:{spec.type_code}",
                    "-c", f"0:{spec.label}",
                    device,
                ],
                log=log,
            )
            number = _last_partition_number(device)
            existing[spec.label or ""] = number
        created[spec.role] = part_dev(device, number)

    _reread_partition_table(device)
    for spec in layout.partitions:
        _wait_partition(device, created[spec.role], spec.size_bytes, log=log)

    # 3. mkfs lalu verifikasi filesystem benar-benar tersimpan di drive
    #    (mendeteksi flashdisk palsu/rusak yang membuang tulisan).
    for spec in layout.partitions:
        target = created[spec.role]
        if spec.fstype == "ext4":
            run(["mkfs.ext4", "-F", "-L", spec.label, target], log=log)
        elif spec.fstype == "vfat":
            run(["mkfs.vfat", "-F32", "-n", spec.label, target], log=log)
        if not _verify_filesystem(target, spec.fstype):
            raise PersistenceError(
                f"Verifikasi gagal: filesystem {spec.fstype} pada {target} tidak terbaca "
                "setelah ditulis. USB kemungkinan palsu/rusak (data tidak tersimpan)."
            )
        log(f"verifikasi {spec.fstype} pada {target}: ok")

    # 4. Partisi boot: grub2 EFI + syslinux BIOS + config kustom
    boot_part = created["boot"]
    with tempfile.TemporaryDirectory(prefix="murup-boot-") as mnt:
        run(["mount", "-t", "vfat", boot_part, mnt], log=log)
        try:
            efi_ok = run(
                [
                    "grub-install",
                    "--target=x86_64-efi",
                    f"--efi-directory={mnt}",
                    "--no-nvram",
                    "--removable",
                    device,
                ],
                log=log,
                check=False,
            ).returncode == 0
            if not efi_ok:
                log("peringatan: grub-install EFI gagal; boot UEFI custom tidak tersedia")
            _write_boot_files(mnt, kind, kernel_path, initrd_path, log=log)

            bios_ok = False
            if os.path.isdir("/usr/lib/syslinux/modules/bios") or subprocess.run(
                ["sh", "-c", "command -v syslinux"], capture_output=True
            ).returncode == 0:
                syslinux = subprocess.run(
                    ["syslinux", "--install", boot_part],
                    capture_output=True,
                    text=True,
                )
                bios_ok = syslinux.returncode == 0
                log(("syslinux terpasang di " + boot_part) if bios_ok
                    else "peringatan: syslinux gagal dipasang (BIOS persistent dilewati)")
            else:
                log("peringatan: paket syslinux tidak ada; boot BIOS persistent dilewati")
        finally:
            run(["umount", mnt], log=log, check=False)

    # 5. Bila ESP Murup siap, nonaktifkan ESP bawaan ISO (partisi 2) agar
    #    firmware UEFI memakai grub.cfg Murup (yang menyertakan `persistent`)
    #    dan bukan grub.cfg ISO yang tanpa parameter persistent.
    if efi_ok and _partition_type_code(device, 2) == "EF00":
        run(["sgdisk", "-t", "2:0700", device], log=log, check=False)
        log("ESP bawaan ISO (partisi 2) dinonaktifkan; UEFI memakai MURUP_BOOT")

    # 6. Verifikasi
    labels_ok = _verify_labels(device, layout)
    return {
        "device": device,
        "kind": kind,
        "persistent_label": layout.persistent_label,
        "partitions": created,
        "efi_boot": efi_ok,
        "bios_boot": bios_ok,
        "labels_verified": labels_ok,
    }


def _unwrap(text: str) -> str:
    return " ".join(text.split())


def _partition_numbers_by_name(device: str) -> dict[str, int]:
    """Peta nama partisi -> nomor dari `sgdisk -p` (untuk reuse saat retry)."""
    result = subprocess.run(["sgdisk", "-p", device], capture_output=True, text=True)
    mapping: dict[str, int] = {}
    if result.returncode != 0:
        return mapping
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 6 and parts[0].isdigit():
            mapping[parts[-1]] = int(parts[0])
    return mapping


def _blockdev_size(path: str) -> int:
    result = subprocess.run(["blockdev", "--getsize64", path], capture_output=True, text=True)
    try:
        return int(result.stdout.strip())
    except ValueError:
        return 0


def _verify_filesystem(path: str, fstype: str) -> bool:
    """Baca magic bytes langsung dari drive untuk memastikan mkfs benar tersimpan.

    Flashdisk palsu/rusak bisa menerima tulisan tanpa error tetapi mengembalikan
    nol saat dibaca; verifikasi ini menangkap kasus tersebut.
    """
    try:
        with open(path, "rb") as handle:
            if fstype == "ext4":
                handle.seek(1024)
                superblock = handle.read(64)
                return len(superblock) >= 58 and superblock[56:58] == b"\x53\xef"
            if fstype == "vfat":
                boot = handle.read(512)
                return (
                    len(boot) >= 512
                    and boot[510:512] == b"\x55\xaa"
                    and boot[82:87].upper() == b"FAT32"
                )
    except OSError:
        return False
    return True


def _wait_partition(device: str, path: str, expected_bytes: int, log=print,
                    attempts: int = 20) -> int:
    """Tunggu kernel/udev mengenali partisi baru; gagal = hentikan proses."""
    size = 0
    for _ in range(attempts):
        if os.path.exists(path):
            size = _blockdev_size(path)
            if size and abs(size - expected_bytes) <= 8 * MIB:
                return size
        # perangkat bisa ter-auto-mount / tabel masih dipakai: bersihkan lagi
        _unmount_all(device, log=log)
        _reread_partition_table(device, log=lambda _m: None)
        time.sleep(0.5)
    raise PersistenceError(
        f"Kernel belum mengenali partisi baru {path} (terdeteksi {size or 0} B, "
        f"diharapkan {expected_bytes} B). Perangkat tampak masih dipakai sistem. "
        "Cabut lalu colok ulang USB, kemudian ulangi proses (ISO sudah tertulis, "
        "centang persistent lagi dan mulai)."
    )


def _partition_type_code(device: str, number: int) -> str | None:
    """Kode tipe partisi (mis. 'EF00') dari `sgdisk -i`."""
    result = subprocess.run(
        ["sgdisk", "-i", str(number), device], capture_output=True, text=True
    )
    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        if "Code:" in line:
            return line.split(":", 1)[1].strip().split()[0].upper()
    return None


def _unmount_all(device: str, log=print) -> None:
    result = subprocess.run(
        ["lsblk", "-J", "-o", "NAME,MOUNTPOINT", device],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return
    try:
        data = __import__("json").loads(result.stdout or "{}")
    except Exception:  # noqa: BLE001
        return

    def walk(devices):
        for dev in devices:
            mp = dev.get("mountpoint")
            if mp:
                part = f"/dev/{dev['name']}"
                for command in (
                    ["udisksctl", "unmount", "-b", part, "--no-user-interaction"],
                    ["umount", part],
                    ["umount", "-l", part],
                ):
                    result = subprocess.run(command, capture_output=True, text=True)
                    if result.returncode == 0:
                        log(f"unmount {part}")
                        break
                else:
                    log(f"peringatan: gagal unmount {part} (masih ter-mount)")
            walk(dev.get("children", []) or [])

    walk(data.get("blockdevices", []))


def _verify_labels(device: str, layout: PersistenceLayout) -> bool:
    result = subprocess.run(["blkid"], capture_output=True, text=True)
    if result.returncode != 0:
        return False
    output = result.stdout
    for spec in layout.partitions[1:]:
        if spec.label and f'LABEL="{spec.label}"' not in output:
            return False
    return True
