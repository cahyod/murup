"""Jendela utama Murup - GTK4 + Libadwaita (Adw.PreferencesPage)."""
from __future__ import annotations

import os
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import APP_NAME, __version__, device_manager, iso_inspector, persistence, writer


def _fmt_speed(bps: float) -> str:
    return f"{device_manager.human_size(bps)}/s"


def _fmt_eta(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{sec:02d}"
    return f"{minutes:02d}:{sec:02d}"


class MurupWindow(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_title(APP_NAME)
        self.set_default_size(560, 700)

        self._devices: list[device_manager.UsbDevice] = []
        self._iso_info: iso_inspector.IsoInfo | None = None
        self._iso_path: str | None = None
        self._checksum_text: str | None = None
        self._busy = False
        self._flash_finished = False
        self._log_path = Path(
            os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")
        ) / "murup" / "murup.log"
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            self._log_path = Path("/tmp/murup.log")

        toolbar_view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=APP_NAME, subtitle=f"v{__version__}"))
        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Muat ulang daftar USB")
        refresh_btn.connect("clicked", lambda *_: self.refresh_usb_list())
        header.pack_start(refresh_btn)
        toolbar_view.add_top_bar(header)

        self.page = Adw.PreferencesPage()
        self._build_device_group()
        self._build_format_group()

        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        bottom.set_margin_top(12)
        bottom.set_margin_bottom(16)
        bottom.set_margin_start(24)
        bottom.set_margin_end(24)

        self.progress = Gtk.ProgressBar(show_text=True)
        bottom.append(self.progress)

        self.status_label = Gtk.Label(label="Siap", xalign=0, wrap=True)
        self.status_label.add_css_class("dim-label")
        bottom.append(self.status_label)

        self.log_view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        scroller = Gtk.ScrolledWindow(vexpand=True, min_content_height=110, has_frame=True)
        scroller.set_child(self.log_view)
        self.log_expander = Gtk.Expander(label="Lihat Log Proses")
        self.log_expander.set_child(scroller)
        bottom.append(self.log_expander)

        action_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.eject_button = Gtk.Button(
            label="Keluarkan USB",
            icon_name="media-eject-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Unmount dan matikan daya USB dengan aman (aktif setelah proses selesai)",
        )
        self.eject_button.connect("clicked", self.on_eject_clicked)
        action_row.append(self.eject_button)

        self.exit_button = Gtk.Button(
            label="Keluar",
            icon_name="window-close-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Tutup aplikasi (aktif setelah proses selesai)",
        )
        self.exit_button.connect("clicked", lambda *_: self.close())
        action_row.append(self.exit_button)

        self.start_button = Gtk.Button(label="Mulai", valign=Gtk.Align.CENTER)
        self.start_button.add_css_class("suggested-action")
        self.start_button.add_css_class("pill")
        self.start_button.set_hexpand(True)
        self.start_button.set_halign(Gtk.Align.END)
        self.start_button.connect("clicked", self.on_start_clicked)
        action_row.append(self.start_button)
        bottom.append(action_row)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self.page)
        content.append(bottom)
        toolbar_view.set_content(content)
        self.set_content(toolbar_view)

        self.refresh_usb_list()
        self._update_start_sensitivity()
        self.connect("close-request", self._on_close_request)

        GLib.timeout_add_seconds(2, self._poll_usb)

    def _on_close_request(self, *_args) -> bool:
        if self._busy:
            dialog = Adw.AlertDialog(
                heading="Proses Masih Berjalan",
                body="Penulisan ke USB belum selesai. Tunggu sampai proses selesai "
                     "sebelum menutup aplikasi agar perangkat tidak tertinggal dalam "
                     "kondisi setengah jadi.",
            )
            dialog.add_response("ok", "OK")
            dialog.present(self)
            return True
        return False

    # ---------- UI builder ----------
    def _build_device_group(self) -> None:
        group = Adw.PreferencesGroup(
            title="Perangkat &amp; Berkas",
            description="Hanya USB yang ditampilkan; disk internal disembunyikan",
        )

        self.usb_row = Adw.ComboRow(title="Perangkat USB")
        self.usb_row.connect("notify::selected", lambda *_: self._on_usb_selected())
        group.add(self.usb_row)

        self.iso_row = Adw.ActionRow(
            title="Berkas Citra (ISO/IMG)",
            subtitle="Belum ada berkas dipilih",
        )
        btn_browse = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER,
                                tooltip_text="Pilih berkas ISO/IMG")
        btn_browse.connect("clicked", self.on_select_iso)
        self.iso_row.add_suffix(btn_browse)
        self.iso_row.set_activatable_widget(btn_browse)
        group.add(self.iso_row)

        self.checksum_row = Adw.ActionRow(
            title="Validasi Checksum",
            subtitle="Belum dihitung",
        )
        btn_checksum = Gtk.Button(label="Hitung SHA256", valign=Gtk.Align.CENTER)
        btn_checksum.connect("clicked", self.on_checksum_clicked)
        self.checksum_row.add_suffix(btn_checksum)
        group.add(self.checksum_row)

        self.iso_kind_row = Adw.ActionRow(title="Jenis Citra", subtitle="-")
        group.add(self.iso_kind_row)

        self.page.add(group)

    def _build_format_group(self) -> None:
        group = Adw.PreferencesGroup(
            title="Opsi Format",
            description="Rekomendasi otomatis mengikuti jenis ISO",
        )

        self.scheme_row = Adw.ComboRow(title="Skema Partisi")
        self.scheme_row.set_model(Gtk.StringList.new(["GPT (UEFI)", "MBR (BIOS / UEFI-CSM)"]))
        self.scheme_row.set_selected(0)
        group.add(self.scheme_row)

        self.fs_row = Adw.ComboRow(title="Sistem Berkas")
        self.fs_row.set_model(Gtk.StringList.new(["FAT32 (default)", "NTFS", "exFAT"]))
        self.fs_row.set_selected(0)
        group.add(self.fs_row)

        self.label_row = Adw.EntryRow(title="Label Volume")
        self.label_row.set_text("MURUP")
        group.add(self.label_row)

        self.persist_switch = Adw.SwitchRow(
            title="Penyimpanan Persisten",
            subtitle="Simpan perubahan pada distro Linux Live (casper-rw)",
        )
        self.persist_switch.connect("notify::active", lambda *_: self._on_persist_toggled())
        group.add(self.persist_switch)

        self.persist_size_row = Adw.SpinRow.new_with_range(1, 1024, 1)
        self.persist_size_row.set_title("Ukuran Persistent (GiB)")
        self.persist_size_row.set_value(10)
        self.persist_size_row.set_visible(False)
        self.persist_size_row.connect("notify::value", lambda *_: self._refresh_persist_info())
        group.add(self.persist_size_row)

        self.persist_home_switch = Adw.SwitchRow(
            title="Pisahkan /home (home-rw)",
            subtitle="Partisi home terpisah 4 GiB",
        )
        self.persist_home_switch.set_visible(False)
        group.add(self.persist_home_switch)

        self.persist_info_row = Adw.ActionRow(title="Info Persistent", subtitle="-")
        self.persist_info_row.set_visible(False)
        group.add(self.persist_info_row)

        self.page.add(group)

    # ---------- devices ----------
    def refresh_usb_list(self) -> None:
        try:
            devices = device_manager.get_usb_drives()
        except Exception as exc:  # noqa: BLE001
            devices = []
            self._append_log(f"Gagal membaca daftar USB: {exc}")
        self._devices = devices
        labels = [d.label for d in devices] or ["Tidak ada USB terdeteksi"]
        self.usb_row.set_model(Gtk.StringList.new(labels))
        self.usb_row.set_selected(0)
        if not devices:
            self.usb_row.set_subtitle("Colokkan flashdisk USB")
        else:
            self.usb_row.set_subtitle(f"{len(devices)} perangkat terdeteksi")
        self._update_start_sensitivity()

    def _poll_usb(self) -> bool:
        if self._busy:
            return True
        try:
            current = [d.path for d in device_manager.get_usb_drives()]
        except Exception:  # noqa: BLE001
            return True
        if current != [d.path for d in self._devices]:
            self.refresh_usb_list()
        return True

    def _on_usb_selected(self) -> None:
        self._refresh_persist_info()
        self._update_start_sensitivity()

    def selected_device(self) -> device_manager.UsbDevice | None:
        idx = self.usb_row.get_selected()
        if 0 <= idx < len(self._devices):
            return self._devices[idx]
        return None

    # ---------- ISO ----------
    def on_select_iso(self, _button) -> None:
        dialog = Gtk.FileDialog(title="Pilih Berkas ISO atau IMG")
        filter_iso = Gtk.FileFilter()
        filter_iso.set_name("Citra ISO/IMG")
        filter_iso.add_pattern("*.iso")
        filter_iso.add_pattern("*.ISO")
        filter_iso.add_pattern("*.img")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filter_iso)
        dialog.set_filters(filters)
        dialog.set_default_filter(filter_iso)
        dialog.open(self, None, self._on_iso_selected)

    def _on_iso_selected(self, dialog, result) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return
        if gfile is None:
            return
        path = gfile.get_path()
        if not path:
            return
        self._iso_path = path
        self._checksum_text = None
        self.checksum_row.set_subtitle("Belum dihitung")
        self.iso_row.set_subtitle(path)
        self._inspect_iso(path)

    def _inspect_iso(self, path: str) -> None:
        try:
            info = iso_inspector.inspect_iso(path)
        except Exception as exc:  # noqa: BLE001
            self._iso_info = None
            self.iso_kind_row.set_subtitle(f"Gagal membaca ISO: {exc}")
            self._append_log(f"Inspeksi ISO gagal: {exc}")
            self._update_start_sensitivity()
            return
        self._iso_info = info
        self.iso_kind_row.set_subtitle(
            f"{info.kind_label} ({device_manager.human_size(info.size_bytes)})"
        )
        self._refresh_persist_info()
        self._update_start_sensitivity()

    def on_checksum_clicked(self, _button) -> None:
        iso_path = self._iso_path
        if not iso_path:
            return
        self.checksum_row.set_subtitle("Menghitung SHA256...")

        def work():
            try:
                digest = iso_inspector.compute_checksum(iso_path, "sha256")
                GLib.idle_add(self._set_checksum_result, digest, None)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._set_checksum_result, None, str(exc))

        threading.Thread(target=work, daemon=True).start()

    def _set_checksum_result(self, digest: str | None, error: str | None) -> bool:
        if error:
            self.checksum_row.set_subtitle(f"Gagal: {error}")
        else:
            self._checksum_text = digest
            self.checksum_row.set_subtitle(f"SHA256: {digest}")
            self._append_log(f"SHA256: {digest}")
        return False

    # ---------- persistent ----------
    def _on_persist_toggled(self) -> None:
        active = self.persist_switch.get_active()
        self.persist_size_row.set_visible(active)
        self.persist_home_switch.set_visible(active)
        self.persist_info_row.set_visible(active)
        self._refresh_persist_info()

    def _refresh_persist_info(self) -> None:
        device = self.selected_device()
        info = self._iso_info
        if not device or not info:
            self.persist_info_row.set_subtitle("Pilih USB dan ISO terlebih dahulu")
            return
        if not info.supports_persistence:
            self.persist_info_row.set_subtitle(
                f"Tidak didukung untuk ISO ini ({info.kind_label})"
            )
            return
        max_bytes = persistence.max_persist_bytes(
            info.persistent_kind or "casper",
            info.size_bytes,
            device.size_bytes,
            self.persist_home_switch.get_active(),
        )
        if max_bytes <= 0:
            self.persist_info_row.set_subtitle(
                "Ruang tidak cukup untuk persistent (minimal 1 GiB)"
            )
            return
        requested = persistence.size_to_bytes(self.persist_size_row.get_value())
        if device.size_bytes > 0:
            label = self._persist_label()
            self.persist_info_row.set_subtitle(
                f"Sisa ruang maks {device_manager.human_size(max_bytes)}; "
                f"dipakai {device_manager.human_size(min(requested, max_bytes))} ({label})"
            )
            if requested > max_bytes:
                self.persist_size_row.set_value(max(1, int(max_bytes / persistence.GIB)))

    def _persist_label(self) -> str:
        if self._iso_info and self._iso_info.persistent_kind:
            return persistence.LABELS.get(self._iso_info.persistent_kind, "casper-rw")
        return "casper-rw"

    # ---------- start ----------
    def _update_start_sensitivity(self) -> None:
        device = self.selected_device()
        info = self._iso_info
        can_start = bool(
            device and self._iso_path and info and info.kind != "unknown" and not self._busy
        )
        self.start_button.set_sensitive(can_start)

        # Tombol Keluarkan/Keluar baru aktif setelah proses penulisan selesai
        finished = self._flash_finished and not self._busy
        self.eject_button.set_sensitive(bool(finished and device is not None))
        self.exit_button.set_sensitive(not self._busy)

        usable_persist = bool(info and info.supports_persistence and device and not self._busy)
        self.persist_switch.set_sensitive(usable_persist)
        if not usable_persist and self.persist_switch.get_active():
            self.persist_switch.set_active(False)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_start_sensitivity()

    def on_eject_clicked(self, _button) -> None:
        device = self.selected_device()
        if not device or self._busy:
            return
        self.eject_button.set_sensitive(False)
        self.status_label.set_label(f"Mengeluarkan {device.path}...")
        self._append_log(f"Unmount & power-off {device.path}")

        def work():
            ok, message = device_manager.eject_device(device.path, log=self._log_from_thread)
            GLib.idle_add(self._on_eject_done, ok, message)

        threading.Thread(target=work, daemon=True).start()

    def _log_from_thread(self, message: str) -> None:
        GLib.idle_add(self._append_log, message)

    def _on_eject_done(self, ok: bool, message: str) -> bool:
        self._append_log(message)
        if ok:
            self.status_label.set_label("USB sudah dikeluarkan dengan aman")
            self._flash_finished = False
            self.refresh_usb_list()
        else:
            self.status_label.set_label(f"Gagal mengeluarkan USB: {message}")
            self._show_error(message)
        self._update_start_sensitivity()
        return False

    def on_start_clicked(self, _button) -> None:
        device = self.selected_device()
        if not device or not self._iso_path:
            return
        persist_gib = (
            float(self.persist_size_row.get_value())
            if self.persist_switch.get_active() and self.persist_switch.get_sensitive()
            else 0.0
        )
        separate_home = self.persist_home_switch.get_active()
        body = (
            f"Seluruh data pada {device.label} akan DIHAPUS permanen.\n\n"
            f"ISO   : {self._iso_path}\n"
            f"Target: {device.path}"
        )
        if persist_gib:
            body += f"\nPersistent: {persist_gib:g} GiB ({self._persist_label()})"
            if separate_home:
                body += " + home-rw 4 GiB"
        dialog = Adw.AlertDialog(
            heading="Konfirmasi Penulisan",
            body=body,
        )
        dialog.add_response("cancel", "Batal")
        dialog.add_response("start", "Hapus & Mulai")
        dialog.set_response_appearance("start", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_confirm_response, persist_gib, separate_home)
        dialog.present(self)

    def _on_confirm_response(self, _dialog, response: str, persist_gib: float,
                             separate_home: bool) -> None:
        if response != "start":
            return
        device = self.selected_device()
        if not device or not self._iso_path:
            return
        self._start_flash(device.path, self._iso_path, persist_gib, separate_home)

    def _start_flash(self, device: str, iso: str, persist_gib: float,
                     separate_home: bool) -> None:
        self._flash_finished = False
        self._set_busy(True)
        self.progress.set_fraction(0.0)
        self.progress.set_text("0%")
        self.status_label.set_label("Menunggu autentikasi Polkit...")
        self._append_log("=== Memulai penulisan ===")
        self._append_log(f"Target: {device} | ISO: {iso}")

        def on_event(event: dict) -> None:
            GLib.idle_add(self._handle_event, event)

        def work():
            try:
                writer.launch_flash(iso, device, persist_gib, separate_home, on_event)
            except writer.FlashError as exc:
                GLib.idle_add(self._handle_event, {"event": "error", "message": str(exc)})
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._handle_event,
                              {"event": "error", "message": f"Kesalahan tak terduga: {exc}"})

        threading.Thread(target=work, daemon=True).start()

    def _handle_event(self, event: dict) -> bool:
        kind = event.get("event")
        if kind == "progress":
            fraction = float(event.get("percent", 0.0)) / 100.0
            self.progress.set_fraction(min(max(fraction, 0.0), 1.0))
            self.progress.set_text(f"{event.get('percent', 0):.0f}%")
            self.status_label.set_label(
                f"Menulis blok data... {_fmt_speed(event.get('speed_bps', 0))} "
                f"(Sisa waktu: {_fmt_eta(event.get('eta_s', 0))})"
            )
        elif kind == "stage":
            texts = {
                "unmount": "Melepas partisi yang terpasang...",
                "write": "Menulis citra ISO ke USB...",
                "persistence": "Menyiapkan penyimpanan persisten...",
                "verify": "Verifikasi hasil...",
            }
            stage = event.get("stage", "")
            self.status_label.set_label(texts.get(stage, stage))
            self._append_log(f"[stage] {stage}")
        elif kind == "log":
            self._append_log(event.get("message", ""))
        elif kind == "result":
            self._flash_finished = True
            self._set_busy(False)
            self.progress.set_fraction(1.0)
            self.progress.set_text("100%")
            self._show_success(event)
        elif kind == "error":
            self._flash_finished = True
            self._set_busy(False)
            message = event.get("message", "Terjadi kesalahan")
            self.status_label.set_label(f"Gagal: {message}")
            self._append_log(f"ERROR: {message}")
            self._show_error(message)
        return False

    def _show_success(self, result: dict) -> None:
        self.status_label.set_label("Selesai: USB bootable siap digunakan")
        lines = [f"Perangkat : {result.get('device')}",
                 f"ISO       : {result.get('iso')}",
                 f"Ditulis   : {device_manager.human_size(result.get('bytes_written', 0))}"]
        pres = result.get("persistence")
        if pres:
            lines.append(
                f"Persistent: {pres.get('persistent_label')} "
                f"({'EFI ok' if pres.get('efi_boot') else 'EFI gagal'}, "
                f"{'BIOS ok' if pres.get('bios_boot') else 'BIOS tidak tersedia'})"
            )
        self._append_log("Partisi akhir:")
        for part in result.get("verified_labels", []):
            self._append_log(
                f"  {part.get('name')}  {part.get('fstype') or '-'}  "
                f"{part.get('label') or '-'}  {part.get('size') or ''}"
            )
        dialog = Adw.AlertDialog(heading="USB Bootable Siap", body="\n".join(lines))
        dialog.add_response("ok", "OK")
        dialog.present(self)

    def _show_error(self, message: str) -> None:
        dialog = Adw.AlertDialog(heading="Penulisan Gagal", body=message)
        dialog.add_response("ok", "Tutup")
        dialog.present(self)

    def _append_log(self, message: str) -> None:
        buffer = self.log_view.get_buffer()
        now = GLib.DateTime.new_now_local().format("%H:%M:%S")
        line = f"[{now}] {message}"
        buffer.insert(buffer.get_end_iter(), f"{line}\n")
        try:
            with open(self._log_path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass
