# -*- coding: utf-8 -*-
"""Rust 번들 배포 회귀 테스트.

- `.fast/lib`가 있으면 교체 블록이 Rust를 쓴다 (폴백이 아님).
- `FAST_ANYTHING_DISABLE=1`이면 순수 Python으로 같은 결과가 나온다.
- 배포 번들 헬퍼(`copy_fast_binaries`)가 `<dist>/.fast/lib` 배치를 만들고
  바이너리가 없어도 패키징을 깨지 않는다 (폴백 유지).
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from distribution.copy import copy_fast_binaries, fast_binary_modules  # noqa: E402

# (표준 모듈 경로, 심벌명) — Rust on/off 양쪽에서 로드되어야 한다.
CASES = [
    ("search.match", "score_row"),
    ("search.match", "_nospace_lower"),
    ("search.lang", "strip_particle"),
    ("search.lang", "get_choseong"),
    ("search.lang", "is_hybrid_term"),
    ("search.parse", "_expand_terms"),
    ("extractors.text_extractor", "mask_pii"),
    ("extractors.text_extractor", "clean_for_excel"),
    ("extractors.ledger.dates", "normalize_ledger_date"),
    ("extractors.ledger.dates", "coerce_ledger_date"),
    ("extractors.ledger.dates", "_valid_date"),
]


def _load(name, symbol):
    module = __import__(name, fromlist=[symbol])
    return getattr(module, symbol)


class RustActiveCase(unittest.TestCase):
    def test_fast_modules_are_rust_backed(self):
        """`.fast/lib`가 있으면 11종 전부가 Rust 모듈에서 로드된다."""
        if os.environ.get("FAST_ANYTHING_DISABLE"):
            self.skipTest("FAST_ANYTHING_DISABLE=1 (폴백 모드 검증 중)")
        lib = SCRIPTS_DIR.parent / ".fast" / "lib"
        if not lib.is_dir():
            self.skipTest(".fast/lib 없음 (이 환경은 폴백 전용)")
        wanted = fast_binary_modules(SCRIPTS_DIR)
        self.assertGreaterEqual(len(wanted), 11)
        for dotted, symbol in CASES:
            with self.subTest(symbol=symbol):
                fn = _load(dotted, symbol)
                self.assertTrue(
                    fn.__module__.startswith("fa_"),
                    f"{symbol}이 Python 폴백이다 ({fn.__module__})",
                )


class FallbackParityCase(unittest.TestCase):
    def test_disable_env_matches_rust_results(self):
        """`FAST_ANYTHING_DISABLE=1` 폴백 결과가 Rust 결과와 같다."""
        probe = (
            "import json, sys; "
            "sys.path.insert(0, %r); "
            % str(SCRIPTS_DIR)
            + "from search.match import score_row, _nospace_lower; "
            "from search.lang import strip_particle, get_choseong, is_hybrid_term; "
            "from search.parse import _expand_terms; "
            "from extractors.text_extractor import mask_pii, clean_for_excel; "
            "from extractors.ledger.dates import normalize_ledger_date, coerce_ledger_date, _valid_date; "
            "plan={'groups': [['test']], 'phrases': [], 'neg': []}; "
            "out=[score_row(plan, [('this is a test', 3)], False), "
            "_nospace_lower('  Te St '), strip_particle('학생들이'), "
            "get_choseong('한글'), is_hybrid_term('예ㅅㅇ'), "
            "_expand_terms('트위터', False), "
            "mask_pii('연락처 010-1234-5678 입니다'), clean_for_excel('=cmd|xx'), "
            "normalize_ledger_date('2026-03-05', '2026', 2027), "
            "coerce_ledger_date('2026.3.5', '2026', 2027), _valid_date(2026, 2, 30)]; "
            "mods=[score_row.__module__, _nospace_lower.__module__, "
            "mask_pii.__module__, normalize_ledger_date.__module__]; "
            "print(json.dumps({'out': out, 'mods': mods}, ensure_ascii=False))"
        )
        rust = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            cwd=str(SCRIPTS_DIR),
        )
        self.assertEqual(rust.returncode, 0, rust.stderr[-2000:])
        py = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            cwd=str(SCRIPTS_DIR),
            env={**os.environ, "FAST_ANYTHING_DISABLE": "1"},
        )
        self.assertEqual(py.returncode, 0, py.stderr[-2000:])
        rust_data = json.loads(rust.stdout)
        py_data = json.loads(py.stdout)
        self.assertEqual(py_data["out"], rust_data["out"])
        # 폴백에서는 fa_ 모듈이 아니다.
        self.assertFalse(any(m.startswith("fa_") for m in py_data["mods"]))


class BundleHelperCase(unittest.TestCase):
    def _make_repo(self, root: Path, modules=(), with_lib=True):
        scripts = root / "scripts"
        (scripts / "pkg").mkdir(parents=True)
        (scripts / "pkg" / "mod.py").write_text(
            "".join(
                f"from {m} import fn_{i}  # fake loader block\n"
                for i, m in enumerate(modules)
            ),
            encoding="utf-8",
        )
        if with_lib:
            lib = root / ".fast" / "lib"
            lib.mkdir(parents=True)
            for m in modules:
                (lib / f"{m}.pyd").write_bytes(b"fake-pyd")

    def test_bundle_layout_and_manifest(self):
        """번들은 `<dist>/.fast/lib` + 매니페스트를 만든다."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            self._make_repo(repo, modules=("fa_alpha", "fa_beta"))
            dist = Path(tmp) / "dist"
            dist.mkdir()
            result = copy_fast_binaries(dist, repo / "scripts")
            self.assertEqual(len(result["copied"]), 2)
            self.assertEqual(result["missing"], [])
            self.assertTrue((dist / ".fast" / "lib" / "fa_alpha.pyd").exists())
            # 로더 상대 경로(scripts/../../.fast/lib)가 배포본에서도 풀린다.
            resolved = os.path.normpath(
                os.path.join(str(dist / "scripts" / "pkg"), "..", "..", ".fast", "lib")
            )
            self.assertEqual(resolved, str(dist / ".fast" / "lib"))
            manifest = json.loads(
                (dist / ".fast" / "BUILD_MANIFEST.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["abi"], "abi3-py310")
            self.assertEqual(len(manifest["binaries"]), 2)
            self.assertEqual(manifest["missing"], [])

    def test_missing_binaries_do_not_break_packaging(self):
        """바이너리·lib가 없어도 예외 없이 폴백 배포로 끝난다."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            self._make_repo(repo, modules=("fa_alpha", "fa_gone"), with_lib=True)
            (repo / ".fast" / "lib" / "fa_gone.pyd").unlink()
            dist = Path(tmp) / "dist"
            dist.mkdir()
            result = copy_fast_binaries(dist, repo / "scripts")
            self.assertEqual(len(result["copied"]), 1)
            self.assertEqual(result["missing"], ["fa_gone"])
            self.assertTrue((dist / ".fast" / "BUILD_MANIFEST.json").exists())


if __name__ == "__main__":
    unittest.main()
