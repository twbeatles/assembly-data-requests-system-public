# -*- coding: utf-8 -*-
"""
ISSUE-001 regression: cross-process read-modify-write safety of the pending queue.

Two service instances share only `.excel_pending_queue.json` (simulating the
02 web server and 00 pipeline processes). Concurrent enqueues must not
silently drop each other's operations.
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

from services.excel_sync_service import ExcelSyncService


class TestPendingQueueConcurrency(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_pending_race_")
        self.base_dir = Path(self.temp_dir)
        # Separate in-memory states, one shared queue file: two processes.
        self.svc_a = ExcelSyncService(base_dir=self.base_dir)
        self.svc_b = ExcelSyncService(base_dir=self.base_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _queued_ledger_ids(self):
        data = json.loads(
            (self.base_dir / ".excel_pending_queue.json").read_text(encoding="utf-8")
        )
        self.assertIsInstance(data, list)
        return {op["item"]["ledger_id"] for op in data}

    def test_concurrent_enqueue_loses_nothing(self):
        rounds = 40
        barrier = threading.Barrier(2)
        errors = []

        def worker(svc, tag):
            try:
                for i in range(rounds):
                    barrier.wait(timeout=60)
                    item = {
                        "ledger_id": "REQ-2026-%s-%03d" % (tag, i),
                        "title": "경합 %s-%d" % (tag, i),
                    }
                    self.assertTrue(svc._enqueue_pending(item, "insert"))
            except Exception as e:  # noqa: BLE001 - collected and asserted below
                errors.append(e)

        threads = [
            threading.Thread(target=worker, args=(self.svc_a, "A")),
            threading.Thread(target=worker, args=(self.svc_b, "B")),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(180)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors, [])
        expected = {
            "REQ-2026-%s-%03d" % (tag, i) for tag in ("A", "B") for i in range(rounds)
        }
        self.assertEqual(self._queued_ledger_ids(), expected)

    def test_lock_failure_is_reported_not_silent(self):
        """파일 잠금을 잡지 못하면 언락 진행 대신 실패로 돌려준다.
        조용히 옛날 동작으로 복귀하면 크로스 프로세스 경합이 다시 열린다."""
        import contextlib
        from unittest import mock

        @contextlib.contextmanager
        def _unlocked(_path):
            yield False

        with mock.patch("services.excel_sync.pending.file_lock", side_effect=_unlocked):
            item = {"ledger_id": "REQ-2026-001", "title": "잠금 실패"}
            self.assertFalse(self.svc_a._enqueue_pending(item, "insert"))
            self.assertFalse((self.base_dir / ".excel_pending_queue.json").exists())

    def test_locked_excel_enqueue_does_not_deadlock(self):
        """sync_item_to_excel의 잠금 경로가 _enqueue_pending과 같은 락을
        중첩해서 잡으면 영원히 멈춘다. 스레드 + join 타임아웃으로 검증한다."""
        from unittest import mock

        svc = ExcelSyncService(base_dir=self.base_dir)
        excel = self.base_dir / "locked.xlsx"
        excel.write_bytes(b"x")
        outcome = {}

        def run():
            with (
                mock.patch.object(svc, "find_master_excel", return_value=excel),
                mock.patch.object(svc, "is_file_locked", return_value=True),
            ):
                outcome["res"] = svc.sync_item_to_excel(
                    {"ledger_id": "REQ-2026-001", "title": "잠금"}, "insert"
                )

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(60)
        self.assertFalse(worker.is_alive(), "sync_item_to_excel이 데드락에 빠졌다")
        self.assertFalse(outcome["res"]["excel_synced"])
        self.assertTrue(outcome["res"]["pending"])

    def test_queue_file_lock_serializes_writers(self):
        from file_lock import file_lock

        target = self.base_dir / "counter.json"
        target.write_text("0", encoding="utf-8")

        def bump():
            for _ in range(50):
                with file_lock(target):
                    n = int(target.read_text(encoding="utf-8"))
                    target.write_text(str(n + 1), encoding="utf-8")

        threads = [threading.Thread(target=bump) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(int(target.read_text(encoding="utf-8")), 200)


if __name__ == "__main__":
    unittest.main()
