# -*- coding: utf-8 -*-
"""하이브리드 초성(완성형+초성 혼합) 검색 패리티 회귀 테스트.

대시보드 클라이언트 검색(`filterItems`, `hybridRe`)은 `예ㅅㅇ` 같은 혼합 질의를
찾지만, 파이썬 경로(`row_matches`·prefilter·snippet)는 리터럴 비교만 해서
05번 GUI·에이전트/MCP·서버 검색에서 0건이 됐다. 파이프(`예산|결산`)도 붙여 쓰면
클라이언트에서만 리터럴이 됐다. 같은 검색어에 같은 결과가 나와야 한다.
"""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from search.lang import hybrid_match, is_hybrid_term
from search.match import plan_is_empty, row_matches, score_row
from search.parse import build_fts_match, parse_query
from services.ledger_service import LedgerService
from test_audit_phase10_dashboard import NODE, SEARCH_FUNCS, run_node


class HybridClassificationTests(unittest.TestCase):
    def test_hybrid_detection(self):
        self.assertTrue(is_hybrid_term("예ㅅㅇ"))
        self.assertTrue(is_hybrid_term("자ㄹ요구"))
        self.assertTrue(is_hybrid_term("디지털ㅅㅂㅈ"))
        self.assertFalse(is_hybrid_term("ㅇㅅㅇ"))
        self.assertFalse(is_hybrid_term("예산안"))
        self.assertFalse(is_hybrid_term(""))
        self.assertFalse(is_hybrid_term("ERROR"))

    def test_hybrid_regex_matches_syllable_ranges(self):
        self.assertTrue(hybrid_match("예ㅅㅇ", "예산안을 심의"))
        self.assertTrue(hybrid_match("자ㄹ요구", "자료요구 목록"))
        self.assertTrue(hybrid_match("시ㅈ요구", "시정요구 내역"))
        self.assertFalse(hybrid_match("예ㅅㅇ", "결산 보고"))
        self.assertFalse(hybrid_match("자ㄹ요구", "무관한 본문"))
        # 특수문자는 리터럴이다. 정규식 주입으로 전체 매칭이 되면 안 된다.
        self.assertFalse(hybrid_match("예ㅅㅇ.*", "예산안"))


class HybridPythonPathTests(unittest.TestCase):
    def test_row_matches_hybrid(self):
        plan = parse_query("예ㅅㅇ")
        self.assertTrue(row_matches(plan, ["예산안 심의 결과"], ["예산안"]))
        self.assertFalse(row_matches(plan, ["결산 보고"], ["결산"]))
        plan2 = parse_query("자ㄹ요구")
        self.assertTrue(row_matches(plan2, ["자료요구 목록"], ["자료요구"]))
        # 제외어와 함께 써도 동작한다.
        plan3 = parse_query("예ㅅㅇ -결산")
        self.assertTrue(row_matches(plan3, ["예산안 심의 결과"], ["예산안"]))
        self.assertFalse(row_matches(plan3, ["예산안 결산 보고"], ["예산안"]))

    def test_score_row_hybrid_positive(self):
        plan = parse_query("예ㅅㅇ")
        self.assertGreater(
            score_row(plan, [("예산안 심의", 5.0)], use_synonyms=True), 0
        )
        self.assertEqual(score_row(plan, [("결산 보고", 5.0)]), 0)

    def test_prefilter_does_not_narrow_hybrid(self):
        """선필터는 상위집합만 만들어야 한다. 하이브리드는 표현 불가라 전체 스캔이다."""
        plan = parse_query("예ㅅㅇ")
        where, params = LedgerService._build_prefilter(plan, False, True)
        self.assertEqual((where, params), ("", []))
        plain = parse_query("예산안")
        where2, params2 = LedgerService._build_prefilter(plain, False, False)
        self.assertTrue(where2)

    def test_fts_match_empty_for_hybrid(self):
        """FTS로 표현할 수 없어 대체 경로로 간다. 빈 문자열이 아니면 트리그램이 0건을 낸다."""
        self.assertEqual(build_fts_match("예ㅅㅇ"), "")
        self.assertEqual(build_fts_match("자ㄹ요구"), "")


class HybridEndToEndTests(unittest.TestCase):
    """임시 DB에 적재한 뒤 서비스 검색으로 확인한다(운영 데이터에 쓰지 않는다)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="hybrid_search_")
        self.base = Path(self.tmp)
        self.svc = LedgerService(
            db_path=self.base / "data_requests.db",
            json_path=self.base / "data_requests.json",
            base_dir=self.base,
        )
        res = self.svc.insert_ledger_item(
            {
                "title": "예산안 심의 요구",
                "requester": "김의원",
                "year": "2026",
                "request_date": "2026-03-01",
                "details": "내년도 예산안 편성 방향",
            }
        )
        self.assertTrue(res.get("success"), res)

    def tearDown(self):
        try:
            LedgerService.wait_last_sync(3)
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_query_ledger_finds_hybrid(self):
        rows = self.svc.query_ledger(kw="예ㅅㅇ")
        self.assertTrue(
            any("예산안" in (r.get("title") or "") for r in rows),
            [r.get("title") for r in rows],
        )
        self.assertEqual(self.svc.query_ledger(kw="결산보고서"), [])

    def test_snippet_points_at_hybrid_hit(self):
        snip = self.svc._make_snippet(
            parse_query("예ㅅㅇ"), "앞부분 문장입니다. 예산안 심의 내역 뒷부분입니다."
        )
        self.assertIn("예산안", snip)


@unittest.skipUnless(NODE, "node가 없어 대시보드 JS 실행 테스트를 건너뜁니다")
class HybridJsParityTests(unittest.TestCase):
    """같은 픽스처·같은 질의에 JS와 파이썬이 같은 판정을 내린다."""

    ITEMS = [
        {
            "doc_id": "H1",
            "year": "2026",
            "title": "예산안 심의 요구",
            "requester": "김의원",
            "answer_summary": "요약",
            "full_markdown": "내년도 예산안 편성 방향",
        },
        {
            "doc_id": "H2",
            "year": "2026",
            "title": "결산 보고",
            "requester": "이의원",
            "answer_summary": "요약",
            "full_markdown": "작년 결산 내역",
        },
    ]

    def _js_hits(self, queries):
        body = f"""
var currentMode = 'docs';
var DOCUMENTS = {json.dumps(self.ITEMS, ensure_ascii=False)};
var QA_ITEMS = [];
var REQUEST_LEDGER = [];
const out = {{}};
for (const q of {json.dumps(queries, ensure_ascii=False)}) {{
  activeFilters.query = q;
  out[q] = filterItemsFromList(DOCUMENTS, false).map(x => x.doc_id).sort();
}}
console.log(JSON.stringify(out));
"""
        return run_node(SEARCH_FUNCS, body)

    def test_js_and_python_agree_on_hybrid(self):
        queries = ["예ㅅㅇ", "자ㄹ요구", "예산|결산", "예산 | 결산", "결산 -예산"]
        js = self._js_hits(queries)
        for q in queries:
            plan = parse_query(q)
            if plan_is_empty(plan):
                continue
            py = sorted(
                it["doc_id"]
                for it in self.ITEMS
                if row_matches(
                    plan,
                    [
                        it["title"],
                        it["requester"],
                        it["answer_summary"],
                        it["full_markdown"],
                    ],
                    [it["title"], it["requester"]],
                    True,
                )
            )
            self.assertEqual(js[q], py, f"질의 {q!r}의 JS/파이썬 판정이 갈린다")

    def test_unspaced_pipe_is_or(self):
        js = self._js_hits(["예산|결산", "예산 OR 결산", "예산 | 결산"])
        self.assertEqual(js["예산|결산"], ["H1", "H2"])
        self.assertEqual(js["예산|결산"], js["예산 OR 결산"])
        self.assertEqual(js["예산|결산"], js["예산 | 결산"])


class SearchLogGuardTests(unittest.TestCase):
    """검색 로그 DDL 가드: 건너뛰어도 행이 쌓이고, 테이블 소실에서 복구된다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="search_log_guard_")
        self.db = str(Path(self.tmp) / "g_searchlog.db")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_appends_accumulate_and_recover(self):
        from db import search_log as store

        for i in range(3):
            self.assertTrue(
                store.append(
                    self.db,
                    query=f"질의{i}",
                    mode="docs",
                    result_count=1,
                    elapsed_ms=1,
                    used_fts=True,
                )
            )
        conn = store.connect(self.db)
        try:
            count = conn.execute("SELECT COUNT(*) FROM search_log").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 3)
        # 다른 프로세스가 테이블을 걷어내도 다음 append가 스스로 복구한다.
        conn = store.connect(self.db)
        try:
            conn.execute("DROP TABLE search_log")
            conn.commit()
        finally:
            conn.close()
        self.assertTrue(
            store.append(
                self.db,
                query="복구",
                mode="docs",
                result_count=0,
                elapsed_ms=1,
                used_fts=False,
            )
        )
        conn = store.connect(self.db)
        try:
            rows = conn.execute("SELECT query FROM search_log").fetchall()
        finally:
            conn.close()
        self.assertEqual([r[0] for r in rows], ["복구"])


if __name__ == "__main__":
    unittest.main()
