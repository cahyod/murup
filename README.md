# Murup

Pembuat USB bootable modern untuk Ubuntu Desktop 24.04+ (GTK4 + Libadwaita).
Lihat `dok/PRD` dan `dok/TEKNIS` untuk spesifikasi lengkap.

## Fitur (MVP)

- Deteksi USB otomatis (lsblk): hanya USB/removable; disk internal disembunyikan
  dan ditolak oleh validasi (`device_manager.validate_target_device`).
- Validasi berkas .iso/.img + hitung checksum SHA256/MD5/SHA1.
- Deteksi jenis ISO otomatis: casper (Ubuntu), live-boot (Debian), Windows.
- Tulis raw dd dengan progress real-time (persen, kecepatan, ETA) dan log.
- Opsi partisi: skema GPT/MBR, sistem berkas FAT32/NTFS/exFAT, label volume.
- Persistent storage untuk Linux Live (lihat bagian di bawah).
- GUI GTK4/Libadwaita + CLI (`murup --iso ... --device ...`).
- Privilege minimal: UI berjalan sebagai user biasa; penulisan & partisi
  lewat `pkexec` (`bin/murup-privileged`), dengan policy Polkit di
  `data/org.murup.Murup.policy`.

## Persistent storage

Implementasi: `murup/persistence.py` (spesifikasi: `dok/TEKNIS` bagian 6).

- For ISO casper (Ubuntu): partisi ext4 berlabel `casper-rw` + partisi
  FAT32 `MURUP_BOOT` berisi grub2 (UEFI) + `grub.cfg` kustom dengan parameter
  `persistent persistent-path=/`.
- Untuk live-boot (Debian): partisi `persistence` + `persistence.conf`.
- Opsional partisi `home-rw` 4 GiB untuk memisahkan `/home`.
- Ukuran persistent minimal 1 GiB, divalidasi terhadap sisa ruang USB
  (`persistence.compute_layout` / `max_persist_bytes`).
- Windows ISO tidak mendukung persistent (switch dinonaktifkan di UI).

## Struktur proyek

```
bin/murup               launcher CLI/GUI
bin/murup-privileged    worker root (dipanggil pkexec)
murup/
  application.py        Adw.Application
  window.py             UI Adw.PreferencesPage
  cli.py                CLI (--info, --checksum, --devices, --iso/--device)
  device_manager.py     deteksi USB + validasi keamanan perangkat
  iso_inspector.py      inspeksi ISO + checksum
  persistence.py        persistent storage (layout, grub.cfg, eksekusi)
  writer.py             jembatan ke worker (pkexec), streaming event JSON
  privileged.py         worker root: unmount, raw write, persistence, verifikasi
data/                   .desktop, policy Polkit, ikon
tests/                  unit test (unittest)
meson.build             build/install
```

## Dependensi

```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 \
  parted dosfstools ntfs-3g p7zip-full gdisk e2fsprogs grub2-common \
  grub-efi-amd64-bin syslinux extlinux meson ninja-build
```

## Development

```bash
# CLI tanpa root
./bin/murup --devices
./bin/murup --iso ~/ubuntu.iso --info
./bin/murup --iso ~/ubuntu.iso --checksum sha256

# Unit test
/usr/bin/python3 -m unittest discover -s tests -v

# Build & install
meson setup build --prefix=/usr
meson compile -C build
sudo meson install -C build

# Paket .deb (tanpa root)
./tools/build_deb.sh        # hasil: dist/murup_<versi>_all.deb
sudo apt install ./dist/murup_0.1.0_all.deb
```

Rencana distribusi (PPA, GitHub Releases, Flatpak) ada di `dok/RILIS.md`.

## Status & batasan

- Tulis raw + persistent diuji lewat unit test (layout, config, parsing event,
  lock perangkat) dan uji nyata ke USB 8 GB/31 GB — keduanya terbukti
  flashdisk palsu/rusak (tulisan dibuang, kapasitas drop ke 0), sehingga uji
  boot end-to-end belum berhasil dan memerlukan USB asli.
- Setelah mkfs, setiap partisi diverifikasi magic bytes-nya; bila isi drive
  kembali nol, proses berhenti dengan pesan "USB kemungkinan palsu/rusak".
- Penulisan per perangkat dikunci (flock di /run) agar dua proses tidak menulis
  bersamaan; menutup jendela saat proses berjalan akan ditolak.
- Partisi ISO tidak pernah diubah/di-shrink; partisi baru dibuat di ruang bebas.
- Boot BIOS persistent memerlukan paket `syslinux`; bila tidak ada, hanya
  boot UEFI (grub2) yang dibuat.
- ISO Windows: deteksi + raw write saja; ekstraksi install.wim + suntik
  UEFI:NTFS (PRD 4B) belum diimplementasikan.
- Mode extract (persistent berbasis file) belum diimplementasikan; UI saat
  ini memakai skema partisi.
- Ejeksi USB memakai `udisksctl power-off`; tombol aktif setelah proses selesai.
