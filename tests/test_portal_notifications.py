# -*- coding: utf-8 -*-
"""Gap 3: 외부 통지 outbox + 발송 기반.

안내(notice)가 생기면 같은 트랜잭션에서 outbox에 적재하고, 별도 실행이
외부 채널로 발송한다. 수신자는 발송 시점에 다시 계산해 잠긴 계정·회수된
권한을 제외한다.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from scripts.collection_portal import notifications, store

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"


class NotificationCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_notify_")
        self.db = Path(self.temp_dir) / "portal.db"
        store.initialize(self.db)
        with store.connect(self.db, write=True) as conn:
            conn.execute("INSERT INTO scopes VALUES ('team1', '취합1팀', 'team')")
            conn.execute("INSERT INTO scopes VALUES ('deptA', 'A부서', 'department')")
            conn.execute(
                "INSERT INTO accounts(login, password, enabled) VALUES ('uA', 'x', 1)"
            )
            conn.execute(
                "INSERT INTO accounts(login, password, enabled) VALUES ('lead', 'x', 1)"
            )
            conn.execute("INSERT INTO grants VALUES ('uA', 'deptA', 'department')")
            conn.execute("INSERT INTO grants VALUES ('lead', 'team1', 'lead')")
            conn.execute(
                "INSERT INTO requests(team, title, requester, instructions, due, status) "
                "VALUES ('team1', '요구', '의원', '내역', '2026-09-03', 'collecting')"
            )
            self.rid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO assignments(request_id, department, due, status) "
                "VALUES (?, 'deptA', '2026-09-01', 'open')",
                (self.rid,),
            )
            self.aid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            store.event(
                conn,
                "uA",
                "부서 제출",
                self.rid,
                self.aid,
                notify="assignment",
                message="제출했습니다",
            )

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _outbox(self):
        with store.connect(self.db) as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM notification_outbox")]

    def test_notice_queues_outbox_in_same_transaction(self):
        rows = self._outbox()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "queued")
        self.assertEqual(rows[0]["path"], "/assignments/%s" % self.aid)

    def test_dispatch_log_backend_sends_to_current_grants(self):
        stats = notifications.dispatch_pending(self.db, backend="log")
        self.assertEqual(stats, {"sent": 1, "skipped": 0, "failed": 0, "dead": 0})
        lines = (
            Path(str(self.db) + ".notifications.log")
            .read_text(encoding="utf-8")
            .strip()
            .splitlines()
        )
        self.assertEqual(len(lines), 1)
        payload = json.loads(lines[0])
        self.assertEqual(payload["path"], "/assignments/%s" % self.aid)
        self.assertIn("uA", payload["recipients"])
        with store.connect(self.db) as conn:
            status = conn.execute("SELECT status FROM notification_outbox").fetchone()[
                0
            ]
            audit = conn.execute(
                "SELECT COUNT(*) FROM events WHERE actor='외부 통지'"
            ).fetchone()[0]
        self.assertEqual(status, "sent")
        self.assertGreaterEqual(audit, 1)

    def test_locked_account_is_skipped_not_sent(self):
        with store.connect(self.db, write=True) as conn:
            conn.execute("UPDATE accounts SET enabled=0 WHERE login='uA'")
        stats = notifications.dispatch_pending(self.db, backend="log")
        self.assertEqual(stats["skipped"], 1)
        with store.connect(self.db) as conn:
            status = conn.execute("SELECT status FROM notification_outbox").fetchone()[
                0
            ]
        self.assertEqual(status, "skipped")

    def test_webhook_failure_retries_then_dies(self):
        if "COLLECTION_NOTIFY_WEBHOOK" in os.environ:
            self.skipTest("webhook URL이 설정된 환경에서는 생략")
        for _ in range(5):
            notifications.dispatch_pending(self.db, backend="webhook")
        with store.connect(self.db) as conn:
            row = conn.execute(
                "SELECT status, attempts FROM notification_outbox"
            ).fetchone()
        self.assertEqual(row["status"], "dead")
        self.assertEqual(row["attempts"], 5)

    def test_notify_dispatch_cli_runs(self):
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "collection_portal",
                "--db",
                str(self.db),
                "notify-dispatch",
                "--backend",
                "log",
            ],
            capture_output=True,
            text=True,
            cwd=str(SCRIPTS_DIR),
            timeout=120,
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("성공", proc.stdout)
        with store.connect(self.db) as conn:
            status = conn.execute("SELECT status FROM notification_outbox").fetchone()[
                0
            ]
        self.assertEqual(status, "sent")

    def test_webhook_success_posts_payload(self):
        received = []

        class Hook(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                received.append(json.loads(self.rfile.read(length).decode("utf-8")))
                body = b"{}"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Hook)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        # 종료 순서: shutdown → join → close. close를 먼저 호출하면 select 중인
        # 스레드가 OSError로 죽고 다음 테스트가 오염된다.
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 10)
        self.addCleanup(server.shutdown)
        os.environ["COLLECTION_NOTIFY_WEBHOOK"] = (
            "http://127.0.0.1:%d/hook" % server.server_port
        )
        self.addCleanup(os.environ.pop, "COLLECTION_NOTIFY_WEBHOOK")
        stats = notifications.dispatch_pending(self.db, backend="webhook")
        self.assertEqual(stats["sent"], 1)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["path"], "/assignments/%s" % self.aid)
        self.assertIn("uA", received[0]["recipients"])


if __name__ == "__main__":
    unittest.main()
