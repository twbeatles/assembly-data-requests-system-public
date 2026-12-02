# -*- coding: utf-8 -*-
"""공개 동기화 차단 게이트 회귀 테스트.

`tools/sync_to_public.py`의 안전장치(verify·단위 테스트)가 탈락해도 커밋하던
fail-open을 막는다. 검증 실패·테스트 실패는 커밋 없이 non-zero 종료해야 한다.
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import sync_to_public


def _git(*args, cwd):
    subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )


class SyncGateCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_sync_gate_")
        self.src = Path(self.temp_dir) / "src"
        self.dst = Path(self.temp_dir) / "public"
        self.src.mkdir()
        _git("init", cwd=self.src)
        _git("config", "user.email", "t@t", cwd=self.src)
        _git("config", "user.name", "t", cwd=self.src)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _commit_src(self, name, text):
        (self.src / name).write_text(text, encoding="utf-8")
        _git("add", ".", cwd=self.src)
        _git("commit", "-m", "x", cwd=self.src)

    def _dst_has_commit(self):
        res = subprocess.run(
            ["git", "-C", str(self.dst), "rev-parse", "HEAD"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
        )
        return res.returncode == 0

    def _init_dst(self):
        self.dst.mkdir(parents=True, exist_ok=True)
        _git("init", cwd=self.dst)
        _git("config", "user.email", "t@t", cwd=self.dst)
        _git("config", "user.name", "t", cwd=self.dst)

    def test_verify_patterns_cover_all_replacements(self):
        """치환 규칙의 모든 키가 검증 패턴에 걸린다. 손 관리 드리프트 방지."""
        patterns = sync_to_public.verify_patterns()
        missing = [
            old
            for old, _new in sync_to_public.REPLACEMENTS
            if old and not any(p.search(old) for p in patterns)
        ]
        self.assertEqual(missing, [])

    def test_undecodable_text_is_skipped_not_copied(self):
        """utf-8·cp949로 읽히지 않는 텍스트는 무정제 복사 대신 건너뛴다."""
        self._commit_src("깨짐.txt", "정상 텍스트")
        # git에 바이너리로 넣는다(텍스트 판정 우회 아님: 확장자가 텍스트다).
        (self.src / "바이너리.txt").write_bytes(b"\xff\xfe\x00\x01 mixed")
        _git("add", ".", cwd=self.src)
        _git("commit", "-m", "bin", cwd=self.src)
        count, problems = sync_to_public.sync(self.src, self.dst, dry_run=False)
        self.assertIn("바이너리.txt", problems["undecodable"])
        self.assertFalse((self.dst / "바이너리.txt").exists())
        self.assertTrue((self.dst / "깨짐.txt").exists())

    def test_crlf_source_is_not_doubled(self):
        """CRLF 원본이 `\r\r\n`으로 이중 변환되지 않는다.

        쓰기 때 `\n` → `\r\n` 치환을 하는데 읽기 때 정규화를 안 하면
        CRLF 파일이 깨져(매 줄 빈 줄 + `\` 연속 깨짐) 공개본이 SyntaxError가 난다.
        """
        (self.src / "crlf.py").write_bytes(
            b'import os\r\n\r\nif os.name == "nt" or \\\r\n        True:\r\n    x = 1\r\n'
        )
        _git("add", ".", cwd=self.src)
        _git("commit", "-m", "crlf", cwd=self.src)
        count, _problems = sync_to_public.sync(self.src, self.dst, dry_run=False)
        raw = (self.dst / "crlf.py").read_bytes()
        self.assertNotIn(b"\r\r", raw)
        text = raw.decode("utf-8")
        compile(text, "crlf.py", "exec")
        # ruff format 후단위가 `\` 연속을 접을 수 있으므로 의미 동등성만 본다.
        normalized = text.replace("\r\n", "\n")
        self.assertIn('if os.name == "nt" or True:', normalized)
        self.assertNotIn("\\", normalized.split("or True:")[0].splitlines()[-1])

    def test_special_casing_is_written_not_dropped(self):
        """특화 보정이 `output` 계산보다 먼저 일어나야 한다.

        `output`을 먼저 스냅샷하면 보정이 기록되지 않아
        공개본 테스트 픽스처가 깨진다.
        """
        self._commit_src(
            "test_search_db_upgrade.py",
            "import re\n"
            "SEED = (\n"
            '    ("D1", "2026", "2026-03-05", "국회",\n'
            '     "홍길동 의원"),\n'
            ")\n"
            'items = self.svc.suggest("김장")\n',
        )
        sync_to_public.sync(self.src, self.dst, dry_run=False)
        text = (self.dst / "test_search_db_upgrade.py").read_text(encoding="utf-8")
        self.assertIn('"김철수 의원"', text)
        self.assertIn('suggest("김철")', text)
        self.assertNotIn('"홍길동 의원"', text)

    def test_artifacts_dir_is_out_of_verify_scope(self):
        """`artifacts/`는 git 무시 빌드 부산물이라 검증하지 않는다."""
        ignored = self.dst / "artifacts" / "byproduct.txt"
        ignored.parent.mkdir(parents=True)
        ignored.write_text(sync_to_public.REPLACEMENTS[0][0], encoding="utf-8")
        self.assertTrue(sync_to_public.verify_sanitization(self.dst))

    def test_no_replacement_result_contains_its_source(self):
        """치환 결과가 원본을 포함하면 검증이 정제된 공개본까지 걸린다(자기 일치)."""
        bad = [
            (old, new) for old, new in sync_to_public.REPLACEMENTS if old and old in new
        ]
        self.assertEqual(bad, [])

    def test_rs_sources_are_sanitized(self):
        """Rust 포트 소스(.rs)도 정제 대상이다. 원본 문자열이 남으면 안 된다."""
        old = sync_to_public.REPLACEMENTS[0][0]
        (self.src / "port").mkdir(exist_ok=True)
        (self.src / "port" / "lib.rs").write_text(
            f'// {old}\nconst A: &str = "{old}";\n', encoding="utf-8"
        )
        _git("add", ".", cwd=self.src)
        _git("commit", "-m", "rs", cwd=self.src)
        sync_to_public.sync(self.src, self.dst, dry_run=False)
        text = (self.dst / "port" / "lib.rs").read_text(encoding="utf-8")
        self.assertNotIn(old, text)
        self.assertTrue(sync_to_public.verify_sanitization(self.dst))

    def test_commit_blocked_on_verify_failure(self):
        """검증 탈락이면 커밋 없이 1을 돌려준다. 수동 관리 파일(MANUAL_ONLY)은
        동기화가 덮어쓰지 않으므로, 남아 있는 민감 문자열이 그대로 검증에 걸린다."""
        self._commit_src("대상.md", "# 일반 안내\n")
        self._init_dst()
        # 원본에 없고 공개본에만 남은 잔존 민감 정보(수동 반영 누락 가정).
        (self.dst / "README.md").write_text("# 공개본\n공공기관\n", encoding="utf-8")
        rc = sync_to_public.main(
            ["--target", str(self.dst), "--commit"], src_dir=self.src
        )
        self.assertEqual(rc, 1)
        self.assertFalse(self._dst_has_commit())

    def test_commit_blocked_on_test_failure(self):
        """단위 테스트 실패도 커밋을 막는다(테스트 파일 없는 대상)."""
        self._commit_src("깨끗.md", "# 일반 안내\n")
        self._init_dst()
        rc = sync_to_public.main(
            ["--target", str(self.dst), "--commit", "--test"], src_dir=self.src
        )
        self.assertEqual(rc, 1)
        self.assertFalse(self._dst_has_commit())

    def test_commit_succeeds_when_clean(self):
        self._commit_src("깨끗.md", "# 일반 안내\n")
        self._init_dst()
        rc = sync_to_public.main(
            ["--target", str(self.dst), "--commit"], src_dir=self.src
        )
        self.assertEqual(rc, 0)
        self.assertTrue(self._dst_has_commit())


if __name__ == "__main__":
    unittest.main()
