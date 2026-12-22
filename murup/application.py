"""Aplikasi GTK4/Libadwaita Murup."""
from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, __version__  # noqa: E402
from .window import MurupWindow  # noqa: E402


class MurupApplication(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self.window: MurupWindow | None = None

    def do_activate(self):  # noqa: N802
        if self.window is None:
            self.window = MurupWindow(application=self)
        self.window.present()


def run_gui(argv: list[str] | None = None) -> int:
    app = MurupApplication()
    return app.run(argv if argv is not None else sys.argv)


if __name__ == "__main__":
    sys.exit(run_gui())
