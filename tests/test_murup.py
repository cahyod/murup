"""Unit test inti Murup (tidak butuh root; bukan test GUI)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from murup import device_manager, iso_inspector, persistence, writer  # noqa: E402

UBUNTU_ISO = Path("/home/heker/Master/ubuntu-24.04.5.1-desktop-amd64.iso")


class DeviceManagerTests(unittest.TestCase):
    def test_parse_filters_internal_disk(self):
        blockdevices = [
            {
                "name": "nvme0n1", "type": "disk", "tran": "nvme", "rm": False,
                "model": "Samsung SSD", "size": 512_000_000_000,
                "children": [{"name": "nvme0n1p2", "mountpoint": "/"}],
            },
            {
                "name": "sdb", "type": "disk", "tran": "usb", "rm": True,
                "model": "Kingston DataTraveler", "size": 32_000_000_000,
                "children": [{"name": "sdb1", "mountpoint": "/media/usb"}],
            },
            {
                "name": "sdc", "type": "disk", "tran": "sata", "rm": False,
                "model": "Internal HDD", "size": 1_000_000_000_000,
                "children": [],
            },
            {
                "name": "sr0", "type": "rom", "tran": "sata", "rm": True,
                "model": "DVD", "size": 1_000_000,
            },
        ]
        result = device_manager.parse_usb_devices(blockdevices)
        self.assertEqual(len(result), 1)
        usb = result[0]
        self.assertEqual(usb.path, "/dev/sdb")
        self.assertEqual(usb.model, "Kingston DataTraveler")
        self.assertEqual(usb.mountpoints, ["/media/usb"])
        self.assertIn("/dev/sdb", usb.label)

    def test_removable_without_tran_is_included(self):
        devices = [{
            "name": "sdd", "type": "disk", "tran": None, "rm": True,
            "model": "Generic Flash", "size": 8_000_000_000, "children": [],
        }]
        result = device_manager.parse_usb_devices(devices)
        self.assertEqual([d.path for d in result], ["/dev/sdd"])

    def test_zero_size_card_reader_skipped(self):
        devices = [{
            "name": "sda", "type": "disk", "tran": "usb", "rm": True,
            "model": "SD/MMC CRW", "size": 0, "children": [],
        }]
        self.assertEqual(device_manager.parse_usb_devices(devices), [])

    def test_human_size(self):
        self.assertEqual(device_manager.human_size(512), "512 B")
        self.assertEqual(device_manager.human_size(1024), "1.0 KiB")
        self.assertEqual(device_manager.human_size(32 * 1024**3), "32.0 GiB")

    def test_validate_rejects_non_dev_and_missing(self):
        ok, reason = device_manager.validate_target_device("/tmp/foo.img")
        self.assertFalse(ok)
        self.assertIn("tidak valid", reason)
        ok, reason = device_manager.validate_target_device("/dev/tidakada123")
        self.assertFalse(ok)
        ok, reason = device_manager.validate_target_device("/dev/loop0", allow_loop=False)
        self.assertFalse(ok)
        self.assertIn("loop", reason)
        ok, reason = device_manager.validate_target_device("/dev/loop0", allow_loop=True)
        self.assertTrue(ok)


class IsoInspectorTests(unittest.TestCase):
    def test_classify_windows(self):
        info = iso_inspector.classify_entries([
            "sources/install.wim", "bootmgr", "bootmgr.efi", "sources/boot.wim",
        ])
        self.assertEqual(info.kind, "windows")
        self.assertFalse(info.supports_persistence)

    def test_classify_casper(self):
        info = iso_inspector.classify_entries([
            "casper/vmlinuz", "casper/initrd", "casper/filesystem.squashfs",
            "boot/grub/grub.cfg",
        ])
        self.assertEqual(info.kind, "casper")
        self.assertEqual(info.kernel_path, "/casper/vmlinuz")
        self.assertEqual(info.initrd_path, "/casper/initrd")
        self.assertEqual(info.persistent_kind, "casper")
        self.assertTrue(info.supports_persistence)

    def test_classify_live_boot(self):
        info = iso_inspector.classify_entries([
            "live/vmlinuz-6.1.0-18-amd64", "live/initrd.img-6.1.0-18-amd64",
            "live/filesystem.squashfs", "d-i/",
        ])
        self.assertEqual(info.kind, "live-boot")
        self.assertEqual(info.persistent_kind, "live-boot")

    def test_classify_unknown(self):
        info = iso_inspector.classify_entries(["README.txt", "data/file.bin"])
        self.assertEqual(info.kind, "unknown")
        self.assertIsNone(info.persistent_kind)

    def test_inspect_real_ubuntu_iso(self):
        if not UBUNTU_ISO.exists():
            self.skipTest("ISO Ubuntu tidak tersedia")
        info = iso_inspector.inspect_iso(UBUNTU_ISO)
        self.assertEqual(info.kind, "casper")
        self.assertTrue(info.kernel_path and info.kernel_path.startswith("/casper/vmlinuz"))
        self.assertTrue(info.initrd_path and info.initrd_path.startswith("/casper/initrd"))
        self.assertGreater(info.size_bytes, 1_000_000_000)

    def test_checksum_sha256_and_md5(self):
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(b"murup" * 1000)
            path = handle.name
        try:
            sha = iso_inspector.compute_checksum(path, "sha256")
            md5 = iso_inspector.compute_checksum(path, "md5")
            expected_sha = __import__("hashlib").sha256(b"murup" * 1000).hexdigest()
            expected_md5 = __import__("hashlib").md5(b"murup" * 1000).hexdigest()
            self.assertEqual(sha, expected_sha)
            self.assertEqual(md5, expected_md5)
            self.assertTrue(iso_inspector.verify_checksum(path, expected_sha))
            self.assertFalse(iso_inspector.verify_checksum(path, "0" * 64))
        finally:
            os.unlink(path)

    def test_progress_callback_called(self):
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(b"x" * 100_000)
            path = handle.name
        calls = []
        try:
            iso_inspector.compute_checksum(path, "sha256", lambda done, total: calls.append((done, total)))
            self.assertEqual(calls[-1], (100_000, 100_000))
        finally:
            os.unlink(path)


class PersistenceTests(unittest.TestCase):
    ISO = 6 * persistence.GIB
    DISK = 32 * persistence.GIB

    def test_layout_casper(self):
        layout = persistence.compute_layout("casper", self.ISO, self.DISK, 10 * persistence.GIB)
        self.assertEqual(layout.persistent_label, "casper-rw")
        # Partisi ISO tidak disentuh; hanya partisi persistent + boot yang dibuat
        roles = [p.role for p in layout.partitions]
        self.assertEqual(roles, ["persist", "boot"])
        labels = {p.role: p.label for p in layout.partitions}
        self.assertEqual(labels["persist"], "casper-rw")
        self.assertEqual(labels["boot"], "MURUP_BOOT")
        self.assertEqual(layout.partitions[0].size_bytes, 10 * persistence.GIB)
        self.assertEqual(layout.partitions[1].size_bytes, persistence.BOOT_PART_BYTES)
        self.assertEqual(layout.partitions[1].type_code, "ef00")

    def test_layout_live_boot_with_home(self):
        layout = persistence.compute_layout(
            "live-boot", self.ISO, self.DISK, 8 * persistence.GIB, separate_home=True
        )
        roles = [p.role for p in layout.partitions]
        self.assertEqual(roles, ["persist", "home", "boot"])
        self.assertEqual(layout.partitions[0].label, "persistence")
        self.assertEqual(layout.partitions[1].label, "home-rw")
        self.assertEqual(layout.partitions[1].size_bytes, persistence.HOME_PART_BYTES)

    def test_layout_errors(self):
        with self.assertRaises(persistence.PersistenceError):
            persistence.compute_layout("windows", self.ISO, self.DISK, 10 * persistence.GIB)
        with self.assertRaises(persistence.PersistenceError):
            persistence.compute_layout("casper", self.ISO, self.DISK, 512 * persistence.MIB)
        # sisa ruang 2 GiB, minta 4 GiB persistent -> harus ditolak
        with self.assertRaises(persistence.PersistenceError):
            persistence.compute_layout("casper", self.ISO, 8 * persistence.GIB, 4 * persistence.GIB)

    def test_max_persist_bytes(self):
        max_bytes = persistence.max_persist_bytes("casper", self.ISO, self.DISK)
        self.assertEqual(
            max_bytes,
            self.DISK - self.ISO - persistence.BOOT_PART_BYTES - persistence.MIN_FREE_RESERVE,
        )
        self.assertEqual(persistence.max_persist_bytes("windows", self.ISO, self.DISK), 0)
        self.assertEqual(persistence.max_persist_bytes("casper", self.ISO, 7 * persistence.GIB), 0)

    def test_grub_cfg_casper(self):
        cfg = persistence.grub_cfg_text("casper", "/casper/vmlinuz", "/casper/initrd")
        self.assertIn("linux /casper/vmlinuz persistent persistent-path=/ --- quiet splash", cfg)
        self.assertIn("initrd /casper/initrd", cfg)
        self.assertIn("search --no-floppy --set=root --file /casper/vmlinuz", cfg)
        self.assertIn("tanpa persistent", cfg)

    def test_grub_cfg_live_boot(self):
        cfg = persistence.grub_cfg_text("live-boot", "live/vmlinuz-6.1", "live/initrd.img-6.1")
        self.assertIn("persistence persistence-path=/", cfg)
        self.assertNotIn("--- quiet splash\n        initrd /live", cfg)

    def test_syslinux_cfg(self):
        cfg = persistence.syslinux_cfg_text("casper", "casper/vmlinuz", "casper/initrd")
        self.assertIn("KERNEL /casper/vmlinuz", cfg)
        self.assertIn("INITRD /casper/initrd", cfg)
        self.assertIn("APPEND persistent persistent-path=/", cfg)

    def test_persistence_conf(self):
        self.assertEqual(persistence.persistence_conf_text(), "/ union\n")

    def test_part_dev(self):
        self.assertEqual(persistence.part_dev("/dev/sdb", 1), "/dev/sdb1")
        self.assertEqual(persistence.part_dev("/dev/nvme0n1", 2), "/dev/nvme0n1p2")
        self.assertEqual(persistence.part_dev("/dev/mmcblk0", 1), "/dev/mmcblk0p1")

    def test_size_to_bytes(self):
        self.assertEqual(persistence.size_to_bytes(1.5), int(1.5 * persistence.GIB))
        self.assertEqual(persistence.size_to_bytes(0), 0)

    def test_verify_filesystem_ext4_magic(self):
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(b"\x00" * 2048)
            path = handle.name
        try:
            self.assertFalse(persistence._verify_filesystem(path, "ext4"))
            with open(path, "r+b") as handle:
                handle.seek(1024 + 56)
                handle.write(b"\x53\xef")
            self.assertTrue(persistence._verify_filesystem(path, "ext4"))
        finally:
            os.unlink(path)

    def test_verify_filesystem_vfat_magic(self):
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            boot = bytearray(512)
            handle.write(bytes(boot))
            path = handle.name
        try:
            self.assertFalse(persistence._verify_filesystem(path, "vfat"))
            with open(path, "r+b") as handle:
                handle.seek(82)
                handle.write(b"FAT32   ")
                handle.seek(510)
                handle.write(b"\x55\xaa")
            self.assertTrue(persistence._verify_filesystem(path, "vfat"))
        finally:
            os.unlink(path)

    def test_verify_filesystem_missing_device(self):
        self.assertFalse(persistence._verify_filesystem("/dev/tidak-ada-xyz", "ext4"))

    def test_create_persistence_sequence_with_mocks(self):
        from unittest import mock

        commands: list[list[str]] = []

        def fake_run(cmd, log=print, check=True):
            commands.append(list(cmd))

            class Result:
                returncode = 0
                stdout = ""
                stderr = ""

            return Result()

        with mock.patch.object(persistence, "_part_start_sector", return_value=2048), \
                mock.patch.object(persistence, "_last_partition_number", side_effect=[2, 3]), \
                mock.patch.object(persistence, "_unmount_all"), \
                mock.patch.object(persistence, "_reread_partition_table"), \
                mock.patch.object(persistence, "_wait_partition"), \
                mock.patch.object(persistence, "_partition_numbers_by_name", return_value={}), \
                mock.patch.object(persistence, "_verify_filesystem", return_value=True), \
                mock.patch.object(persistence, "_verify_labels", return_value=True):
            result = persistence.create_persistence(
                device="/dev/sdz",
                kind="casper",
                iso_size_bytes=6 * persistence.GIB,
                disk_size_bytes=32 * persistence.GIB,
                persist_size_bytes=10 * persistence.GIB,
                log=lambda _m: None,
                run=fake_run,
            )

        flat = [" ".join(c) for c in commands]
        self.assertTrue(any(c.startswith("sgdisk -e /dev/sdz") for c in flat))
        self.assertFalse(any("-d 1" in c for c in flat))  # partisi ISO tidak dihapus
        self.assertTrue(any("mkfs.ext4 -F -L casper-rw /dev/sdz2" in c for c in flat))
        self.assertTrue(any("mkfs.vfat -F32 -n MURUP_BOOT /dev/sdz3" in c for c in flat))
        self.assertTrue(any("grub-install --target=x86_64-efi" in c for c in flat))
        self.assertEqual(result["partitions"], {"persist": "/dev/sdz2", "boot": "/dev/sdz3"})
        self.assertTrue(result["efi_boot"])
        self.assertFalse(result["bios_boot"])  # syslinux tidak terpasang di sistem uji
        self.assertTrue(result["labels_verified"])


class WriterTests(unittest.TestCase):
    def test_build_flash_argv(self):
        argv = writer.build_flash_argv("/tmp/x.iso", "/dev/sdb", 10.0, True)
        self.assertIn("flash", argv)
        self.assertIn("--iso", argv)
        self.assertIn("/tmp/x.iso", argv)
        self.assertIn("--persist-gib", argv)
        self.assertIn("10.0", argv)
        self.assertIn("--separate-home", argv)
        # perintah inti worker
        self.assertTrue(argv[-1].endswith(("murup-privileged", "privileged")) or "murup" in " ".join(argv))

    def test_build_flash_argv_no_persist(self):
        argv = writer.build_flash_argv("/tmp/x.iso", "/dev/sdb")
        self.assertIn("0.0", argv)
        self.assertNotIn("--separate-home", argv)


class WriterStreamTests(unittest.TestCase):
    def test_stream_worker_success(self):
        code = (
            "import json, sys\n"
            "print(json.dumps({'event': 'progress', 'percent': 50}))\n"
            "print(json.dumps({'event': 'result', 'device': '/dev/sdb'}))\n"
        )
        events: list[dict] = []
        result = writer.stream_worker(
            [sys.executable, "-c", code], events.append
        )
        self.assertEqual(result["device"], "/dev/sdb")
        self.assertEqual([e["event"] for e in events], ["progress", "result"])

    def test_stream_worker_error(self):
        code = (
            "import json, sys\n"
            "print(json.dumps({'event': 'error', 'message': 'boom'}))\n"
            "sys.exit(1)\n"
        )
        with self.assertRaises(writer.FlashError) as ctx:
            writer.stream_worker([sys.executable, "-c", code], lambda e: None)
        self.assertIn("boom", str(ctx.exception))

    def test_stream_worker_missing_command(self):
        with self.assertRaises(writer.FlashError):
            writer.stream_worker(["/nonexistent/perintah"], lambda e: None)


class DeviceLockTests(unittest.TestCase):
    def test_exclusive_lock_per_device(self):
        from murup import privileged

        with tempfile.TemporaryDirectory() as tmp:
            os.environ["MURUP_LOCK_DIR"] = tmp
            try:
                first = privileged.acquire_device_lock("/dev/sdz")
                self.assertIsNotNone(first)
                assert first is not None
                self.assertIsNone(privileged.acquire_device_lock("/dev/sdz"))
                # perangkat berbeda tidak diblokir
                other = privileged.acquire_device_lock("/dev/sdy")
                self.assertIsNotNone(other)
                assert other is not None
                other.close()
                first.close()
                again = privileged.acquire_device_lock("/dev/sdz")
                self.assertIsNotNone(again)
                assert again is not None
                again.close()
            finally:
                os.environ.pop("MURUP_LOCK_DIR", None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
