# -*- coding: utf-8 -*-
"""Phase 2: save_config is safe under concurrent writers (ISSUE-001 sharing).

Two writers saving different keys at once must not lose each other's keys.
Uses a real temp dir; never touches the production config.
"""

import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import system_config


class TestSaveConfigConcurrency(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_config_save_")
        self.base_dir = Path(self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _read(self):
        return json.loads(
            (self.base_dir / "config.json").read_text(encoding="utf-8")
        )

    def test_concurrent_different_keys_both_survive(self):
        barrier = threading.Barrier(2)
        errors = []

        def worker(key, value):
            try:
                for _ in range(20):
                    barrier.wait(timeout=60)
                    self.assertTrue(
                        system_config.save_config({key: value}, self.base_dir)
                    )
            except Exception as e:  # noqa: BLE001 - collected and asserted below
                errors.append(e)

        threads = [
            threading.Thread(target=worker, args=("key_alpha", "A")),
            threading.Thread(target=worker, args=("key_beta", "B")),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors, [])
        cfg = self._read()
        self.assertEqual(cfg.get("key_alpha"), "A")
        self.assertEqual(cfg.get("key_beta"), "B")

    def test_unreadable_config_is_not_overwritten(self):
        cfg_path = self.base_dir / "config.json"
        cfg_path.write_text("{ broken", encoding="utf-8")
        self.assertFalse(system_config.save_config({"k": "v"}, self.base_dir))
        self.assertEqual(cfg_path.read_text(encoding="utf-8"), "{ broken")


if __name__ == "__main__":
    unittest.main()
