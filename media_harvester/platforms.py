"""Platform adapters for synced folders and single-writer scans."""

import os
import sys
from contextlib import contextmanager
from pathlib import Path

REMOTE_FLAGS = 0x1000 | 0x40000 | 0x400000


def icloud_folder():
    home = Path.home()
    pictures = [home / "Pictures"]
    if os.environ.get("WSL_DISTRO_NAME"):
        from . import wsl

        pictures.insert(0, wsl.pictures())
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                pictures.insert(0, Path(os.path.expandvars(winreg.QueryValueEx(key, "My Pictures")[0])))
        except OSError:
            pass
    for base in pictures:
        folder = base / "iCloud Photos"
        for sub in ("Photos", "Downloads", ""):
            if (folder / sub).is_dir():
                return folder / sub
    raise ValueError(
        "Cannot find iCloud Photos under Pictures. Use scan with the folder path from File Explorer."
    )


def placeholder(st):
    # Windows OFFLINE, RECALL_ON_OPEN and RECALL_ON_DATA_ACCESS, then Darwin SF_DATALESS.
    return bool(
        getattr(st, "st_file_attributes", 0) & REMOTE_FLAGS
        or sys.platform == "darwin"
        and getattr(st, "st_flags", 0) & 0x40000000
    )


@contextmanager
def scan_lock(db_path):
    with Path(str(db_path) + ".lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError(f"Cannot lock catalog, another scan may be running: {exc}") from exc
        yield


def scan_locked(db_path):
    """Probe the scanner's advisory lock without creating or changing the file."""
    try:
        with Path(str(db_path) + ".lock").open("rb") as lock:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBRLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except (BlockingIOError, PermissionError):
        return True
    return False
