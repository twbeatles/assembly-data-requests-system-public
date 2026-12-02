# -*- coding: utf-8 -*-
"""Cross-process exclusive file lock + unique temp names (stdlib only).

`threading` locks stop at the process boundary: the 02 web server and the 00
pipeline processes share `.excel_pending_queue.json`, the quarantine file, and
`config.json`. Every read-modify-write of those files must hold `file_lock`
(leaf-level: take it innermost, after all thread locks; never take a thread
lock while holding it). Best-effort: if the lock file cannot be created, the
context yields unlocked so existing flows never break. (ISSUE-001)
"""

import contextlib
import errno
import os
import time
import uuid
from pathlib import Path
from typing import Iterator


def _lock_windows(fd: int, timeout: float = 10.0) -> None:
    """Acquire byte-0 exclusive lock on Windows using fast non-blocking retries.

    `msvcrt.LK_LOCK` sleeps a full 1s on every contention; polling with
    `LK_NBLCK` keeps the same 10s ceiling without stalling short JSON writes.
    """
    import msvcrt

    deadline = time.monotonic() + timeout
    delay = 0.005
    while True:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EDEADLK, errno.EAGAIN):
                raise
            if time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 1.5, 0.05)


def _open_lock_file(lock_path: Path, timeout: float = 10.0):
    """Open lock sidecar, retrying transient Windows AV/handle teardown PermissionError."""
    deadline = time.monotonic() + timeout
    delay = 0.005
    while True:
        try:
            return open(lock_path, "a+b")
        except PermissionError:
            if os.name != "nt" or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 1.5, 0.05)


def replace_atomic(src: Path, dst: Path, retries: int = 8) -> None:
    """Atomically replace `dst` with `src`, retrying transient Windows WinError 5."""
    delay = 0.01
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt >= retries - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 1.5, 0.1)


@contextlib.contextmanager
def file_lock(path: Path) -> Iterator[bool]:
    """Hold an exclusive OS lock for `path` (separate `.lock` sidecar).

    The sidecar survives `os.replace` atomic swaps, which is exactly why the
    data file itself cannot be locked by path. Yields True when locked, False
    on best-effort fallback. Callers MUST check the value: proceeding
    unlocked re-opens the cross-process read-modify-write race.
    """
    lock_path = Path(str(path) + ".lock")
    fh = None
    locked = False
    try:
        fh = _open_lock_file(lock_path)
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"\x00")
            fh.flush()
        fh.seek(0)
        if os.name == "nt":
            _lock_windows(fh.fileno())
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        locked = True
        yield True
    except OSError as e:
        print(f"[파일 잠금 경고] 파일 잠금을 건너뜁니다 ({lock_path}): {e}")
        yield False
    finally:
        if fh is not None:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt

                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            fh.close()


def unique_tmp_path(path: Path) -> Path:
    """Per-save temp file name. A fixed `.tmp` name collides when two
    processes save at once (WinError 32/5) and one side's write is lost."""
    return path.with_name(
        "%s.%d.%s.json.tmp" % (path.stem, os.getpid(), uuid.uuid4().hex)
    )
