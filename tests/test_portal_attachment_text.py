# -*- coding: utf-8 -*-
"""Gap 2: 첨부 본문 추출 워커 + 검색 통합.

추출은 요청 트랜잭션 밖의 별도 워커가 맡고, 검색은 부서 범위를 그대로 지킨다.
변환기는 주입식으로 갈아끼워 KorDoc 없이 검증한다.
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from collection_portal import attachment_text, store


class AttachmentTextCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_attach_text_")
        self.db = Path(self.temp_dir) / "portal.db"
        store.initialize(self.db)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _seed(self, name="답변.hwp", body=b"binary-hwp", submission=None):
        with store.connect(self.db, write=True) as conn:
            conn.execute("INSERT INTO scopes VALUES ('team1', '취합1팀', 'team')")
            conn.execute("INSERT INTO scopes VALUES ('deptA', 'A부서', 'department')")
            conn.execute("INSERT INTO scopes VALUES ('deptB', 'B부서', 'department')")
            conn.execute(
                "INSERT INTO accounts(login, password, enabled) VALUES ('uA', 'x', 1)"
            )
            conn.execute(
                "INSERT INTO accounts(login, password, enabled) VALUES ('uB', 'x', 1)"
            )
            conn.execute(
                "INSERT INTO accounts(login, password, enabled) VALUES ('lead', 'x', 1)"
            )
            conn.execute("INSERT INTO grants VALUES ('uA', 'deptA', 'department')")
            conn.execute("INSERT INTO grants VALUES ('uB', 'deptB', 'department')")
            conn.execute("INSERT INTO grants VALUES ('lead', 'team1', 'lead')")
            conn.execute(
                "INSERT INTO requests(team, title, requester, instructions, due, status) "
                "VALUES ('team1', '요구', '의원', '내역', '2026-09-03', 'collecting')"
            )
            rid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO assignments(request_id, department, due, status) "
                "VALUES (?, 'deptA', '2026-09-01', 'open')",
                (rid,),
            )
            aid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO attachments(assignment, submission, name, sha256, content) "
                "VALUES (?, ?, ?, 'x', ?)",
                (aid, submission, name, body),
            )
            return rid, aid

    def _search_ids(self, actor, keyword):
        with store.connect(self.db) as conn:
            rows = store.search_requests(
                conn, actor, keyword, "all", limit=10, offset=0
            )
        return [r["id"] for r in rows]

    def test_txt_decoded_without_converter(self):
        self.assertEqual(
            attachment_text.extract_one("메모.txt", "감자탕사건".encode()), "감자탕사건"
        )

    def test_txt_cp949_decoded(self):
        """한글 Windows 메모장 기본 저장(CP949)은 utf-8 strict에서 깨진다.
        cp949 폴백으로 읽혀야 검색 색인이 영구 실패하지 않는다."""
        body = "자료요구 답변".encode("cp949")
        self.assertEqual(attachment_text.extract_one("메모.txt", body), "자료요구 답변")

    def test_txt_cp949_end_to_end_searchable(self):
        rid, aid = self._seed(name="메모.txt", body="자료요구 답변".encode("cp949"))
        stats = attachment_text.extract_pending(self.db)
        self.assertEqual(stats["ok"], 1, stats)
        self.assertEqual(stats["failed"], [])
        self.assertEqual(self._search_ids("uA", "자료요구"), [rid])

    def test_images_are_skipped_not_failed(self):
        with self.assertRaises(attachment_text.SkippedDocument):
            attachment_text.extract_one("사진.png", b"\x89PNG\r\n\x1a\nxxxx")

    def test_extract_and_search_respects_department_boundary(self):
        rid, aid = self._seed(name="답변서.hwp", body=b"fake-hwp")
        stats = attachment_text.extract_pending(
            self.db, convert=lambda name, data: "고구마문서 본문"
        )
        self.assertEqual(stats["ok"], 1)
        with store.connect(self.db) as conn:
            row = conn.execute(
                "SELECT text FROM attachment_texts WHERE attachment=?", (aid,)
            ).fetchone()
        self.assertIn("고구마문서", row["text"])
        # 파일명으로는 안 보이고 본문으로는 보이는 경우도 deptA만 찾는다.
        self.assertEqual(self._search_ids("uA", "고구마문서"), [rid])
        self.assertEqual(self._search_ids("uB", "고구마문서"), [])
        # 취합팀은 초안(draft) 첨부까지 볼 수 없다.
        self.assertEqual(self._search_ids("lead", "고구마문서"), [])

    def test_failed_extraction_retries_only_on_request(self):
        rid, aid = self._seed()
        calls = []

        def flaky(name, data):
            calls.append(name)
            raise RuntimeError("변환기 점검 중")

        stats = attachment_text.extract_pending(self.db, convert=flaky)
        self.assertEqual(len(stats["failed"]), 1)
        # 재시도 요청 없이는 다시 건드리지 않는다.
        stats2 = attachment_text.extract_pending(
            self.db, convert=lambda name, data: "늦은 본문"
        )
        self.assertEqual(stats2["processed"], 0)
        # --retry-failed 상당: 다시 시도하면 성공한다.
        stats3 = attachment_text.extract_pending(
            self.db, convert=lambda name, data: "늦은 본문", retry_failed=True
        )
        self.assertEqual(stats3["ok"], 1)
        with store.connect(self.db) as conn:
            row = conn.execute(
                "SELECT text, error FROM attachment_texts WHERE attachment=?", (aid,)
            ).fetchone()
        self.assertEqual(row["text"], "늦은 본문")
        self.assertEqual(row["error"], "")
        self.assertEqual(self._search_ids("uA", "늦은"), [rid])

    def _real_hwpx(self, text):
        """검증기를 통과하는 실제 구조의 HWPX를 만든다(표 1개 + 본문)."""
        import io
        import zipfile

        container = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="Contents/content.hpf" '
            'media-type="application/hwp+zip"/></rootfiles></container>'
        )
        content = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<opf:package xmlns:opf="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">'
            "<opf:metadata/><opf:manifest>"
            '<opf:item id="header" href="header.xml" media-type="text/xml"/>'
            '<opf:item id="section0" href="section0.xml" media-type="text/xml"/>'
            '</opf:manifest><opf:spine><opf:itemref idref="section0"/></opf:spine></opf:package>'
        )
        header = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/head" version="1.0"></hh:head>'
        )
        section = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/section" '
            'xmlns:hp="http://www.hancom.co.kr/hwpml/paragraph">'
            "<hp:p><hp:run><hp:t>" + text + "</hp:t></hp:run></hp:p>"
            "<hp:tbl><hp:tr><hp:tc><hp:p><hp:run><hp:t>표셀</hp:t></hp:run></hp:p>"
            "</hp:tc></hp:tr></hp:tbl></hs:sec>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as package:
            package.writestr(
                "mimetype", "application/hwp+zip", compress_type=zipfile.ZIP_STORED
            )
            package.writestr("META-INF/container.xml", container)
            package.writestr("Contents/content.hpf", content)
            package.writestr("Contents/header.xml", header)
            package.writestr("Contents/section0.xml", section)
        return buf.getvalue()

    def test_hwpx_fixture_passes_portal_validation(self):
        from collection_portal import documents

        documents.validate_file("서식.hwpx", self._real_hwpx("한글 본문"))
        with self.assertRaises(documents.InvalidDocument):
            documents.validate_file("서식.hwpx", b"not a zip")

    def test_kordoc_plumbing_uses_suffix_and_output_flag(self):
        """워커의 파일 전달 규약(-o 출력·확장자 유지)을 가짜 변환기로 검증한다."""
        import parse_all

        seen = {}

        def fake_convert(command, timeout):
            seen["command"] = command
            # cmd.exe /s /c "..." — 바깥 따옴표 쌍 때문에 2부터 센다.
            quoted = command.split('"')[2::2]
            out = quoted[quoted.index("-o") + 1]
            seen["out"] = out
            src = quoted[1]
            seen["src_suffix"] = src[src.rfind(".") :]
            seen["src_exists"] = Path(src).exists()
            Path(out).write_text("가짜 추출 본문", encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, "", "")

        real_run = parse_all.run_converter
        parse_all.run_converter = fake_convert
        try:
            text = attachment_text.extract_one(
                "서식.hwpx", self._real_hwpx("한글 본문")
            )
        finally:
            parse_all.run_converter = real_run
        self.assertEqual(text, "가짜 추출 본문")
        self.assertEqual(seen["src_suffix"], ".hwpx")
        self.assertTrue(seen["src_exists"])
        self.assertTrue(seen["out"].endswith(".md"))

    @unittest.skipUnless(
        shutil.which("kordoc.cmd") or shutil.which("kordoc"),
        "KorDoc 없음 — 기관 한글 환경에서 실행하세요",
    )
    def test_real_kordoc_roundtrip_when_available(self):
        """실제 KorDoc이 있으면 검증 통과 → 추출 → 본문 복원을 끝까지 확인한다."""
        data = self._real_hwpx("라운드트립 확인 문장")
        text = attachment_text.extract_one("서식.hwpx", data)
        self.assertIn("라운드트립 확인 문장", text)

    def test_extract_texts_cli_runs(self):
        import subprocess

        self._seed(name="메모.txt", body="감자탕사건".encode())
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "collection_portal",
                "--db",
                str(self.db),
                "extract-texts",
                "--limit",
                "10",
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
            count = conn.execute("SELECT COUNT(*) FROM attachment_texts").fetchone()[0]
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
