"""Jembatan sisi-pengguna ke worker ber-privilese (pkexec)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

WORKER_SCRIPT = Path(__file__).resolve().parent.parent / "bin" / "murup-privileged"


class FlashError(RuntimeError):
    pass


def worker_argv() -> list[str]:
    """Perintah dasar worker: pkexec bila bukan root, langsung bila root."""
    python = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
    script = str(WORKER_SCRIPT)
    if not WORKER_SCRIPT.exists():
        # Fallback bila terpasang lewat paket: pakai modul langsung
        return [python, "-m", "murup.privileged"]
    if os.geteuid() == 0 or os.environ.get("MURUP_DIRECT") == "1":
        return [python, script]
    return ["pkexec", python, script]


def build_flash_argv(
    iso: str,
    device: str,
    persist_gib: float = 0.0,
    separate_home: bool = False,
) -> list[str]:
    argv = worker_argv() + [
        "flash",
        "--iso", str(iso),
        "--device", device,
        "--persist-gib", str(persist_gib),
    ]
    if separate_home:
        argv.append("--separate-home")
    return argv


def stream_worker(argv: list[str], on_event: Callable[[dict], None]) -> dict:
    """Jalankan worker dan teruskan setiap event JSON ke callback.

    Mengembalikan event 'result'. Melempar FlashError bila worker gagal.
    """
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
    except FileNotFoundError as exc:
        raise FlashError(f"Perintah tidak ditemukan: {exc}") from exc

    result: dict | None = None
    error_message: str | None = None
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            on_event({"event": "log", "message": line})
            continue
        if event.get("event") == "result":
            result = event
        elif event.get("event") == "error":
            error_message = event.get("message", "kesalahan tidak diketahui")
        on_event(event)

    stderr = proc.stderr.read() if proc.stderr else ""
    if proc.stderr:
        proc.stderr.close()
    if proc.stdout:
        proc.stdout.close()
    code = proc.wait()
    for line in (stderr or "").splitlines():
        if line.strip():
            on_event({"event": "log", "message": line.strip()})
    if code != 0:
        detail = error_message or (stderr.strip() or f"worker berhenti dengan kode {code}")
        if code == 126 or code == 127:
            detail = f"Autentikasi/eksekusi worker ditolak: {detail}"
        raise FlashError(detail)
    if result is None:
        raise FlashError("Worker selesai tanpa hasil")
    return result


def launch_flash(
    iso: str,
    device: str,
    persist_gib: float = 0.0,
    separate_home: bool = False,
    on_event: Callable[[dict], None] | None = None,
) -> dict:
    argv = build_flash_argv(iso, device, persist_gib, separate_home)
    return stream_worker(argv, on_event or (lambda _e: None))


def has_pkexec() -> bool:
    return shutil.which("pkexec") is not None
