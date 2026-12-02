# -*- coding: utf-8 -*-
"""Gap 1: 02번 대장·엑셀 자동 연계.

대외 제출 확인(`sent`) 시 포털 확정 내용이 02번 대장에 자동 반영된다.
재시도 중복(멱등 키), 수기 변경 보호(스냅샷 비교), 엑셀 반영 상태 기록을
실제 포털 DB + 실제 대장 DB + 실제 마스터 엑셀로 검증한다.
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import openpyxl

from scripts.collection_portal import ledger_link, store

HEADERS = [
    "연번",
    "소속",
    "의원",
    "보좌관",
    "요구자료",
    "세부내역",
    "요구일",
    "마감일",
    "제출일",
    "부서",
    "제출",
    "비고",
    "요청형태",
    "대장ID",
]


class PortalLedgerLinkCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_portal_link_")
        self.tmp = Path(self.temp_dir)
        self.portal_db = self.tmp / "portal.db"
        store.initialize(self.portal_db)
        self.main_dir = self.tmp / "main"
        self.main_dir.mkdir()
        (self.main_dir / "config.json").write_text(
            json.dumps({"ledger_patterns": ["test_master*.xlsx"]}), encoding="utf-8"
        )
        self.main_db = self.main_dir / "data_requests.db"
        excel = self.main_dir / "test_master.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "2026"
        ws.append(HEADERS)
        wb.save(str(excel))
        wb.close()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _portal(self, write=False):
        return store.connect(self.portal_db, write=write)

    def _seed_sent_request(self, **over):
        with self._portal(write=True) as conn:
            conn.execute("INSERT INTO scopes VALUES ('team1', '취합1팀', 'team')")
            conn.execute(
                "INSERT INTO requests(team, title, requester, instructions, due, status) "
                "VALUES ('team1', '의원 요구자료', '김의원', '내역 확인', '2026-09-03', 'sent')"
            )
            rid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO finals(request_id, revision, body, exception, actor, created, "
                "sent_on, sent_by, ledger_state) VALUES (?, 1, ?, ?, 'lead', "
                "'2026-09-05T10:00:00', '2026-09-10', 'lead', 'unrecorded')",
                (rid, over.get("body", "취합 답변 본문"), over.get("exception", "")),
            )
            return rid

    def _push(self, rid):
        with self._portal(write=True) as conn:
            return ledger_link.push_sent_to_ledger(conn, rid, self.main_db)

    def _ledger_row(self, ledger_id):
        from services.ledger_service import LedgerService

        svc = LedgerService(
            db_path=self.main_db,
            json_path=self.main_dir / "data_requests.json",
            base_dir=self.main_dir,
        )
        return svc.get_ledger_item(ledger_id)

    def test_schema8_has_link_tables(self):
        with self._portal() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertEqual(version, store.SCHEMA_VERSION)
        self.assertIn("ledger_links", tables)
        self.assertIn("attachment_texts", tables)

    def test_migrate_v7_to_v8_keeps_data(self):
        with self._portal(write=True) as conn:
            conn.execute("INSERT INTO scopes VALUES ('team1', '취합1팀', 'team')")
            conn.execute(
                "INSERT INTO requests(team, title, requester, instructions, due, status) "
                "VALUES ('team1', '옛 요구', '김의원', '내역', '2026-09-03', 'collecting')"
            )
            conn.execute("DROP TABLE ledger_links")
            conn.execute("DROP TABLE attachment_texts")
            conn.execute("DROP TABLE notification_outbox")
            conn.execute("PRAGMA user_version=7")
        store.initialize(self.portal_db)
        with self._portal() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            title = conn.execute("SELECT title FROM requests").fetchone()[0]
        self.assertEqual(version, 8)
        self.assertIn("ledger_links", tables)
        self.assertIn("attachment_texts", tables)
        self.assertEqual(title, "옛 요구")

    def test_push_insert_records_ledger_and_excel(self):
        rid = self._seed_sent_request()
        res = self._push(rid)
        self.assertEqual(res["state"], "recorded", res)
        ledger_id = res["ledger_id"]
        self.assertTrue(ledger_id.startswith("REQ-2026-"))
        row = self._ledger_row(ledger_id)
        self.assertEqual(row["title"], "의원 요구자료")
        self.assertEqual(row["requester"], "김의원")
        self.assertEqual(row["deadline"], "2026-09-03")
        self.assertEqual(row["submit_date"], "2026-09-10")
        self.assertEqual(row["status"], "완료")
        with self._portal() as conn:
            req = conn.execute(
                "SELECT ledger_id FROM requests WHERE id=?", (rid,)
            ).fetchone()
            state = conn.execute(
                "SELECT ledger_state FROM finals WHERE request_id=?", (rid,)
            ).fetchone()[0]
            link = conn.execute(
                "SELECT * FROM ledger_links WHERE request_id=?", (rid,)
            ).fetchone()
            events = conn.execute(
                "SELECT COUNT(*) FROM events WHERE action='대장 자동 반영' "
                "AND request_id=?",
                (rid,),
            ).fetchone()[0]
        self.assertEqual(req["ledger_id"], ledger_id)
        self.assertEqual(state, "recorded")
        self.assertEqual(link["ledger_id"], ledger_id)
        self.assertGreater(len(json.loads(link["synced"])), 0)
        self.assertGreaterEqual(events, 1)
        # 마스터 엑셀에도 같은 대장ID 행이 있다.
        wb = openpyxl.load_workbook(self.main_dir / "test_master.xlsx", data_only=True)
        try:
            ids = [r[13] for r in wb["2026"].iter_rows(min_row=2, values_only=True)]
        finally:
            wb.close()
        self.assertIn(ledger_id, ids)

    def test_push_is_idempotent(self):
        rid = self._seed_sent_request()
        first = self._push(rid)
        second = self._push(rid)
        self.assertEqual(first["ledger_id"], second["ledger_id"])
        with self._portal() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM ledger_links WHERE request_id=?", (rid,)
            ).fetchone()[0]
        import sqlite3 as _sqlite

        with _sqlite.connect(self.main_db) as raw:
            rows = raw.execute("SELECT COUNT(*) FROM request_ledger").fetchone()[0]
        self.assertEqual(count, 1)
        self.assertEqual(rows, 1)

    def test_push_skips_manual_edits_but_syncs_rest(self):
        rid = self._seed_sent_request()
        first = self._push(rid)
        lid = first["ledger_id"]
        # 사람이 대장에서 제목을 고쳤다.
        from services.ledger_service import LedgerService

        svc = LedgerService(
            db_path=self.main_db,
            json_path=self.main_dir / "data_requests.json",
            base_dir=self.main_dir,
        )
        edited = svc.update_ledger_item(lid, {"title": "사람이 고친 제목"})
        self.assertTrue(edited["success"], edited)
        # 포털에서 새 확정(2판)이 올라왔다.
        with self._portal(write=True) as conn:
            conn.execute(
                "INSERT INTO finals(request_id, revision, body, exception, actor, created, "
                "sent_on, sent_by, ledger_state) VALUES (?, 2, '바뀐 답변', '예외 사유', "
                "'lead', '2026-09-06T10:00:00', '2026-09-10', 'lead', 'unrecorded')",
                (rid,),
            )
        res = self._push(rid)
        self.assertEqual(res["state"], "conflict", res)
        self.assertIn("title", res["message"])
        row = self._ledger_row(lid)
        # 수기 제목은 보존되고, 바뀐 본문·예외 사유는 반영된다.
        self.assertEqual(row["title"], "사람이 고친 제목")
        self.assertEqual(row["details"], "바뀐 답변")
        self.assertEqual(row["note"], "예외 사유")

    def test_push_adopts_premanual_link_without_duplicating(self):
        from services.ledger_service import LedgerService

        svc = LedgerService(
            db_path=self.main_db,
            json_path=self.main_dir / "data_requests.json",
            base_dir=self.main_dir,
        )
        made = svc.insert_ledger_item(
            {
                "title": "수기 대장",
                "requester": "김의원",
                "year": "2026",
                "request_date": "2026-09-01",
                "deadline": "2026-09-03",
            }
        )
        self.assertTrue(made["success"], made)
        lid = made["item"]["ledger_id"]
        rid = self._seed_sent_request()
        with store.connect(self.portal_db, write=True) as conn:
            conn.execute("UPDATE requests SET ledger_id=? WHERE id=?", (lid, rid))
        res = self._push(rid)
        self.assertEqual(res["ledger_id"], lid, res)
        # 기존 수기 내용과 다르면 첫 반영부터 충돌로 보고하고 덮어쓰지 않는다.
        self.assertEqual(res["state"], "conflict", res)
        import sqlite3 as _sqlite

        with _sqlite.connect(self.main_db) as raw:
            count = raw.execute("SELECT COUNT(*) FROM request_ledger").fetchone()[0]
        self.assertEqual(count, 1)

    def test_manual_confirm_still_works_after_auto(self):
        rid = self._seed_sent_request()
        first = self._push(rid)
        with store.connect(self.portal_db) as conn:
            row = conn.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
        form = {"version": str(row["version"]), "ledger_id": first["ledger_id"]}
        with store.connect(self.portal_db, write=True) as conn:
            store.change_request(
                conn, "lead", row, form, "ledger", ledger_db=self.main_db
            )
        with store.connect(self.portal_db) as conn:
            state = conn.execute(
                "SELECT ledger_state FROM finals WHERE request_id=?", (rid,)
            ).fetchone()[0]
        self.assertEqual(state, "confirmed")

    def test_change_request_sent_auto_links(self):
        rid = self._seed_sent_request()
        with self._portal(write=True) as conn:
            conn.execute("UPDATE requests SET status='finalized' WHERE id=?", (rid,))
            conn.execute(
                "UPDATE finals SET sent_on=NULL, sent_by=NULL WHERE request_id=?",
                (rid,),
            )
            row = conn.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
        form = {"version": str(row["version"]), "sent_on": "2026-09-10"}
        with self._portal(write=True) as conn:
            store.change_request(
                conn, "lead", row, form, "sent", ledger_db=self.main_db
            )
        with self._portal() as conn:
            state = conn.execute(
                "SELECT ledger_state FROM finals WHERE request_id=?", (rid,)
            ).fetchone()[0]
            ledger_id = conn.execute(
                "SELECT ledger_id FROM requests WHERE id=?", (rid,)
            ).fetchone()[0]
        self.assertEqual(state, "recorded")
        self.assertTrue(ledger_id.startswith("REQ-2026-"))

    def test_ledger_retry_after_failure(self):
        rid = self._seed_sent_request()
        with self._portal(write=True) as conn:
            conn.execute(
                "UPDATE finals SET ledger_state='failed' WHERE request_id=?", (rid,)
            )
            row = conn.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
            form = {"version": str(row["version"]), "auto": "1"}
            store.change_request(
                conn, "lead", row, form, "ledger", ledger_db=self.main_db
            )
        with self._portal() as conn:
            state = conn.execute(
                "SELECT ledger_state FROM finals WHERE request_id=?", (rid,)
            ).fetchone()[0]
        self.assertEqual(state, "recorded")


if __name__ == "__main__":
    unittest.main()
