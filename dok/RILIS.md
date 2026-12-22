Rencana Distribusi Murup (agar banyak orang bisa memakai)

1. Paket .deb (sudah tersedia)
   - Bangun: ./tools/build_deb.sh  -> dist/murup_<versi>_all.deb
   - Pasang: sudo apt install ./murup_0.1.0_all.deb
     (atau klik dua kali di Ubuntu 24.04 -> App Center)
   - Isi paket: /usr/bin/murup, /usr/libexec/murup-privileged,
     modul Python di /usr/lib/python3/dist-packages/murup, .desktop,
     ikon, policy Polkit, dokumentasi.

2. GitHub Releases + checksum (langkah berikutnya, tanpa server)
   - Tag rilis: git tag -s v0.1.0 && git push --tags
   - Lampirkan .deb + SHA256SUMS + catatan rilis.
   - Halaman unduh sederhana (GitHub Pages) berisi tombol:
     "Unduh untuk Ubuntu 24.04" -> murup_0.1.0_all.deb
   - Verifikasi: sha256sum -c SHA256SUMS

3. PPA Launchpad (auto-update lewat apt, khusus Ubuntu)
   Persyaratan: akun Launchpad + GPG key dengan email wecare@cahyo.web.id.
   - Buat kunci: gpg --full-generate-key   (email: wecare@cahyo.web.id)
   - Daftarkan kunci ke Launchpad: gpg --send-keys <KEYID>, lalu impor di
     https://launchpad.net/~<user>/+editpgpkeys
   - Siapkan paket source: debian/ sudah ada; tambahkan
     debian/source/format ("3.0 (native)" untuk versi sederhana).
   - Build source: dpkg-buildpackage -S -sa -k<KEYID>
   - Unggah: dput ppa:<user>/murup ../murup_0.1.0_source.changes
   - Pengguna: sudo add-apt-repository ppa:<user>/murup
               sudo apt update && sudo apt install murup
   - Pembaruan otomatis lewat pembaruan sistem.
   - Tanda tangani juga rilis GitHub: gpg --detach-sign SHA256SUMS

4. Flatpak / Flathub (untuk semua distro Linux)
   - Manifest org.murup.Murup.yml (runtime org.gnome.Platform 47).
   - Butuh akses perangkat: finish-args --device=all (atau
     --device=usb + filesystem akses /run/udev) dan --talk-name
     org.freedesktop.UDisks2, serta permission untuk pkexec.
   - Perintah: flatpak-builder --repo=repo build org.murup.Murup.yml
               flatpak install --user repo org.murup.Murup
   - Kirim ke Flathub via PR setelah lolos flatpak-builder-lint.
   - Catatan: karena butuh akses blok perangkat mentah, Flatpak/Snap
     lebih rumit daripada .deb; prioritaskan .deb dulu.

5. Snap (Ubuntu App Center)
   - snapcraft.yaml dengan konfinement classic (karena akses disk mentah)
     atau interface block-devices + udisks2.
   - snapcraft upload --release=stable murup_0.1.0_amd64.snap

6. UX agar "sederhana" untuk pengguna awam
   - Wizard 3 langkah: pilih ISO -> pilih USB -> Mulai (konfirmasi).
   - Deteksi jenis ISO otomatis (Linux/Windows) + rekomendasi skema/FS.
   - Tombol "Cek Kesehatan USB" (integrasi f3probe) sebelum menulis.
   - Verifikasi tulis + pesan error bahasa manusia ("USB palsu/rusak").
   - Tombol Keluarkan USB dan notifikasi selesai.
   - Lokalisasi Bahasa Indonesia + Inggris (gettext).
   - Unduh ISO resmi dari dalam aplikasi (tahap lanjutan).
   - Tanpa terminal, tanpa konfigurasi; prompt Polkit hanya saat menulis.

7. Kepercayaan & kualitas
   - Open source (GPL-3.0-or-later), tanpa telemetri.
   - Tanda tangan paket/rilis (GPG) dan checksum.
   - Uji di minimal 3 mesin + 3 flashdisk asli (UEFI & BIOS) sebelum rilis.
   - CI: unit test (unittest) + build .deb di GitHub Actions.

8. Urutan kerja yang disarankan
   a. Rilis .deb + GitHub Releases (bisa dilakukan sekarang).
   b. Tambah fitur "Cek Kesehatan USB" dan lokalisasi.
   c. PPA untuk auto-update.
   d. Flatpak/Flathub setelah stabil.
