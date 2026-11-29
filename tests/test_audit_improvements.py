import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
SYSTEM_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import extract_and_build_db


class TestAuditImprovements(unittest.TestCase):
    def test_1_ledger_rendering_and_modals_in_html_script(self):
        """Audit Item 1: Verify dashboard script has dedicated ledger rendering, modals, and sync."""
        tpl_file = SCRIPTS_DIR / "templates" / "dashboard_template.html"
        code = (
            tpl_file.read_text(encoding="utf-8")
            if tpl_file.exists()
            else (SCRIPTS_DIR / "generate_web_dashboard.py").read_text(encoding="utf-8")
        )

        # Dedicated ledger mode branch in render()
        self.assertIn("else if (currentMode === 'ledger')", code)
        self.assertIn("대장 ID</th>", code)
        self.assertIn("openLedgerModal(item)", code)

        # count-total fixed for ledger mode
        self.assertIn(
            "if (currentMode === 'ledger') totalCount = REQUEST_LEDGER.length;", code
        )

        # Edit and delete ledger modals and functions
        self.assertIn('id="edit-ledger-backdrop"', code)
        self.assertIn('id="btn-edit-ledger"', code)
        self.assertIn('id="btn-delete-ledger"', code)
        self.assertIn("openEditLedgerModal", code)
        self.assertIn("submitEditLedgerItem", code)
        self.assertIn("deleteCurrentLedgerItem", code)

        # Offline sync banner and functions
        self.assertIn('id="offline-sync-banner"', code)
        self.assertIn("syncOfflineLedgerToServer", code)
        self.assertIn("fetchLatestLedgerFromServer", code)

    def test_2_extract_and_build_db_preserves_user_ledger(self):
        """Audit Item 2: Verify load_request_ledger preserves user-created and updated DB records."""
        temp_dir = tempfile.mkdtemp()
        try:
            temp_db = Path(temp_dir) / "data_requests.db"
            conn = sqlite3.connect(str(temp_db))
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE request_ledger (
                    ledger_id TEXT PRIMARY KEY, year TEXT, seq_no TEXT, party TEXT, requester TEXT,
                    aide TEXT, title TEXT, details TEXT, request_date TEXT, deadline TEXT,
                    submit_date TEXT, department TEXT, status TEXT, note TEXT, request_type TEXT,
                    linked_doc_id TEXT, created_at TEXT, updated_at TEXT
                )
            """)
            cur.execute("""
                INSERT INTO request_ledger VALUES (
                    'REQ-2026-999', '2026', 'CUSTOM-999', '혁신당', '홍길동 의원',
                    '김보좌', '사용자 등록 테스트 요구자료', '상세내역', '2026-09-08', '2026-09-10',
                    '2026-09-09', '전담팀', '완료', '비고 메모', '시스템', '',
                    '2026-09-08 10:00:00', '2026-09-08 10:00:00'
                )
            """)
            conn.commit()
            conn.close()

            # 운영 워크스페이스(ROOT_DIR)가 아니라 임시 폴더만 본다. 예전에는 운영 대장 엑셀을
            # 읽고 모듈 전역 DB_PATH 패치에 기대 병합 DB를 바꿨다. (감사 R4-01/R4-02)
            records = extract_and_build_db.load_request_ledger(
                Path(temp_dir), [], db_path=temp_db, system_dir=Path(temp_dir)
            )
            ids = [r["ledger_id"] for r in records]
            self.assertIn("REQ-2026-999", ids)
            custom_item = next(r for r in records if r["ledger_id"] == "REQ-2026-999")
            self.assertEqual(custom_item["requester"], "홍길동 의원")
            self.assertEqual(custom_item["title"], "사용자 등록 테스트 요구자료")
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_3_year_regex_supports_2018_to_2039(self):
        """Audit Item 8: Verify date & year regex supports 2018 through 2039."""
        meta_2018 = extract_and_build_db.extract_metadata(
            "2018/180528_의원실_요구자료.hwp"
        )
        self.assertEqual(meta_2018["year"], "2018")
        self.assertEqual(meta_2018["request_date"], "2018-05-28")

        meta_2021 = extract_and_build_db.extract_metadata(
            "2021/210715_과방위_요구자료.hwp"
        )
        self.assertEqual(meta_2021["year"], "2021")
        self.assertEqual(meta_2021["request_date"], "2021-07-15")

        meta_2026 = extract_and_build_db.extract_metadata(
            "2026/260908_김남국_의원_요구자료.hwp"
        )
        self.assertEqual(meta_2026["year"], "2026")
        self.assertEqual(meta_2026["request_date"], "2026-09-08")

        meta_2030 = extract_and_build_db.extract_metadata(
            "2030/300101_미래_요구자료.hwp"
        )
        self.assertEqual(meta_2030["year"], "2030")
        self.assertEqual(meta_2030["request_date"], "2030-01-01")

    def test_4_web_server_binds_to_localhost_and_restricts_cors(self):
        """Audit Item 4 (behavioral): loopback bind + CORS/Host over real HTTP.

        The old version grepped source text, which passes while behavior is
        broken. This version boots the production handler on a loopback
        ephemeral port and asserts on the live socket and responses.
        """
        import threading
        from contextlib import closing
        from http.client import HTTPConnection
        from http.server import ThreadingHTTPServer

        import web_server

        tmp = Path(tempfile.mkdtemp(prefix="audit4_server_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        orig = (
            web_server.BASE_DIR,
            web_server.DB_PATH,
            web_server.JSON_PATH,
            web_server._cached_ledger_service,
            web_server._cached_service_key,
        )
        web_server.BASE_DIR = tmp
        web_server.DB_PATH = tmp / "test_audit4.db"
        web_server.JSON_PATH = tmp / "data_requests.json"
        web_server._cached_ledger_service = None
        web_server._cached_service_key = None

        def _restore():
            (
                web_server.BASE_DIR,
                web_server.DB_PATH,
                web_server.JSON_PATH,
                web_server._cached_ledger_service,
                web_server._cached_service_key,
            ) = orig

        self.addCleanup(_restore)

        server = ThreadingHTTPServer(("127.0.0.1", 0), web_server.RequestLedgerHandler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        # 종료 순서: shutdown → join → close. close를 먼저 호출하면 select 중인
        # 스레드가 죽어 다음 테스트가 오염될 수 있다.
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 10)
        self.addCleanup(server.shutdown)
        port = server.server_port

        def raw(method, path="/", body=None, headers=None):
            with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as conn:
                conn.request(method, path, body=body, headers=headers or {})
                resp = conn.getresponse()
                data = resp.read()
                return resp.status, resp.getheader("Access-Control-Allow-Origin"), data

        # 1. The live socket is loopback-bound and serves loopback requests.
        self.assertEqual(server.server_address[0], "127.0.0.1")
        good_origin = "http://127.0.0.1:%d" % port
        status, acao, _ = raw("OPTIONS", headers={"Origin": good_origin})
        self.assertEqual(status, 200)

        # 2. Same-server loopback origin is echoed; foreign origins are not.
        self.assertEqual(acao, good_origin)
        _, evil_acao, _ = raw("OPTIONS", headers={"Origin": "http://evil.example"})
        self.assertIsNone(evil_acao)

        # 3. Cross-origin writes are rejected before touching any store.
        status, evil_post_acao, _ = raw(
            "POST",
            "/api/ledger",
            body=b"{}",
            headers={
                "Content-Type": "application/json",
                "Origin": "http://evil.example",
            },
        )
        self.assertEqual(status, 403)
        self.assertIsNone(evil_post_acao)

        # 4. DNS-rebinding Host headers are rejected on state-changing routes.
        # OPTIONS has no host gate by design (no state change); GET does.
        status, _, _ = raw(
            "OPTIONS", headers={"Host": "attacker.example", "Origin": good_origin}
        )
        self.assertEqual(status, 200)
        status, _, _ = raw(
            "GET", "/", headers={"Host": "attacker.example", "Origin": good_origin}
        )
        self.assertEqual(status, 403)

    # POST /api/sync concurrency and completion are exercised over actual HTTP
    # and a child process in test_http_storage_workflows.py. Source token
    # presence could pass even when the request started two pipelines.

    def test_6_parse_all_uses_safe_subprocess(self):
        """Audit Item 6 (behavioral): converter runs without a shell.

        The old version grepped for the string "shell=False", which passes
        while behavior is broken. This version drives the real
        `run_converter` seam with a recording Popen and asserts the process
        is spawned with `shell=False` and the command passed through intact.
        """
        import subprocess
        from unittest import mock

        import parse_all

        seen = {}

        class _FakeProc:
            pid = 12345
            returncode = 0

            def wait(self, timeout=None):
                seen["wait_timeout"] = timeout
                return 0

        def _fake_popen(command, **kwargs):
            seen["command"] = command
            seen["kwargs"] = kwargs
            return _FakeProc()

        with mock.patch.object(subprocess, "Popen", side_effect=_fake_popen):
            result = parse_all.run_converter('cmd.exe /s /c "echo hi"', timeout=30)

        # Must not go through cmd.exe's shell parsing: no shell, and the
        # builder-owned quoting from kordoc_cmd() must arrive untouched.
        self.assertIn("shell", seen["kwargs"])
        self.assertIs(seen["kwargs"]["shell"], False)
        self.assertEqual(seen["command"], 'cmd.exe /s /c "echo hi"')
        self.assertEqual(seen["wait_timeout"], 30)
        self.assertEqual(result.returncode, 0)

    def test_7_package_distribution_and_docs_alignment(self):
        """Audit Item 7 (behavioral): every shipped bat validates, 5 sheets build.

        The old version grepped four hardcoded bat names ("all 4 batch files")
        while the repo ships nine, so drift was invisible. This version reads
        the single source of truth (`bats.content`) at runtime: every emitted
        bat must pass the real validator, every repo bat must come from the
        generator, and the five sheet builders must produce five sheets.
        """
        import openpyxl
        from bats.content import DISTRIBUTED_BATS, SOURCE_ONLY_BATS
        from bats.validate import validate_batch_file_rules
        from excel_report.sheets import (
            build_dashboard_sheet,
            build_ledger_sheet,
            build_master_list_sheet,
            build_qa_detail_sheet,
            build_statistics_index_sheet,
        )

        all_bats = list(DISTRIBUTED_BATS) + list(SOURCE_ONLY_BATS)

        # 1. Every generated bat passes the real validator (no source grep).
        for name, content in all_bats:
            with self.subTest(bat=name):
                validate_batch_file_rules(content, name)

        # 2. The repo's bat set equals the generator's bat set: stale
        # expectations ("4 batch files") and undocumented bats both fail here.
        repo_bats = {
            p.name for p in SYSTEM_DIR.glob("*.bat") if p.name[:2].isdigit()
        }
        generated_names = {name for name, _ in all_bats}
        self.assertEqual(repo_bats, generated_names)

        # 3. The five sheet builders really produce five sheets.
        wb = openpyxl.Workbook()
        build_dashboard_sheet(wb, [], [], [])
        build_master_list_sheet(wb, [])
        build_qa_detail_sheet(wb, [])
        build_statistics_index_sheet(wb, [])
        build_ledger_sheet(wb, [])
        try:
            self.assertEqual(len(wb.sheetnames), 5)
        finally:
            wb.close()

    def test_8_dashboard_ledger_dom_and_favorites(self):
        """Audit Verification: Ensure dashboard JS properly updates ledger tab active class, ledger count, and favorite filtering."""
        tpl_file = SCRIPTS_DIR / "templates" / "dashboard_template.html"
        code = (
            tpl_file.read_text(encoding="utf-8")
            if tpl_file.exists()
            else (SCRIPTS_DIR / "generate_web_dashboard.py").read_text(encoding="utf-8")
        )

        # 1. switchMode must toggle active state for tab-mode-ledger (탭 활성화는 syncModeTabs가 맡는다)
        self.assertIn("tab-mode-ledger", code)
        self.assertIn("syncModeTabs();", code)
        from test_audit_phase10_dashboard import NODE, run_node

        if NODE:
            out = run_node(
                ["VIEW_MODES", "syncModeTabs"],
                """
const tabs = {};
['docs', 'qa', 'tables', 'ledger'].forEach(m => {
  tabs[m] = { active: m === 'docs', attrs: {},
    classList: { toggle(name, on) { tabs[m].active = on; } },
    setAttribute(k, v) { this.attrs[k] = v; } };
});
document.getElementById = id => tabs[id.replace('tab-mode-', '')] || null;
let currentMode = 'ledger';
syncModeTabs();
console.log(JSON.stringify(Object.fromEntries(Object.entries(tabs).map(([k, t]) => [k, [t.active, t.attrs['aria-pressed']]]))));
""",
            )
            self.assertEqual(
                out,
                {
                    "docs": [False, "false"],
                    "qa": [False, "false"],
                    "tables": [False, "false"],
                    "ledger": [True, "true"],
                },
            )

        # 2. init must populate count-mode-ledger
        self.assertIn("count-mode-ledger", code)
        self.assertIn("cntLedger.innerText = REQUEST_LEDGER.length", code)

        # 3. filterItems favorites filter must support item.ledger_id
        self.assertIn("item.doc_id || item.qa_id || item.ledger_id", code)

        # 4. loadAndDecompressDatabase should accept valid server data
        self.assertIn("REQUEST_LEDGER = sdata.data", code)


if __name__ == "__main__":
    unittest.main()
