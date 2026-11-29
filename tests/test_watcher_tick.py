# -*- coding: utf-8 -*-
"""Watcher same-tick residual (Phase 2): mtime + size own-write tracking.

On filesystems with coarse timestamps our save and a user's save can share
one mtime tick, and mtime alone cannot tell them apart. `_mark_own_write`
records size too, and `_is_external_save` treats a same-tick size change as
external. A same-tick same-size save is still deferred to the next save.
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from services.excel_sync_service import ExcelSyncService


class TestOwnWriteTracking(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_watcher_tick_")
        self.svc = ExcelSyncService(base_dir=Path(self.temp_dir))

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_same_tick_same_size_is_own_write(self):
        self.svc._last_known_excel_mtime = 100.0
        self.svc._mark_own_write(100.0, 101.0, 5000)
        self.assertFalse(self.svc._external_change_pending)
        self.assertFalse(self.svc._is_external_save(101.0, 5000))

    def test_same_tick_size_change_is_external(self):
        self.svc._last_known_excel_mtime = 100.0
        self.svc._mark_own_write(100.0, 101.0, 5000)
        self.assertTrue(self.svc._is_external_save(101.0, 5100))

    def test_newer_mtime_is_external(self):
        self.svc._last_known_excel_mtime = 100.0
        self.svc._mark_own_write(100.0, 101.0, 5000)
        self.assertTrue(self.svc._is_external_save(102.0, 5000))

    def test_stale_mtime_is_not_external(self):
        self.svc._last_known_excel_mtime = 200.0
        self.assertFalse(self.svc._is_external_save(150.0, 9999))

    def test_external_save_between_read_and_write_flags_pending(self):
        self.svc._last_known_excel_mtime = 100.0
        # Someone saved (150.0) after our last watcher read (100.0).
        self.svc._mark_own_write(150.0, 151.0, 5000)
        self.assertTrue(self.svc._external_change_pending)


if __name__ == "__main__":
    unittest.main()
