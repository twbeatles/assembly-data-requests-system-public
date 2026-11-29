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
import os
import uuid
from pathlib import Path
from typing import Iterator


@contextlib.contextmanager
def file_lock(path: Path) -> Iterator[bool]:
    """Hold an exclusive OS lock for `path` (separate `.lock` sidecar).

    The sidecar survives `os.replace` atomic swaps, which is exactly why the
    data file itself cannot be locked by path. Yields True when locked, False
    on best-effort fallback.
    """
    lock_path = Path(str(path) + ".lock")
    fh = None
    try:
        fh = open(lock_path, "a+b")
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"\x00")
            fh.flush()
        fh.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield True
    except OSError as e:
        print(f"[파일 잠금 경고] 파일 잠금을 건너뜁니다 ({lock_path}): {e}")
        yield False
    finally:
        if fh is not None:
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
