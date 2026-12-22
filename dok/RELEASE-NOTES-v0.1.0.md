Murup 0.1.0 - Catatan Rilis
===========================

Tanggal: 22 Desember 2026
Paket: murup_0.1.0_all.deb (23 KB)
Lisensi: GPL-3.0-or-later

Fitur
-----
- Deteksi USB otomatis (lsblk) dengan proteksi disk internal; perangkat
  non-USB dan disk sistem ditolak oleh worker ber-privilese.
- Validasi berkas ISO/IMG dan checksum SHA256/SHA1/MD5.
- Deteksi jenis ISO: casper (Ubuntu), live-boot (Debian), Windows, unknown.
- Tulis raw dengan progress real-time (persen, kecepatan, ETA) dan log.
- Opsi skema partisi GPT/MBR, sistem berkas FAT32/NTFS/exFAT, label volume.
- Persistent storage untuk Linux Live:
  * casper (Ubuntu): partisi ext4 `casper-rw` + `MURUP_BOOT` (grub2 UEFI +
    grub.cfg kustom dengan `persistent`), opsi partisi `home-rw` 4 GiB.
  * live-boot (Debian): partisi `persistence` + `persistence.conf`.
  * Partisi ISO tidak diubah; partisi baru dibuat di ruang bebas.
  * Verifikasi magic bytes ext4/FAT32 setelah mkfs (deteksi drive palsu).
- CLI: `murup --devices | --iso X --info | --checksum | --iso X --device Y`.
- GUI GTK4 + Libadwaita: tombol Keluarkan USB dan Keluar aktif setelah
  proses selesai; jendela menolak ditutup saat menulis.
- Worker pkexec + policy Polkit; kunci per perangkat (flock) mencegah dua
  proses menulis bersamaan.

Instalasi
---------
    sudo apt install ./murup_0.1.0_all.deb
atau dobel-klik berkas .deb di Ubuntu 24.04.

Verifikasi paket
----------------
    sha256sum -c SHA256SUMS
    gpg --verify SHA256SUMS.asc SHA256SUMS

Batasan yang diketahui
----------------------
- ISO Windows: baru deteksi + raw write; ekstraksi install.wim dan
  UEFI:NTFS belum tersedia.
- Persistent berbasis file (mode extract) belum tersedia; hanya skema
  partisi.
- Boot BIOS persistent memerlukan paket syslinux/extlinux.
- Uji boot end-to-end belum selesai karena flashdisk uji yang tersedia
  terbukti palsu/rusak; diperlukan USB asli minimal 16 GB.
- Tombol "Cek Kesehatan USB" (f3) direncanakan untuk rilis berikutnya.

Kontak
------
Murup Project <wecare@cahyo.web.id>
